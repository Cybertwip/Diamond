/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
 * Private X11 input bridge for the Alcatel touchscreen dashboard.
 * Only the root dashboard can connect. No real input device is read.
 */
#define _GNU_SOURCE
#include <X11/Xlib.h>
#include <X11/Xatom.h>
#include <X11/keysym.h>
#include <X11/extensions/XTest.h>
#include <X11/extensions/Xdamage.h>
#include <ctype.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/input.h>
#include <linux/uinput.h>
#include <limits.h>
#include <poll.h>
#include <signal.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <sys/types.h>
#include <sys/un.h>
#include <unistd.h>
#include "../../common/x11-window.h"
#include "../../common/app-keyboard.h"
static struct diamond_ime ime;
#include <dirent.h>

static volatile sig_atomic_t stopping;
static void stop_signal(int value) { (void)value; stopping = 1; }
static const unsigned short pad_buttons[] = {
    BTN_SOUTH, BTN_EAST, BTN_WEST, BTN_NORTH, BTN_TL, BTN_TR,
    BTN_SELECT, BTN_START, BTN_THUMBL, BTN_THUMBR, BTN_MODE
};
static const unsigned short pad_axes[] = {
    ABS_X, ABS_Y, ABS_RX, ABS_RY, ABS_Z, ABS_RZ, ABS_HAT0X, ABS_HAT0Y
};
static const char pad_name[] = "Diamond touch gamepad";

struct command { char type; int a, b; unsigned char text[128]; size_t length; };
struct state {
    Display *display;
    int width, height, pad;
    bool buttons[8], keys[256], pad_pressed[11];
    int axes[8];
    char event_path[128];
    Atom wm_state, fullscreen;
    Damage damage;
    int damage_event;
    bool redraw;
    bool window_ready, native_window;
    const char *window_ready_path;
};

static int window_error(Display *display, XErrorEvent *event) {
    (void)display;
    if (event->error_code != BadWindow && event->error_code != BadMatch)
        fprintf(stderr, "app-input: X11 request error %u\n", event->error_code);
    return 0;
}

/* Only the supervisor's input bridge may publish the root-owned readiness
 * marker. Native Tk apps use override-redirect for their entire window; do
 * not confuse that window with a tooltip, menu, or another transient. */
static void publish_window_ready(struct state *state, bool borderless) {
    if (state->window_ready) return;
    XSync(state->display, False);
    int fd = open(state->window_ready_path, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC | O_NOFOLLOW, 0600);
    if (fd < 0) return;
    char pid[32];
    int n = snprintf(pid, sizeof pid, "%ld\n", (long)getpid());
    bool ok = write(fd, pid, (size_t)n) == n;
    close(fd);
    if (ok) {
        state->window_ready = true;
        fprintf(stderr, "app-input: %s window ready\n", borderless ? "borderless native" : "managed");
    } else unlink(state->window_ready_path);
}

static void fit_window(struct state *state, Window window, bool mapped) {
    XWindowAttributes attributes;
    Window transient;
    if (!XGetWindowAttributes(state->display, window, &attributes)
        || attributes.class != InputOutput || attributes.map_state != IsViewable) return;
    // A Wine program can show a short modal dialog before it has a main
    // window. Keep its requested coordinates and expose it for input.
    bool client = !attributes.override_redirect && diamond_client_geometry(state->display, window);
    if (!client && XGetTransientForHint(state->display, window, &transient)) return;
    if (attributes.override_redirect) {
        // Native apps deliberately create a fullscreen borderless Tk window.
        // The old filter ignored it forever, leaving the dashboard spinner up.
        // Never move/resize override-redirect windows or accept small popups.
        if (!state->native_window || state->window_ready || attributes.x || attributes.y
            || attributes.width != state->width || attributes.height != state->height
            || attributes.border_width) return;
        Window root, parent, *children = NULL;
        unsigned count;
        if (!XQueryTree(state->display, window, &root, &parent, &children, &count)) return;
        if (children) XFree(children);
        if (parent != DefaultRootWindow(state->display)) return;
        XSetInputFocus(state->display, window, RevertToPointerRoot, CurrentTime);
        publish_window_ready(state, true);
        return;
    }
    if (attributes.width <= 1 || attributes.height <= 1) return;
    if (client) {
        if (mapped && attributes.width > 100 && attributes.height >= 48) {
            XSetInputFocus(state->display, window, RevertToPointerRoot, CurrentTime);
            publish_window_ready(state, false);
        }
        return;
    }
    if (attributes.x || attributes.y || attributes.width != state->width || attributes.height != state->height)
        XMoveResizeWindow(state->display, window, 0, 0, (unsigned)state->width, (unsigned)state->height);
    XSetInputFocus(state->display, window, RevertToPointerRoot, CurrentTime);
    if (attributes.width > 100 && attributes.height > 100) publish_window_ready(state, false);
}

static void window_events(struct state *state) {
    for (unsigned n = 0; n < 64 && XPending(state->display); n++) {
        XEvent event; XNextEvent(state->display, &event);
        if (state->damage && event.type == state->damage_event) {
            XDamageSubtract(state->display, state->damage, None, None);
            state->redraw = true;
        }
        if (event.type == MapNotify) fit_window(state, event.xmap.window, true);
        if (event.type == ConfigureNotify) fit_window(state, event.xconfigure.window, false);
        if (event.type == ClientMessage && event.xclient.message_type == state->wm_state
            && event.xclient.format == 32
            && ((Atom)event.xclient.data.l[1] == state->fullscreen || (Atom)event.xclient.data.l[2] == state->fullscreen)
            && event.xclient.data.l[0] >= 0 && event.xclient.data.l[0] <= 2) {
            /* This session's content area is always the requested viewport. */
            XChangeProperty(state->display, event.xclient.window, state->wm_state, XA_ATOM,
                32, PropModeReplace, (unsigned char *)&state->fullscreen, 1);
            fit_window(state, event.xclient.window, false);
        }
    }
    XFlush(state->display);
}

static void start_window_manager(struct state *state) {
    Display *display = state->display; Window root = DefaultRootWindow(display);
    diamond_root_pointer(display);
    // Xvfb writes its XWD through a mapping, so file timestamps are unreliable.
    // Report changes on the existing private input connection. Older dashboards
    // never read it, so keep notifications optional and nonblocking.
    int base, error, major, minor;
    if (XDamageQueryExtension(display, &base, &error) &&
        XDamageQueryVersion(display, &major, &minor)) {
        state->damage = XDamageCreate(display, root, XDamageReportNonEmpty);
        state->damage_event = base + XDamageNotify;
    }
    Atom check = XInternAtom(display, "_NET_SUPPORTING_WM_CHECK", False);
    Window owner = XCreateSimpleWindow(display, root, 0, 0, 1, 1, 0, 0, 0);
    XChangeProperty(display, root, check, XA_WINDOW, 32, PropModeReplace, (unsigned char *)&owner, 1);
    XChangeProperty(display, owner, check, XA_WINDOW, 32, PropModeReplace, (unsigned char *)&owner, 1);
    XChangeProperty(display, owner, XInternAtom(display, "_NET_WM_NAME", False), XInternAtom(display, "UTF8_STRING", False),
        8, PropModeReplace, (const unsigned char *)"Diamond touch", 13);
    state->wm_state = XInternAtom(display, "_NET_WM_STATE", False);
    state->fullscreen = XInternAtom(display, "_NET_WM_STATE_FULLSCREEN", False);
    Atom supported[] = {check, state->wm_state, state->fullscreen};
    XChangeProperty(display, root, XInternAtom(display, "_NET_SUPPORTED", False), XA_ATOM,
        32, PropModeReplace, (unsigned char *)supported, 3);
    XSelectInput(display, root, SubstructureNotifyMask);
    XSync(display, False);
}

static int hex_digit(unsigned char value) {
    if (value >= '0' && value <= '9') return value - '0';
    if (value >= 'a' && value <= 'f') return value - 'a' + 10;
    if (value >= 'A' && value <= 'F') return value - 'A' + 10;
    return -1;
}

static bool integer(const char **cursor, int *value) {
    const char *start = *cursor;
    if (*start == '-') start++;
    if (!isdigit((unsigned char)*start)) return false;
    errno = 0; char *end;
    long result = strtol(*cursor, &end, 10);
    if (errno || result < INT_MIN || result > INT_MAX || (*end && *end != ' ')) return false;
    *cursor = end; *value = (int)result; return true;
}

static bool parse_command(const char *line, struct command *out, int width, int height) {
    memset(out, 0, sizeof *out);
    out->type = line[0];
    if (line[0] == 'T' && line[1] == ' ') {
        size_t length = strlen(line + 2);
        if (!length || length % 2 || length > sizeof out->text * 2) return false;
        for (size_t n = 0; n < length; n += 2) {
            int high = hex_digit((unsigned char)line[n + 2]);
            int low = hex_digit((unsigned char)line[n + 3]);
            if (high < 0 || low < 0) return false;
            unsigned char value = (unsigned char)(high * 16 + low);
            if (value < 32 || value > 126) return false;
            out->text[out->length++] = value;
        }
        return true;
    }
    if (!line[0] || line[1] != ' ') return false;
    const char *cursor = line + 2;
    if (!integer(&cursor, &out->a)) return false;
    if (line[0] == 'S' && !*cursor) {
        return out->a == XK_BackSpace || out->a == XK_Return || out->a == XK_Tab
            || out->a == XK_Escape || out->a == XK_Left || out->a == XK_Right
            || out->a == XK_Up || out->a == XK_Down || out->a == XK_Delete;
    }
    if (*cursor++ != ' ' || !integer(&cursor, &out->b) || *cursor) return false;
    switch (out->type) {
    case 'M': return out->a >= 0 && out->a < width && out->b >= 0 && out->b < height;
    case 'B': return out->a >= 1 && out->a <= 7 && (out->b == 0 || out->b == 1);
    case 'K': return out->a >= 8 && out->a <= 255 && (out->b == 0 || out->b == 1);
    case 'P': return out->a >= 0 && out->a < 11 && (out->b == 0 || out->b == 1);
    case 'A':
        if (out->a < 0 || out->a >= 8) return false;
        return out->a < 4 ? out->b >= -32768 && out->b <= 32767
            : out->a < 6 ? out->b >= 0 && out->b <= 255 : out->b >= -1 && out->b <= 1;
    default: return false;
    }
}

static bool emit_pad(struct state *state, unsigned short type, unsigned short code, int value) {
    if (state->pad < 0) return false;
    struct input_event events[2] = {0};
    events[0].type = type; events[0].code = code; events[0].value = value;
    events[1].type = EV_SYN; events[1].code = SYN_REPORT;
    return write(state->pad, events, sizeof events) == (ssize_t)sizeof events;
}

static void release_all(struct state *state) {
    for (unsigned n = 1; n < 8; n++) if (state->buttons[n]) {
        XTestFakeButtonEvent(state->display, n, False, CurrentTime); state->buttons[n] = false;
    }
    for (unsigned n = 8; n < 256; n++) if (state->keys[n]) {
        XTestFakeKeyEvent(state->display, n, False, CurrentTime); state->keys[n] = false;
    }
    for (unsigned n = 0; n < 11; n++) if (state->pad_pressed[n]) {
        (void)emit_pad(state, EV_KEY, pad_buttons[n], 0); state->pad_pressed[n] = false;
    }
    for (unsigned n = 0; n < 8; n++) if (state->axes[n]) {
        (void)emit_pad(state, EV_ABS, pad_axes[n], 0); state->axes[n] = 0;
    }
    XFlush(state->display);
}

static bool tap_symbol(Display *display, KeySym symbol) {
    KeyCode code = XKeysymToKeycode(display, symbol);
    if (!code) return false;
    int count = 0;
    KeySym *mapping = XGetKeyboardMapping(display, code, 1, &count);
    bool shifted = mapping && count > 1 && mapping[0] != symbol && mapping[1] == symbol;
    bool mapped = mapping && (mapping[0] == symbol || shifted);
    if (mapping) XFree(mapping);
    if (!mapped) return false;
    KeyCode shift = XKeysymToKeycode(display, XK_Shift_L);
    if (shifted && !shift) return false;
    if (shifted) XTestFakeKeyEvent(display, shift, True, CurrentTime);
    XTestFakeKeyEvent(display, code, True, CurrentTime);
    XTestFakeKeyEvent(display, code, False, CurrentTime);
    if (shifted) XTestFakeKeyEvent(display, shift, False, CurrentTime);
    return true;
}

static bool apply_command(struct state *state, const struct command *command) {
    int a = command->a, b = command->b;
    switch (command->type) {
    case 'M':
        XTestFakeMotionEvent(state->display, 0, a, b, CurrentTime);
        // A pointer move without application drawing need not damage the root.
        if (state->damage) state->redraw = true;
        break;
    case 'B':
        XTestFakeButtonEvent(state->display, a, b, CurrentTime);
        if (a == 1 && !b) diamond_ime_click(&ime);
        state->buttons[a] = b; break;
    case 'K': XTestFakeKeyEvent(state->display, a, b, CurrentTime); state->keys[a] = b; break;
    case 'S': if (!tap_symbol(state->display, (KeySym)a)) return false; break;
    case 'T':
        for (size_t n = 0; n < command->length; n++) if (!tap_symbol(state->display, command->text[n])) return false;
        break;
    case 'P':
        if (!emit_pad(state, EV_KEY, pad_buttons[a], b)) return false;
        state->pad_pressed[a] = b; break;
    case 'A':
        if (!emit_pad(state, EV_ABS, pad_axes[a], b)) return false;
        state->axes[a] = b; break;
    default: return false;
    }
    XFlush(state->display);
    return true;
}

static bool publish_gamepad(struct state *state) {
    char sysname[80] = {0};
    if (ioctl(state->pad, UI_GET_SYSNAME(sizeof sysname), sysname) < 0
        || strncmp(sysname, "input", 5) || !sysname[5]) return false;
    for (char *p = sysname + 5; *p; p++) if (!isdigit((unsigned char)*p)) return false;
    char directory[180];
    snprintf(directory, sizeof directory, "/sys/devices/virtual/input/%s", sysname);
    for (unsigned attempt = 0; attempt < 100 && !stopping; attempt++) {
        DIR *dir = opendir(directory);
        if (dir) {
            struct dirent *entry;
            while ((entry = readdir(dir))) {
                if (strncmp(entry->d_name, "event", 5) || !entry->d_name[5]) continue;
                bool digits = true;
                for (char *p = entry->d_name + 5; *p; p++) if (!isdigit((unsigned char)*p)) digits = false;
                if (!digits || strlen(entry->d_name) > 30) continue;
                char path[256]; snprintf(path, sizeof path, "%s/%.30s/dev", directory, entry->d_name);
                FILE *file = fopen(path, "re");
                if (!file) continue;
                unsigned major_number, minor_number; char extra;
                bool valid = fscanf(file, "%u:%u %c", &major_number, &minor_number, &extra) == 2
                    && major_number == 13 && minor_number <= 1048575;
                fclose(file);
                if (!valid) continue;
                char event_path[128];
                snprintf(event_path, sizeof event_path, "/dev/input/%.30s", entry->d_name);
                /* The supervisor provides an empty private /dev/input. Never
                 * replace/chmod an existing real event node. */
                if (mknod(event_path, S_IFCHR | 0660, makedev(major_number, minor_number)) < 0) {
                    closedir(dir); return false;
                }
                snprintf(state->event_path, sizeof state->event_path, "%s", event_path);
                if (chown(event_path, 0, 65534) < 0 || chmod(event_path, 0660) < 0) { closedir(dir); return false; }
                closedir(dir); return true;
            }
            closedir(dir);
        }
        usleep(20000);
    }
    return false;
}

static bool create_gamepad(struct state *state) {
    state->pad = open("/dev/uinput", O_WRONLY | O_NONBLOCK | O_CLOEXEC | O_NOFOLLOW);
    if (state->pad < 0 || ioctl(state->pad, UI_SET_EVBIT, EV_KEY) < 0
        || ioctl(state->pad, UI_SET_EVBIT, EV_ABS) < 0) return false;
    for (unsigned n = 0; n < 11; n++) if (ioctl(state->pad, UI_SET_KEYBIT, pad_buttons[n]) < 0) return false;
    for (unsigned n = 0; n < 8; n++) if (ioctl(state->pad, UI_SET_ABSBIT, pad_axes[n]) < 0) return false;
    struct uinput_user_dev device = {0};
    snprintf(device.name, sizeof device.name, "%s", pad_name);
    device.id.bustype = BUS_VIRTUAL; device.id.vendor = 0; device.id.product = 0x9006; device.id.version = 1;
    for (unsigned n = 0; n < 8; n++) {
        unsigned axis = pad_axes[n];
        device.absmin[axis] = n < 4 ? -32768 : n < 6 ? 0 : -1;
        device.absmax[axis] = n < 4 ? 32767 : n < 6 ? 255 : 1;
        device.absflat[axis] = n < 4 ? 2048 : 0;
    }
    if (write(state->pad, &device, sizeof device) != (ssize_t)sizeof device
        || ioctl(state->pad, UI_DEV_CREATE) < 0) return false;
    return publish_gamepad(state);
}

static int self_test(void) {
    struct command command;
    const char *valid[] = {"M 0 0", "M 1023 521", "B 1 1", "B 7 0", "K 8 0", "K 255 1",
        "T 615A203F", "S 65288", "P 10 1", "A 0 -32768", "A 3 32767", "A 4 255", "A 7 -1"};
    const char *invalid[] = {"", "M -1 0", "M 1024 0", "M 0 522", "M 1 2 junk", "B 0 1", "B 1 2",
        "K 7 1", "K 256 1", "T ", "T 0a", "T 7f", "T ff", "T 4", "T gg", "S 0", "S 65288 junk",
        "P 11 1", "P 0 -1", "A 8 0", "A 0 32768", "A 4 -1", "A 5 256", "A 6 2", "X 1 2"};
    for (size_t n = 0; n < sizeof valid / sizeof *valid; n++) if (!parse_command(valid[n], &command, 1024, 522)) return 1;
    for (size_t n = 0; n < sizeof invalid / sizeof *invalid; n++) if (parse_command(invalid[n], &command, 1024, 522)) return 1;
    puts("app-input: 38 protocol boundary cases passed; no X11 or device opened");
    return 0;
}

int main(int argc, char **argv) {
    if (argc == 2 && !strcmp(argv[1], "--self-test")) return self_test();
    const char *socket_path = NULL, *ready_path = NULL;
    struct state state = {.pad = -1, .window_ready_path = "/tmp/bridge/window-ready"}; bool gamepad = false;
    for (int n = 1; n < argc; n++) {
        if (!strcmp(argv[n], "--gamepad")) { gamepad = true; continue; }
        if (!strcmp(argv[n], "--native-window")) { state.native_window = true; continue; }
        if (n + 1 >= argc) return 2;
        const char *name = argv[n++], *value = argv[n];
        if (!strcmp(name, "--socket")) socket_path = value;
        else if (!strcmp(name, "--ready")) ready_path = value;
        else if (!strcmp(name, "--width") || !strcmp(name, "--height")) {
            char *end; long number = strtol(value, &end, 10);
            if (*end || number < 1 || number > 4096) return 2;
            if (!strcmp(name, "--width")) state.width = (int)number; else state.height = (int)number;
        } else return 2;
    }
    if (getuid() || !socket_path || !ready_path || !state.width || !state.height
        || strncmp(socket_path, "/tmp/bridge/", 12) || strncmp(ready_path, "/tmp/bridge/", 12)
        || strlen(socket_path) >= sizeof(((struct sockaddr_un *)0)->sun_path)) return 2;
    signal(SIGTERM, stop_signal); signal(SIGINT, stop_signal); signal(SIGHUP, stop_signal); signal(SIGPIPE, SIG_IGN);
    state.display = XOpenDisplay(NULL);
    int event_base, error_base, major_version, minor_version;
    if (!state.display || DisplayWidth(state.display, 0) != state.width || DisplayHeight(state.display, 0) != state.height
        || !XTestQueryExtension(state.display, &event_base, &error_base, &major_version, &minor_version)) {
        fputs("app-input: private X11/XTEST display unavailable\n", stderr); return 1;
    }
    XSetErrorHandler(window_error);
    start_window_manager(&state);
    int server = -1, client = -1, result = 1;
    bool socket_owned = false, ready_owned = false;
    if (gamepad && !create_gamepad(&state)) { perror("app-input: gamepad"); goto cleanup; }
    server = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC | SOCK_NONBLOCK, 0);
    struct sockaddr_un address = {.sun_family = AF_UNIX};
    snprintf(address.sun_path, sizeof address.sun_path, "%s", socket_path);
    /* An existing socket is a supervisor/session error, never replace it. */
    if (server < 0 || bind(server, (struct sockaddr *)&address, sizeof address) < 0) { perror("app-input: socket"); goto cleanup; }
    socket_owned = true;
    if (chmod(socket_path, 0600) < 0 || listen(server, 1) < 0) { perror("app-input: socket"); goto cleanup; }
    int ready = open(ready_path, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC | O_NOFOLLOW, 0600);
    if (ready < 0) { perror("app-input: ready"); goto cleanup; }
    ready_owned = true;
    char marker[180];
    int length = snprintf(marker, sizeof marker, "%ld\n%s%s", (long)getpid(),
        state.event_path[0] ? strrchr(state.event_path, '/') + 1 : "", state.event_path[0] ? "\n" : "");
    bool written = write(ready, marker, (size_t)length) == length;
    close(ready); if (!written) goto cleanup;
    result = 0;
    ime.android = getenv("DIAMOND_ANDROID_INPUT") != NULL;
    ime.windows = getenv("DIAMOND_WINDOWS_INPUT") != NULL;
    char buffer[512]; size_t used = 0;
    while (!stopping) {
        window_events(&state);
        if (client >= 0) {
            diamond_ime_poll(&ime, state.display);
            if (ime.pending && send(client, &ime.pending, 1, MSG_DONTWAIT | MSG_NOSIGNAL) == 1)
                ime.pending = 0;
        }
        if (client >= 0 && state.redraw) {
            // A full socket already has a pending redraw for the dashboard.
            (void)send(client, "D", 1, MSG_DONTWAIT | MSG_NOSIGNAL);
            state.redraw = false;
        }
        struct pollfd watch[] = {
            {.fd = client >= 0 ? client : server, .events = POLLIN},
            {.fd = ConnectionNumber(state.display), .events = POLLIN},
        };
        int polled = poll(watch, 2, XPending(state.display) ? 0 : ime.check_at ? 40 : 100);
        if (polled < 0) { if (errno == EINTR) continue; result = 1; break; }
        if (watch[1].revents & (POLLERR | POLLHUP | POLLNVAL)) { result = 1; break; }
        if (!watch[0].revents) continue;
        if (client < 0) {
            client = accept4(server, NULL, NULL, SOCK_CLOEXEC | SOCK_NONBLOCK);
            if (client < 0) continue;
            struct ucred peer; socklen_t peer_size = sizeof peer;
            if (getsockopt(client, SOL_SOCKET, SO_PEERCRED, &peer, &peer_size) < 0 || peer.uid != 0) {
                close(client); client = -1; continue;
            }
            state.redraw = state.damage != None;
            used = 0; continue;
        }
        ssize_t received = read(client, buffer + used, sizeof buffer - used);
        if (received < 0 && (errno == EAGAIN || errno == EINTR)) continue;
        bool failed = received <= 0;
        if (received > 0) {
            for (ssize_t n = 0; n < received; n++) if (!buffer[used + (size_t)n]) failed = true;
            used += (size_t)received;
            size_t start = 0;
            for (size_t n = 0; n < used && !failed; n++) if (buffer[n] == '\n') {
                buffer[n] = 0;
                struct command command;
                if (!parse_command(buffer + start, &command, state.width, state.height) || !apply_command(&state, &command)) failed = true;
                start = n + 1;
            }
            if (start) { memmove(buffer, buffer + start, used - start); used -= start; }
            if (used == sizeof buffer) failed = true;
        }
        if (failed) { release_all(&state); close(client); client = -1; used = 0; }
    }
cleanup:
    release_all(&state);
    if (client >= 0) close(client);
    if (server >= 0) close(server);
    if (socket_owned) unlink(socket_path);
    if (state.event_path[0]) unlink(state.event_path);
    if (state.pad >= 0) { (void)ioctl(state.pad, UI_DEV_DESTROY); close(state.pad); }
    if (state.window_ready) unlink(state.window_ready_path);
    if (ready_owned) unlink(ready_path);
    XCloseDisplay(state.display);
    return result;
}
