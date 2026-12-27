/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
/*
 * Copyright (c) 2025-2026 the Diamond project and contributors
 * See device/j36-ultra/LICENSE for the licence text and what it covers.
 *
 * diamond-mirror.c -- put whatever is on the panel onto a USB-HDMI adapter too.
 *
 * The J36 keeps its own fb0. PID 1 loads Linux udl for a compatible USB
 * interface and runs this helper with -n udl -1. DRM fbdev emulation is
 * disabled so that simplefb continues to own the built-in panel.
 *
 * The mirror uses a DRM dumb buffer on the adapter. SETCRTC sends its first
 * frame and DIRTYFB sends subsequent damage. At 640x480 and 30 fps the 16-bit
 * pixel data is 18.43 MB/s before DisplayLink encoding. Doubling each axis
 * would quadruple that, so let the monitor scale the native mode instead.
 *
 * Screen and adapter hotplug are independent. Retry missing screens while
 * attached and publish state in /run/j36 for the storage worker. The -s and
 * -o diagnostics leave that state alone.
 */
#define _FILE_OFFSET_BITS 64
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>
#include "panel-capture.h"
#include "stream-pad.h"
#include "stream-output.h"

/* ── uapi, by hand ──────────────────────────────────────────────────────────────
 *
 * Everything below is copied from the kernel's include/uapi/drm/drm_mode.h and
 * include/uapi/linux/fb.h.  Same reasoning as j36-eglprobe.c: these are ABI and the
 * cross sysroot's headers are a package that can be missing from a build that
 * otherwise needs no headers at all.
 */

#define J36_IOC(dir, nr, sz) (((unsigned)(dir) << 30) | ('d' << 8) | \
                              (unsigned)(nr) | ((unsigned)(sz) << 16))
#define J36_IO(nr)           J36_IOC(0u, nr, 0)
#define J36_IOWR(nr, type)   J36_IOC(3u, nr, sizeof(type))

struct drm_mode_modeinfo {
    uint32_t clock;
    uint16_t hdisplay, hsync_start, hsync_end, htotal, hskew;
    uint16_t vdisplay, vsync_start, vsync_end, vtotal, vscan;
    uint32_t vrefresh;
    uint32_t flags;
    uint32_t type;
    char     name[32];
};

struct drm_mode_card_res {
    uint64_t fb_id_ptr, crtc_id_ptr, connector_id_ptr, encoder_id_ptr;
    uint32_t count_fbs, count_crtcs, count_connectors, count_encoders;
    uint32_t min_width, max_width, min_height, max_height;
};

struct drm_mode_get_connector {
    uint64_t encoders_ptr, modes_ptr, props_ptr, prop_values_ptr;
    uint32_t count_modes, count_props, count_encoders;
    uint32_t encoder_id, connector_id, connector_type, connector_type_id;
    uint32_t connection, mm_width, mm_height, subpixel;
    uint32_t pad;
};

struct drm_mode_get_encoder {
    uint32_t encoder_id, encoder_type, crtc_id, possible_crtcs, possible_clones;
};

struct drm_mode_crtc {
    uint64_t set_connectors_ptr;
    uint32_t count_connectors, crtc_id, fb_id, x, y, gamma_size, mode_valid;
    struct drm_mode_modeinfo mode;
};

struct drm_mode_fb_cmd2 {
    uint32_t fb_id, width, height, pixel_format, flags;
    uint32_t handles[4], pitches[4], offsets[4];
    uint64_t modifier[4];
};

struct drm_mode_create_dumb {
    uint32_t height, width, bpp, flags, handle, pitch;
    uint64_t size;
};

struct drm_mode_map_dumb {
    uint32_t handle, pad;
    uint64_t offset;
};

struct drm_mode_destroy_dumb {
    uint32_t handle;
};

/* The damage rectangle.  x2 and y2 are EXCLUSIVE -- udl_handle_damage() takes the
 * width as clip->x2 - clip->x1 -- and they are unsigned short, so a mode wider than
 * 65535 pixels would wrap.  Nothing that plugs into USB 2.0 is. */
struct drm_clip_rect {
    unsigned short x1, y1, x2, y2;
};

struct drm_mode_fb_dirty_cmd {
    uint32_t fb_id, flags, color, num_clips;
    uint64_t clips_ptr;
};

/* The lengths are __kernel_size_t -- unsigned long, 32 bits here -- and the kernel's
 * drm_copy_field() copies min(strlen, len) bytes and does NOT terminate, so the
 * buffers below are zeroed first and asked for one byte less than they have. */
struct drm_version {
    int           version_major, version_minor, version_patchlevel;
    unsigned long name_len;
    char         *name;
    unsigned long date_len;
    char         *date;
    unsigned long desc_len;
    char         *desc;
};

#define DRM_IOCTL_VERSION           J36_IOWR(0x00, struct drm_version)
#define DRM_IOCTL_SET_MASTER        J36_IO(0x1e)
#define DRM_IOCTL_DROP_MASTER       J36_IO(0x1f)
#define DRM_IOCTL_MODE_GETRESOURCES J36_IOWR(0xA0, struct drm_mode_card_res)
#define DRM_IOCTL_MODE_SETCRTC      J36_IOWR(0xA2, struct drm_mode_crtc)
#define DRM_IOCTL_MODE_GETENCODER   J36_IOWR(0xA6, struct drm_mode_get_encoder)
#define DRM_IOCTL_MODE_GETCONNECTOR J36_IOWR(0xA7, struct drm_mode_get_connector)
#define DRM_IOCTL_MODE_RMFB         J36_IOWR(0xAF, unsigned int)
#define DRM_IOCTL_MODE_DIRTYFB      J36_IOWR(0xB1, struct drm_mode_fb_dirty_cmd)
#define DRM_IOCTL_MODE_CREATE_DUMB  J36_IOWR(0xB2, struct drm_mode_create_dumb)
#define DRM_IOCTL_MODE_MAP_DUMB     J36_IOWR(0xB3, struct drm_mode_map_dumb)
#define DRM_IOCTL_MODE_DESTROY_DUMB J36_IOWR(0xB4, struct drm_mode_destroy_dumb)
#define DRM_IOCTL_MODE_ADDFB2       J36_IOWR(0xB8, struct drm_mode_fb_cmd2)

#define DRM_MODE_CONNECTED 1

#define DRM_MODE_FLAG_INTERLACE (1u << 4)
#define DRM_MODE_FLAG_DBLSCAN   (1u << 5)
#define DRM_FORMAT_XRGB8888 0x34325258u
#define DRM_FORMAT_RGB565   0x36314752u

#define TILE_WIDTH 32
#define TILE_HEIGHT 16
#define MAX_CLIPS 64
#define RECHECK_MS 3000
#define SCAN_INTERVAL_MS 500
#ifndef MIRROR_DIR
#define MIRROR_DIR "/run/j36"
#endif
#define STATUS_PATH MIRROR_DIR "/mirror.status"
#define LAST_PATH MIRROR_DIR "/mirror.last"
#define DISPLAYLINK_VENDOR "17e9"

/* Even an explicit -n must never modeset the panel or the render GPU. */
static const char *const board_drivers[] = {
    "lima", "mediatek", "mediatek-drm", "mtk-drm", NULL
};

static volatile sig_atomic_t stop_requested;
static int verbose;
static int publishing = 1;
static int stream_output;
static const char *allow_name = "udl";

static int is_board_driver(const char *name)
{
    int i;

    for (i = 0; board_drivers[i]; ++i)
        if (strcmp(name, board_drivers[i]) == 0)
            return 1;
    return 0;
}

static void on_signal(int sig)
{
    (void)sig;
    stop_requested = 1;
}

static void note(const char *fmt, ...)
{
    FILE *log = stream_output ? stderr : stdout;
    va_list ap;
    va_start(ap, fmt);
    vfprintf(log, fmt, ap);
    va_end(ap);
    fputc('\n', log);
    fflush(log);
}

static void chat(const char *fmt, ...)
{
    FILE *log = stream_output ? stderr : stdout;
    va_list ap;
    if (!verbose)
        return;
    va_start(ap, fmt);
    vfprintf(log, fmt, ap);
    va_end(ap);
    fputc('\n', log);
    fflush(log);
}

static void nap(int ms)
{
    struct timespec ts;
    ts.tv_sec = ms / 1000;
    ts.tv_nsec = (long)(ms % 1000) * 1000000L;
    nanosleep(&ts, NULL);
}

static uint64_t now_us(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000000u + (uint64_t)ts.tv_nsec / 1000u;
}

struct pacing {
    unsigned fps, slow, fast;
    uint64_t last_motion;
};

/* Credit the time spent copying, encoding and waiting for USB buffers.
 * A missed deadline never queues a stale frame. Require sustained headroom
 * before going back up to 30. Keep sampling between animation frames. */
static unsigned frame_delay(struct pacing *p, uint64_t start, uint64_t end, int changed)
{
    uint64_t busy = end - start;
    if (changed) {
        p->last_motion = end;
        p->slow = busy > 1000000 / 30 ? p->slow + 1 : 0;
        p->fast = busy < 28000 ? p->fast + 1 : 0;
        if (p->slow >= 4) p->fps = 24;
        if (p->fast >= 48) p->fps = 30;
    }
    unsigned period = end - p->last_motion >= 300000 ? 80000 : 1000000 / p->fps;
    return busy < period ? period - (unsigned)busy : 0;
}

/* ── where the program has got to, said once ────────────────────────────────────
 *
 * The header has the reasoning.  The mechanism is two lines: remember the last thing
 * said, and say a new one only when it differs.  Comparing the whole STRING and not
 * just the state is deliberate -- "no DisplayLink node, and here is what is on the
 * bus" has to be said again when something is plugged into the hub, because that is
 * the moment somebody is watching for it.
 */
enum stage {
    STAGE_START = 0,
    STAGE_NO_DRI,
    STAGE_NO_UDL,
    STAGE_NO_OUTPUT,
    STAGE_NO_MODE,
    STAGE_MIRRORING,
    STAGE_FAILED,
    STAGE_STOPPED,
};

static enum stage stage_now = STAGE_START;

static char stage_line[2048];

/* The first line of the status file, and the only part of it any other program is
 * allowed to depend on.  The sentence underneath is written for a person and will be
 * reworded whenever a better wording turns up; this will not, so the dashboard can
 * pick a colour from it without pattern-matching English.  Kept deliberately short
 * and lower-case: it is a token, not a label. */
static const char *stage_word(enum stage s)
{
    switch (s) {
    case STAGE_NO_DRI:      return "no-drm";
    case STAGE_NO_UDL:      return "no-adapter";
    case STAGE_NO_OUTPUT:   return "no-screen";
    case STAGE_NO_MODE:     return "no-mode";
    case STAGE_MIRRORING:   return "mirroring";
    case STAGE_FAILED:     return "failed";
    case STAGE_STOPPED:     return "stopped";
    case STAGE_START:       break;
    }
    return "starting";
}

/* A mode change must never look like an unplug to the dashboard. */
static void publish_record(const char *path, const char *buf)
{
    if (!publishing)
        return;
    mkdir(MIRROR_DIR, 0755);
    int fd = open(STATUS_PATH ".tmp", O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC | O_NOFOLLOW, 0644);
    if (fd < 0)
        return;
    size_t size = strlen(buf);
    int ok = write(fd, buf, size) == (ssize_t)size;
    if (close(fd) || !ok || rename(STATUS_PATH ".tmp", path))
        unlink(STATUS_PATH ".tmp");
}

static void publish(enum stage s, const char *line)
{
    char buf[sizeof(stage_line) + 64];
    snprintf(buf, sizeof(buf), "%s\n%s\n", stage_word(s), line);
    publish_record(STATUS_PATH, buf);
}

static void report(enum stage s, const char *fmt, ...)
{
    char line[sizeof(stage_line)];
    va_list ap;

    va_start(ap, fmt);
    vsnprintf(line, sizeof(line), fmt, ap);
    va_end(ap);

    if (s == stage_now && strcmp(line, stage_line) == 0)
        return;
    stage_now = s;
    snprintf(stage_line, sizeof(stage_line), "%s", line);
    publish(s, line);
    note("%s", line);
}

/* ── what is actually on the port ───────────────────────────────────────────────
 *
 * sysfs only, and every one of these is a read of a file the kernel generates on
 * demand: no ioctl, nothing opened that could be modeset, nothing that can disturb a
 * screen.  They are run only when the mirror has just decided it has nothing to draw
 * on. During a session the USB speed is read once from the bound adapter.
 */
static int read_line_file(const char *path, char *buf, size_t bufsz)
{
    int fd = open(path, O_RDONLY | O_CLOEXEC);
    ssize_t n;

    if (fd < 0)
        return -1;
    n = read(fd, buf, bufsz - 1);
    close(fd);
    if (n < 0)
        return -1;
    buf[n] = '\0';
    while (n > 0 && (buf[n - 1] == '\n' || buf[n - 1] == ' '))
        buf[--n] = '\0';
    return 0;
}

/*
 * How many devices sit on this one's downstream ports.  Only a hub has any, and the
 * count is what turns "there is a hub on the bus" into "there is a hub on the bus
 * with three empty ports" -- which is the whole difference between a video chip that
 * failed to bind and a video chip that was never plugged in.  Without it the reader
 * has to run lsusb, and lsusb is not on this rootfs.
 *
 * sysfs names a hub's children after the hub, so "1-1" holds "1-1.1".."1-1.4".  A
 * root hub is the exception -- it is named "usb1" while its children are "1-1".."1-N"
 * -- so the prefix is derived from the name rather than assumed to be it.
 */
static int count_children(const char *dir, const char *parent)
{
    DIR *d;
    struct dirent *e;
    /* Sized off dirent and not off what a bus path plausibly is.  `parent' is a
     * d_name from the caller's own scan, so d_name's length is the bound the
     * compiler checks this against; picking a number because "1-1.4" is five
     * characters just moves that check to runtime, which is what -Wformat-
     * truncation was saying.  +2 is the '.' and the NUL. */
    char prefix[sizeof(e->d_name) + 2];
    size_t plen;
    int n = 0;

    if (sscanf(parent, "usb%31[0-9]", prefix) == 1)
        strncat(prefix, "-", sizeof(prefix) - strlen(prefix) - 1);
    else
        snprintf(prefix, sizeof(prefix), "%s.", parent);
    plen = strlen(prefix);

    d = opendir(dir);
    if (!d)
        return -1;
    while ((e = readdir(d)) != NULL) {
        const char *tail;

        if (strncmp(e->d_name, prefix, plen) != 0)
            continue;
        tail = e->d_name + plen;
        /* a grandchild ("1-1.2.3") is the child's, not ours, and an interface
         * ("1-1:1.0") is not a device at all */
        if (!*tail || strchr(tail, '.') || strchr(tail, ':'))
            continue;
        ++n;
    }
    closedir(d);
    return n;
}

/*
 * Every USB device on the bus in one line, root hubs included because their absence
 * is itself an answer.  Returns 1 if any of them is DisplayLink, 0 if none is, -1 if
 * there is no /sys/bus/usb/devices at all -- which means usbcore is not loaded and
 * the question is a different one.  An empty `out' with a 0 return is a bus with a
 * controller and nothing on it.
 *
 * "vvvv:pppp" alone was not enough to close the argument, because the interesting
 * case looks identical to the boring one: a bus holding a hub and a mouse reads the
 * same whether the hub's video chip failed to enumerate or the hub never had one.
 * So each entry also carries what it IS (hub or not), what it calls itself, and --
 * for a hub -- how many downstream ports it has against how many are occupied.  A
 * hub reporting 4 ports with 1 used has three empty sockets and no hidden device
 * behind them, and that single line is the end of the question.
 */
static int usb_inventory(char *out, size_t outsz)
{
    static const char *dir = "/sys/bus/usb/devices";
    DIR *d;
    struct dirent *e;
    size_t used = 0;
    int displaylink = 0;

    out[0] = '\0';
    d = opendir(dir);
    if (!d)
        return -1;

    while ((e = readdir(d)) != NULL) {
        char path[sizeof(e->d_name) + 64], vid[16], pid[16];
        char cls[8] = "", prod[40] = "", pwr[16] = "", ports[32] = "", one[160];
        int hub;

        if (e->d_name[0] == '.')
            continue;
        /* "1-1:1.0" is an interface of a device already listed as "1-1", and it
         * carries no idVendor of its own.  Skipping it keeps one physical thing to
         * one entry in the line. */
        if (strchr(e->d_name, ':'))
            continue;

        snprintf(path, sizeof(path), "%s/%s/idVendor", dir, e->d_name);
        if (read_line_file(path, vid, sizeof(vid)) < 0)
            continue;
        snprintf(path, sizeof(path), "%s/%s/idProduct", dir, e->d_name);
        if (read_line_file(path, pid, sizeof(pid)) < 0)
            continue;

        if (strcmp(vid, DISPLAYLINK_VENDOR) == 0)
            displaylink = 1;

        snprintf(path, sizeof(path), "%s/%s/bDeviceClass", dir, e->d_name);
        read_line_file(path, cls, sizeof(cls));
        snprintf(path, sizeof(path), "%s/%s/product", dir, e->d_name);
        read_line_file(path, prod, sizeof(prod));
        snprintf(path, sizeof(path), "%s/%s/bMaxPower", dir, e->d_name);
        read_line_file(path, pwr, sizeof(pwr));

        hub = strcmp(cls, "09") == 0;
        if (hub) {
            char maxchild[8] = "";

            snprintf(path, sizeof(path), "%s/%s/maxchild", dir, e->d_name);
            if (read_line_file(path, maxchild, sizeof(maxchild)) == 0)
                snprintf(ports, sizeof(ports), " %s ports %d used",
                         maxchild, count_children(dir, e->d_name));
        }

        snprintf(one, sizeof(one), "%s:%s %s%s%s%s%s%s%s", vid, pid,
                 hub ? "hub" : "dev",
                 prod[0] ? " \"" : "", prod, prod[0] ? "\"" : "",
                 ports, pwr[0] ? " " : "", pwr);
        used += (size_t)snprintf(out + used, used < outsz ? outsz - used : 0,
                                 "%s%s", used ? "; " : "", one);
        if (used >= outsz)
            break;          /* truncated, and snprintf already stopped writing */
    }

    closedir(d);
    return displaylink;
}

static void explain_no_node(const char *seen)
{
    char bus[768];
    int dl = usb_inventory(bus, sizeof(bus));
    const char *reason = dl < 0 ? "USB host bus unavailable" :
        !dl ? "No USB DisplayLink adapter detected. HDMI via USB-C DP Alt Mode requires a video source" :
        access("/sys/module/udl", F_OK) ? "DisplayLink detected, waiting for udl.ko" :
        "No udl card yet. Check the adapter for USB interface ff/00/00 and monitor power";
    report(STAGE_NO_UDL, "mirror: %s. USB: %s. DRM: %s.", reason,
           bus[0] ? bus : "none", seen[0] ? seen : "none");
}

/* EINTR and EAGAIN retried, because a SIGTERM arriving in the middle of a modeset
 * should not be read as the modeset failing.  stop_requested is checked by the
 * callers, which is where stopping is a decision rather than an error. */
static int drm_call(int fd, unsigned long req, void *arg)
{
    int r;
    do {
        r = ioctl(fd, req, arg);
    } while (r < 0 && (errno == EINTR || errno == EAGAIN) && !stop_requested);
    return r;
}

/* ── finding the node ───────────────────────────────────────────────────────────
 *
 * The allow-list check, which is the safety property this whole file rests on.  It is
 * done before any other ioctl is sent, so a node belonging to mediatek or lima is
 * opened, named, and closed -- nothing is asked of it and nothing is set on it.
 *
 * Returns an open fd, -1 when /dev/dri was read and held no "udl", or -2 when the
 * directory could not be read at all.  Those two are told apart because they are
 * different faults: -2 is "no DRM driver registered anything", which is a boot that
 * did not get as far as loading modules, and -1 is the interesting one.
 *
 * On success `path' holds what was opened.  Either way `seen' is filled in with what
 * WAS there, as "card0=mediatek card1=lima", for the message that follows.
 */
static int open_mirror_node(char *path, size_t pathsz, char *seen, size_t seensz)
{
    static const char *dir = "/dev/dri";
    DIR *d;
    struct dirent *e;
    size_t used = 0;
    int found = -1;

    seen[0] = '\0';
    d = opendir(dir);
    if (!d) {
        chat("mirror: %s: %s", dir, strerror(errno));
        return -2;
    }

    while ((e = readdir(d)) != NULL) {
        /* Sized off d_name and not off "/dev/dri/cardN", because the compiler cannot
         * know the entry is short and -Wformat-truncation is right to say so. */
        char candidate[sizeof(e->d_name) + 32], name[32], desc[64];
        struct drm_version v;
        int fd;
        int versioned;

        if (strncmp(e->d_name, "card", 4) != 0)
            continue;
        snprintf(candidate, sizeof(candidate), "%s/%s", dir, e->d_name);

        fd = open(candidate, O_RDWR | O_CLOEXEC);
        if (fd < 0) {
            chat("mirror: %s: %s", candidate, strerror(errno));
            continue;
        }

        memset(name, 0, sizeof(name));
        memset(desc, 0, sizeof(desc));
        memset(&v, 0, sizeof(v));
        v.name_len = sizeof(name) - 1;
        v.name = name;
        v.desc_len = sizeof(desc) - 1;
        v.desc = desc;

        versioned = 1;
        if (ioctl(fd, DRM_IOCTL_VERSION, &v) < 0) {
            /* No version ioctl means this is not a DRM node we understand, and a
             * node we do not understand is one we do not modeset.  Under a deny-list
             * that has to be tracked explicitly: "?" is not a board driver, so
             * without this flag an unreadable node would pass the test. */
            chat("mirror: %s answers no DRM_IOCTL_VERSION -- left alone", candidate);
            snprintf(name, sizeof(name), "?");
            versioned = 0;
        }

        /* Recorded before the allow-list refuses it, because "what IS in /dev/dri"
         * is half of the answer when there is no udl in there. */
        used += (size_t)snprintf(seen + used, used < seensz ? seensz - used : 0,
                                 "%s%s=%s", used ? " " : "", e->d_name, name);
        if (used >= seensz)
            used = seensz;      /* full; snprintf has already stopped writing */

        if (!versioned || is_board_driver(name) || strcmp(name, allow_name)) {
            chat("mirror: leaving %s (%s) alone", candidate, name);
            close(fd);
            continue;
        }

        chat("mirror: %s is \"%s\" %d.%d.%d (%s)", candidate, name, v.version_major,
             v.version_minor, v.version_patchlevel, desc);
        snprintf(path, pathsz, "%s", candidate);
        found = fd;
        break;
    }

    closedir(d);
    return found;
}

/* ── what the card can do ───────────────────────────────────────────────────────
 *
 * Every list ioctl here is two calls: once with the counts zeroed, so the kernel
 * fills in how many there are, and once with pointers to buffers of that size.  It is
 * not optional -- GETCONNECTOR with count_modes == 0 on entry is also what makes the
 * kernel re-probe the connector rather than answer from its cache, which is what turns
 * "the TV was switched on just now" into a mode list.
 */
struct target {
    uint32_t conn_id;
    uint32_t crtc_id;
    struct drm_mode_modeinfo mode;
    int connected;
};

/* Score a mode: how many whole times the panel fits into it.  Bigger is better, and
 * among equal factors the smaller mode wins because every pixel past the picture is a
 * byte of black going over USB for nothing. */
static int mode_scale(const struct drm_mode_modeinfo *m, uint32_t sw, uint32_t sh)
{
    int fx, fy;
    if (!m->hdisplay || !m->vdisplay || !sw || !sh)
        return 0;
    fx = (int)(m->hdisplay / sw);
    fy = (int)(m->vdisplay / sh);
    return fx < fy ? fx : fy;
}

static int select_mode(const struct drm_mode_modeinfo *modes, uint32_t count,
                       uint32_t w, uint32_t h, int native)
{
    int best = -1, best_scale = 0;
    uint32_t area = 0;
    for (uint32_t i = 0; i < count; i++) {
        const struct drm_mode_modeinfo *m = &modes[i];
        int scale = mode_scale(m, w, h);
        if (!scale || (m->flags & (DRM_MODE_FLAG_INTERLACE | DRM_MODE_FLAG_DBLSCAN)) ||
            (m->vrefresh && m->vrefresh < 24))
            continue;
        if (native)
            scale = 1;
        uint32_t pixels = (uint32_t)m->hdisplay * m->vdisplay;
        if (scale > best_scale || (scale == best_scale && (pixels < area ||
            (pixels == area && m->vrefresh == 60 && modes[best].vrefresh != 60)))) {
            best = (int)i;
            best_scale = scale;
            area = pixels;
        }
    }
    return best;
}

static int pick_target(int fd, uint32_t src_w, uint32_t src_h, int native, struct target *out)
{
    struct drm_mode_card_res res;
    uint32_t *conns = NULL, *crtcs = NULL;
    int rc = -1;
    uint32_t i;

    memset(out, 0, sizeof(*out));

    memset(&res, 0, sizeof(res));
    if (drm_call(fd, DRM_IOCTL_MODE_GETRESOURCES, &res) < 0) {
        chat("mirror: GETRESOURCES: %s", strerror(errno));
        return -1;
    }
    if (!res.count_connectors || !res.count_crtcs) {
        chat("mirror: the node has %u connectors and %u crtcs -- nothing to drive",
             res.count_connectors, res.count_crtcs);
        return -1;
    }

    uint32_t nconns = res.count_connectors, ncrtcs = res.count_crtcs;
    conns = calloc(nconns, sizeof(*conns));
    crtcs = calloc(ncrtcs, sizeof(*crtcs));
    if (!conns || !crtcs)
        goto out;

    res.connector_id_ptr = (uint64_t)(uintptr_t)conns;
    res.crtc_id_ptr = (uint64_t)(uintptr_t)crtcs;
    res.fb_id_ptr = 0;
    res.encoder_id_ptr = 0;
    res.count_fbs = 0;
    res.count_encoders = 0;
    if (drm_call(fd, DRM_IOCTL_MODE_GETRESOURCES, &res) < 0) {
        chat("mirror: GETRESOURCES (pass 2): %s", strerror(errno));
        goto out;
    }

    if (res.count_connectors != nconns || res.count_crtcs != ncrtcs)
        goto out;
    for (i = 0; i < res.count_connectors; i++) {
        struct drm_mode_get_connector conn;
        struct drm_mode_modeinfo *modes = NULL;
        uint32_t *encs = NULL;

        memset(&conn, 0, sizeof(conn));
        conn.connector_id = conns[i];
        if (drm_call(fd, DRM_IOCTL_MODE_GETCONNECTOR, &conn) < 0)
            continue;

        if (conn.connection != DRM_MODE_CONNECTED) {
            chat("mirror: connector %u is not connected", conns[i]);
            continue;
        }
        out->connected = 1;
        if (!conn.count_modes) {
            chat("mirror: connector %u is connected but offers no modes", conns[i]);
            continue;
        }

        uint32_t nmodes = conn.count_modes, nencs = conn.count_encoders;
        modes = calloc(nmodes, sizeof(*modes));
        encs = conn.count_encoders ? calloc(conn.count_encoders, sizeof(*encs)) : NULL;
        if (!modes) {
            free(encs);
            continue;
        }
        conn.modes_ptr = (uint64_t)(uintptr_t)modes;
        conn.encoders_ptr = (uint64_t)(uintptr_t)encs;
        conn.props_ptr = 0;
        conn.prop_values_ptr = 0;
        conn.count_props = 0;
        if ((nencs && !encs) || drm_call(fd, DRM_IOCTL_MODE_GETCONNECTOR, &conn) < 0 ||
            conn.count_modes != nmodes || conn.count_encoders != nencs ||
            conn.connection != DRM_MODE_CONNECTED) {
            free(modes);
            free(encs);
            continue;
        }

        int best = select_mode(modes, nmodes, src_w, src_h, native);
        if (best < 0) {
            free(modes);
            free(encs);
            continue;
        }

        /* The CRTC.  A connector that is already lit names its encoder, and that
         * encoder usually names its crtc; a cold one names neither, and then the
         * answer is the first crtc this connector's first encoder is allowed to
         * drive.  udl has exactly one of each, so both paths land in the same place
         * -- the long way round is written out because nothing here should depend on
         * that staying true. */
        {
            struct drm_mode_get_encoder enc;
            uint32_t enc_id = conn.encoder_id;

            if (!enc_id && encs && conn.count_encoders)
                enc_id = encs[0];

            memset(&enc, 0, sizeof(enc));
            enc.encoder_id = enc_id;
            if (enc_id && drm_call(fd, DRM_IOCTL_MODE_GETENCODER, &enc) == 0) {
                if (enc.crtc_id) {
                    out->crtc_id = enc.crtc_id;
                } else {
                    uint32_t k;
                    for (k = 0; k < res.count_crtcs && k < 32; k++) {
                        if (enc.possible_crtcs & (1u << k)) {
                            out->crtc_id = crtcs[k];
                            break;
                        }
                    }
                }
            }
            if (!out->crtc_id)
                out->crtc_id = crtcs[0];
        }

        out->conn_id = conns[i];
        out->mode = modes[best];
        rc = 0;

        free(modes);
        free(encs);
        break;
    }

out:
    free(conns);
    free(crtcs);
    return rc;
}

/* ── the destination ────────────────────────────────────────────────────────────
 *
 * One dumb buffer, one framebuffer object, one SETCRTC.  There is deliberately no
 * double buffering: udl has no scanout of its own to tear against -- the "display" is
 * a USB transfer that happens when DIRTYFB says so -- so a second buffer would double
 * the memory and the copying to solve a problem this device does not have.
 */
struct sink {
    int fd;
    uint32_t handle, fb_id, pitch;
    uint32_t w, h, bytespp;
    uint64_t size;
    uint8_t *pix;
};

static void sink_close(struct sink *k)
{
    if (k->pix) {
        munmap(k->pix, (size_t)k->size);
        k->pix = NULL;
    }
    if (k->fb_id) {
        unsigned int id = k->fb_id;
        drm_call(k->fd, DRM_IOCTL_MODE_RMFB, &id);
        k->fb_id = 0;
    }
    if (k->handle) {
        struct drm_mode_destroy_dumb d;
        memset(&d, 0, sizeof(d));
        d.handle = k->handle;
        drm_call(k->fd, DRM_IOCTL_MODE_DESTROY_DUMB, &d);
        k->handle = 0;
    }
}

static int sink_open(struct sink *k, int fd, const struct drm_mode_modeinfo *mode)
{
    struct drm_mode_create_dumb create;
    struct drm_mode_fb_cmd2 fb;
    struct drm_mode_map_dumb map;
    void *m;

    memset(k, 0, sizeof(*k));
    k->fd = fd;
    k->w = mode->hdisplay;
    k->h = mode->vdisplay;
    k->bytespp = !strcmp(allow_name, "udl") ? 2 : 4;

    memset(&create, 0, sizeof(create));
    create.width = k->w;
    create.height = k->h;
    create.bpp = k->bytespp * 8;
    if (drm_call(fd, DRM_IOCTL_MODE_CREATE_DUMB, &create) < 0) {
        note("mirror: CREATE_DUMB %ux%u: %s", k->w, k->h, strerror(errno));
        return -1;
    }
    k->handle = create.handle;
    k->pitch = create.pitch;
    k->size = create.size;
    if (k->pitch < k->w * k->bytespp || k->pitch % k->bytespp ||
        k->size < (uint64_t)k->pitch * k->h || k->size > SIZE_MAX) {
        sink_close(k);
        return -1;
    }

    memset(&fb, 0, sizeof(fb));
    fb.width = k->w;
    fb.height = k->h;
    fb.pixel_format = k->bytespp == 2 ? DRM_FORMAT_RGB565 : DRM_FORMAT_XRGB8888;
    fb.handles[0] = k->handle;
    fb.pitches[0] = k->pitch;
    if (drm_call(fd, DRM_IOCTL_MODE_ADDFB2, &fb) < 0) {
        note("mirror: ADDFB2: %s", strerror(errno));
        sink_close(k);
        return -1;
    }
    k->fb_id = fb.fb_id;

    memset(&map, 0, sizeof(map));
    map.handle = k->handle;
    if (drm_call(fd, DRM_IOCTL_MODE_MAP_DUMB, &map) < 0) {
        note("mirror: MAP_DUMB: %s", strerror(errno));
        sink_close(k);
        return -1;
    }
    m = mmap(NULL, (size_t)k->size, PROT_READ | PROT_WRITE, MAP_SHARED, fd,
             (off_t)map.offset);
    if (m == MAP_FAILED) {
        note("mirror: mmap of the dumb buffer: %s", strerror(errno));
        sink_close(k);
        return -1;
    }
    k->pix = m;

    /* Black, once.  Everything outside the centred picture is written here and never
     * again, so the letterbox costs one memset for the life of the session. */
    memset(k->pix, 0, (size_t)k->size);
    return 0;
}

/* ── the copy ───────────────────────────────────────────────────────────────────
 *
 * Layout is fixed for the session: an integer scale factor and a centred origin.  If
 * the mode is smaller than the panel in either direction -- which no HDMI monitor
 * does, but a badly-read EDID might -- the factor is 1 and the picture is cropped
 * rather than squeezed, because a cropped picture still says what is wrong with it.
 */
struct layout {
    int scale;
    uint32_t off_x, off_y;   /* in destination pixels */
    uint32_t src_w, src_h;   /* the part of the source that is visible */
};

static void layout_compute(struct layout *l, const struct source *s,
                           const struct sink *k, int force_one)
{
    int fx, fy;

    fx = (int)(k->w / s->w);
    fy = (int)(k->h / s->h);
    l->scale = fx < fy ? fx : fy;
    if (l->scale < 1 || force_one)
        l->scale = 1;

    l->src_w = s->w;
    l->src_h = s->h;
    if (l->src_w * (uint32_t)l->scale > k->w)
        l->src_w = k->w / (uint32_t)l->scale;
    if (l->src_h * (uint32_t)l->scale > k->h)
        l->src_h = k->h / (uint32_t)l->scale;

    l->off_x = (k->w - l->src_w * (uint32_t)l->scale) / 2;
    l->off_y = (k->h - l->src_h * (uint32_t)l->scale) / 2;
}

static inline uint32_t widen565(uint16_t p)
{
    /* Replicate the high bits into the low ones rather than shifting in zeros, so
     * full-scale stays full-scale: 0x1f must become 0xff and not 0xf8, or white comes
     * out grey on the second screen and matches nothing on the first. */
    uint32_t r = (p >> 11) & 0x1f, g = (p >> 5) & 0x3f, b = p & 0x1f;
    r = (r << 3) | (r >> 2);
    g = (g << 2) | (g >> 4);
    b = (b << 3) | (b >> 2);
    return (r << 16) | (g << 8) | b;
}

static void prepare_row(uint8_t *row, const uint8_t *src, uint32_t src_bytes,
                        uint32_t dst_bytes, uint32_t width, unsigned scale)
{
    if (src_bytes == dst_bytes)
        memcpy(row, src, (size_t)width * src_bytes);
    else if (dst_bytes == 2)
        pack565((uint16_t *)row, (const uint32_t *)src, width);
    else
        for (uint32_t x = 0; x < width; ++x)
            ((uint32_t *)row)[x] = widen565(((const uint16_t *)src)[x]);

    /* Optional integer zoom for manual sessions. Expand backwards in place. */
    if (scale > 1) {
        for (uint32_t x = width; x-- > 0;) {
            for (uint32_t i = 0; i < scale; i++) {
                if (dst_bytes == 2)
                    ((uint16_t *)row)[x * scale + i] = ((uint16_t *)row)[x];
                else
                    ((uint32_t *)row)[x * scale + i] = ((uint32_t *)row)[x];
            }
        }
    }
}

static unsigned copy_frame(const struct source *s, const struct sink *k,
                           const struct layout *l, uint8_t *row, struct drm_clip_rect *clips)
{
    const unsigned tiles = (l->src_w + TILE_WIDTH - 1) / TILE_WIDTH;
    const uint32_t step = l->scale * k->bytespp;
    const size_t width = (size_t)l->src_w * step;
    unsigned n = 0;
    for (uint32_t top = 0; top < l->src_h; top += TILE_HEIGHT) {
        /* HDMI modes have 16-bit dimensions. Only clear the visible tiles. */
        uint8_t changed[(UINT16_MAX + TILE_WIDTH - 1) / TILE_WIDTH];
        memset(changed, 0, tiles);
        uint32_t bottom = top + TILE_HEIGHT;
        if (bottom > l->src_h) bottom = l->src_h;
        for (uint32_t y = top; y < bottom; y++) {
            const uint8_t *src = s->pix + (size_t)y * s->stride;
            uint8_t *dst = k->pix + (size_t)(l->off_y + y * l->scale) * k->pitch +
                           (size_t)l->off_x * k->bytespp;
            prepare_row(row, src, s->bytespp, k->bytespp, l->src_w, l->scale);
            if (!memcmp(row, dst, width)) continue;
            for (unsigned t = 0; t < tiles; t++) {
                size_t off = (size_t)t * TILE_WIDTH * step;
                size_t len = (size_t)TILE_WIDTH * step;
                if (len > width - off) len = width - off;
                if (!changed[t] && !memcmp(row + off, dst + off, len)) continue;
                changed[t] = 1;
                for (int i = 0; i < l->scale; i++)
                    memcpy(dst + (size_t)i * k->pitch + off, row + off, len);
            }
        }

        /* Merge horizontal runs and identical runs on adjoining bands.
         * Once clips overflow, still copy every row before the full refresh. */
        for (unsigned t = 0; t < tiles && n <= MAX_CLIPS;) {
            if (!changed[t]) { ++t; continue; }
            unsigned left = t++;
            while (t < tiles && changed[t]) ++t;
            unsigned right = t == tiles ? l->src_w : t * TILE_WIDTH;
            struct drm_clip_rect rect = {
                l->off_x + left * TILE_WIDTH * l->scale, l->off_y + top * l->scale,
                l->off_x + right * l->scale, l->off_y + bottom * l->scale
            };
            unsigned i = 0;
            for (; i < n; i++) {
                if (clips[i].x1 == rect.x1 && clips[i].x2 == rect.x2 && clips[i].y2 == rect.y1) {
                    clips[i].y2 = rect.y2;
                    break;
                }
            }
            if (i == n) {
                if (n < MAX_CLIPS) clips[n] = rect;
                n++;
            }
        }
    }
    if (n <= MAX_CLIPS) return n;
    clips[0] = (struct drm_clip_rect){ l->off_x, l->off_y,
        l->off_x + l->src_w * l->scale, l->off_y + l->src_h * l->scale };
    return 1;
}

static int send_panel(int fd, uint8_t *data, size_t bytes)
{
    (void)fd;
    dv_put32(data-4, (uint32_t)bytes);
    return fwrite(data-4, 1, bytes+4, stdout) != bytes+4 || fflush(stdout);
}

/* Standalone DVF1 capture for recording or piping to a receiver. */
static int stream_session(const char *fbpath, int once, int pull)
{
    if (isatty(STDOUT_FILENO)) {
        note("mirror: redirect -w to a binary stream or a file");
        return 2;
    }
    struct dv_capture *capture = dv_capture_open(fbpath);
    if (!capture) {
        note("mirror: cannot open %s as a %dx%d panel", fbpath, DV_WIDTH, DV_HEIGHT);
        return 1;
    }
    struct pacing pace = { .fps = 30 };
    struct stream_pad pad = {.fd=-1};
    struct stream_output_worker output = {0};
    int result = 0;
    while (!stop_requested) {
        /* The LAN service owns pacing. Never sample or queue another
         * frame until the authenticated viewer asks for it. */
        int audio=0;
        if (pull) {
            int cmd=getchar();
            if (cmd=='V') {
                if (stream_request(&output,capture,STDOUT_FILENO,send_panel)) { result=1; break; }
                if (once) break;
                continue;
            }
            if (cmd=='R') { stream_pad_close(&pad); continue; }
            if (cmd=='I') {
                uint8_t state[8];
                if (fread(state,1,8,stdin)!=8 || stream_pad_apply(&pad,state)) { result=1; break; }
                continue;
            }
            if (stream_drain(&output)) { result=1; break; }
            audio=cmd=='A' || cmd=='B';
            if (cmd=='P' || cmd=='B') {
                uint8_t state[8];
                if (fread(state,1,8,stdin)!=8 || stream_pad_apply(&pad,state)) { result=1; break; }
            } else if (cmd=='F' || cmd=='A') stream_pad_close(&pad);
            else break;
        }
        uint64_t start = now_us();
        uint8_t *data;
        size_t bytes = dv_capture_pull(capture,audio,&data);
        if (pull) {
            if (send_panel(STDOUT_FILENO,data,bytes)) {
                result = 1;
                break;
            }
            if (once) break;
            continue;
        }
        if (bytes) {
            if (fwrite(capture->packet, 1, bytes, stdout) != bytes || fflush(stdout)) {
                note("mirror: stream interrupted: %s", strerror(errno));
                result = 1;
                break;
            }
            chat("mirror: DVF1 frame %u, %zu bytes", dv_get16(capture->packet + 4), bytes);
        }
        if (once) break;
        unsigned delay = frame_delay(&pace, start, now_us(), bytes != 0);
        if (delay && !stop_requested) {
            struct timespec wait = { .tv_nsec = (long)delay * 1000 };
            nanosleep(&wait, NULL);
        }
    }
    stream_pad_close(&pad);
    if (stream_drain(&output)) result=1;
    dv_capture_close(capture);
    return result;
}

/* ── one session ────────────────────────────────────────────────────────────────
 *
 * Runs until the adapter goes away, the connector changes under us, or a signal
 * arrives.  Everything it allocates it frees; the caller loops.
 */
static void display_sample(const struct sink *snk, const char *speed, unsigned target,
                           unsigned sampled, unsigned sent, uint64_t elapsed)
{
    /* The port cannot run USB Debug and a display simultaneously. Keep the
     * last non-idle interval in tmpfs for inspection after undocking. */
    if (!sent || !elapsed) return;
    unsigned tenths = (unsigned)((sent * 10000000ULL + elapsed / 2) / elapsed);
    char stats[192];
    snprintf(stats, sizeof(stats), "%ux%u %u bpp, USB %.12s Mb/s, target %u fps, "
             "%u.%u updates/s (%u updates, %u samples in %llu ms)",
             snk->w, snk->h, snk->bytespp * 8, speed, target, tenths / 10, tenths % 10,
             sent, sampled, (unsigned long long)(elapsed / 1000));
    publish_record(LAST_PATH, stats);
    chat("mirror: %s", stats);
}

static int mirror_session(int fd, const char *node, const char *fbpath, int force_one,
                          int once)
{
    struct source src;
    struct sink snk;
    struct target tgt;
    struct layout lay;
    struct drm_mode_crtc crtc;
    struct drm_clip_rect clips[MAX_CLIPS];
    uint8_t *row = NULL;
    int rc = -1;

    if (source_open(&src, fbpath, note, chat) < 0) {
        report(STAGE_FAILED, "mirror: cannot read the panel at %s", fbpath);
        return -1;
    }
    if (pick_target(fd, src.w, src.h, force_one, &tgt) < 0) {
        if (tgt.connected)
            report(STAGE_NO_MODE, "mirror: %s has no progressive mode fitting %ux%u",
                   node, src.w, src.h);
        else
            report(STAGE_NO_OUTPUT, "mirror: %s is waiting for a monitor", node);
        source_close(&src);
        return -1;
    }
    if (drm_call(fd, DRM_IOCTL_SET_MASTER, NULL) < 0)
        chat("mirror: SET_MASTER: %s", strerror(errno));
    if (sink_open(&snk, fd, &tgt.mode) < 0) {
        report(STAGE_FAILED, "mirror: cannot create a display buffer on %s", node);
        source_close(&src);
        return -1;
    }

    layout_compute(&lay, &src, &snk, force_one);
    row = malloc((size_t)snk.w * snk.bytespp);
    if (!row) {
        report(STAGE_FAILED, "mirror: no memory for a scanline");
        goto out;
    }
    /* udl processes the entire plane on enable. Give it a real frame
     * immediately, including black margins in a larger output mode. */
    copy_frame(&src, &snk, &lay, row, clips);
    memset(&crtc, 0, sizeof(crtc));
    crtc.set_connectors_ptr = (uint64_t)(uintptr_t)&tgt.conn_id;
    crtc.count_connectors = 1;
    crtc.crtc_id = tgt.crtc_id;
    crtc.fb_id = snk.fb_id;
    crtc.mode_valid = 1;
    crtc.mode = tgt.mode;
    if (drm_call(fd, DRM_IOCTL_MODE_SETCRTC, &crtc) < 0) {
        report(STAGE_FAILED, "mirror: SETCRTC on %s: %s", node, strerror(errno));
        goto out;
    }
    report(STAGE_MIRRORING, "mirror: %s %ux%u %u bpp from %ux%u at %dx, target 30 fps",
           node, snk.w, snk.h, snk.bytespp * 8, src.w, src.h, lay.scale);

    char speed[16] = "?", path[128];
    const char *card = strrchr(node, '/');
    if (card && !strcmp(allow_name, "udl")) {
        /* DRM's parent is the bound USB interface, one level below the device. */
        snprintf(path, sizeof(path), "/sys/class/drm/%.32s/device/../speed", card + 1);
        read_line_file(path, speed, sizeof(speed));
    }
    uint64_t sample = now_us(), last_check = sample;
    struct pacing pace = { .fps = 30, .last_motion = sample };
    unsigned sent = 0, sampled = 0;
    rc = 0;
    while (!once && !stop_requested) {
        uint64_t start = now_us();
        unsigned nclips = copy_frame(&src, &snk, &lay, row, clips);
        if (nclips) {
            struct drm_mode_fb_dirty_cmd dirty = {
                .fb_id = snk.fb_id, .num_clips = nclips,
                .clips_ptr = (uint64_t)(uintptr_t)clips
            };
            if (drm_call(fd, DRM_IOCTL_MODE_DIRTYFB, &dirty) < 0) {
                if (errno == ENODEV || errno == ENOENT || errno == EIO)
                    report(STAGE_NO_UDL, "mirror: %s disconnected", node);
                else {
                    report(STAGE_FAILED, "mirror: DIRTYFB on %s: %s", node, strerror(errno));
                    rc = -1;
                }
                break;
            }
            sent++;
        }
        sampled++;
        uint64_t end = now_us();
        unsigned delay = frame_delay(&pace, start, end, nclips != 0);
        if (end - sample >= 5000000) {
            display_sample(&snk, speed, pace.fps, sampled, sent, end - sample);
            sample = end;
            sampled = sent = 0;
        }
        if (end - last_check >= RECHECK_MS * 1000u) {
            /* count_modes=0 forces a synchronous EDID read over USB. During
             * motion use the kernel's connector polling, then refresh the
             * mode list at idle to detect a monitor swap. */
            if (end - pace.last_motion < 300000) {
                struct drm_mode_modeinfo dummy;
                struct drm_mode_get_connector conn = {
                    .connector_id = tgt.conn_id, .count_modes = 1,
                    .modes_ptr = (uint64_t)(uintptr_t)&dummy
                };
                if (drm_call(fd, DRM_IOCTL_MODE_GETCONNECTOR, &conn) < 0 ||
                    conn.connection != DRM_MODE_CONNECTED)
                    break;
            } else {
                struct target again;
                if (pick_target(fd, src.w, src.h, force_one, &again) < 0 ||
                    again.conn_id != tgt.conn_id ||
                    memcmp(&again.mode, &tgt.mode, sizeof(tgt.mode)))
                    break;
            }
            last_check = end;
            uint64_t elapsed = now_us() - end;
            delay = elapsed < delay ? delay - (unsigned)elapsed : 0;
        }
        if (delay && !stop_requested) {
            struct timespec wait = { .tv_nsec = (long)delay * 1000 };
            nanosleep(&wait, NULL);
        }
    }

out:
    free(row);
    sink_close(&snk);
    source_close(&src);
    return rc;
}

static void usage(void)
{
    printf(
"diamond-mirror -- mirror /dev/fb0 onto a USB-attached display adapter.\n"
"\n"
"  -f PATH   source framebuffer (default /dev/fb0)\n"
"  -n NAME   require a specific external DRM driver (default udl)\n"
"  -1        prefer the smallest fitting mode, centred at native size\n"
"  -o        mirror one frame and exit, for testing\n"
"  -w        send a 640x480 RGB565 DVF1 byte stream on stdout instead of DRM\n"
"  -p        reply to each F on stdin with a little-endian length and DVF1 frame\n"
"  -q        report streaming protocol support without opening the panel\n"
"  -s        scan without changing the display\n"
"  -v        print device selection and frame statistics\n"
"  -h        show this help\n"
"\n"
"PID 1 runs diamond-mirror -n udl -1 while a compatible USB adapter is present.\n"
"Status and update counts appear in " STATUS_PATH ".\n");
}

int main(int argc, char **argv)
{
    const char *fbpath = "/dev/fb0";
    int force_one = 0, once = 0, scan_only = 0, pull = 0;
    int opt;
    struct sigaction sa;

    while ((opt = getopt(argc, argv, "f:n:1oswpqvh")) != -1) {
        switch (opt) {
        case 'f': fbpath = optarg; break;
        case 'n': allow_name = optarg; break;
        case '1': force_one = 1; break;
        /* Neither of the by-hand modes publishes: somebody looking at a dock from a
         * shell must not overwrite the status the running service is showing on the
         * dashboard. */
        case 'o': once = 1; publishing = 0; break;
        case 'w': stream_output = 1; publishing = 0; break;
        case 'p': stream_output = 1; publishing = 0; pull = 1; break;
        case 'q': puts("diamond-av/2"); return 0;
        case 's': scan_only = 1; verbose = 1; publishing = 0; break;
        case 'v': verbose = 1; break;
        case 'h': usage(); return 0;
        default:  usage(); return 2;
        }
    }

    /* SA_RESTART deliberately off: the point of the handler is to break the nap and
     * the ioctl retry loop, and a restarted nanosleep would sit out its full interval
     * before anything noticed the signal. */
    memset(&sa, 0, sizeof(sa));
    sa.sa_handler = on_signal;
    sigaction(SIGINT, &sa, NULL);
    sigaction(SIGTERM, &sa, NULL);
    sigaction(SIGHUP, &sa, NULL);

    if (stream_output) {
        if (scan_only) {
            note("mirror: select either -s or -w");
            return 2;
        }
        signal(SIGPIPE, SIG_IGN);
        return stream_session(fbpath, once, pull);
    }

    if (scan_only) {
        char node[288], seen[256];
        int fd = open_mirror_node(node, sizeof(node), seen, sizeof(seen));
        if (fd == -2) {
            note("mirror: there is no /dev/dri at all -- no DRM driver has "
                 "registered a card, so nothing could appear as one");
            return 1;
        }
        if (fd < 0) {
            /* The same three-way answer the service gives, because this is the
             * command somebody runs when the service has already told them
             * something they want to check by hand. */
            explain_no_node(seen);
            return 1;
        }
        {
            struct source src;
            struct target tgt;
            int ok = 0;
            if (source_open(&src, fbpath, note, chat) == 0) {
                note("mirror: source %s is %ux%u, %u bpp, %u byte line",
                     fbpath, src.w, src.h, src.bytespp * 8, src.stride);
                if (pick_target(fd, src.w, src.h, force_one, &tgt) == 0) {
                    struct sink fake;
                    struct layout lay;
                    memset(&fake, 0, sizeof(fake));
                    fake.w = tgt.mode.hdisplay;
                    fake.h = tgt.mode.vdisplay;
                    layout_compute(&lay, &src, &fake, force_one);
                    note("mirror: %s would drive connector %u on crtc %u at %ux%u "
                         "\"%s\", %dx integer scale at +%u+%u",
                         node, tgt.conn_id, tgt.crtc_id, tgt.mode.hdisplay,
                         tgt.mode.vdisplay, tgt.mode.name, lay.scale, lay.off_x,
                         lay.off_y);
                    ok = 1;
                } else {
                    note("mirror: %s is present but has %s", node,
                         tgt.connected ? "no usable mode" : "nothing connected");
                }
                source_close(&src);
            }
            close(fd);
            return ok ? 0 : 1;
        }
    }

    /* Said before the first scan so that the status file exists from the moment the
     * service does.  Without it there is a window -- short, but real, and longer on
     * a board that is still loading modules -- in which a running mirror has published
     * nothing, and the dashboard reads a missing file as a mirror that never started.
     * That is the exact confusion this whole mechanism was added to end. */
    report(STAGE_START, "mirror: started, looking for a DisplayLink adapter");

    while (!stop_requested) {
        char node[288], seen[256];
        int fd = open_mirror_node(node, sizeof(node), seen, sizeof(seen));

        if (fd == -2) {
            report(STAGE_NO_DRI,
                   "mirror: there is no /dev/dri at all -- no DRM driver has "
                   "registered a card yet.");
            if (once)
                return 1;
            nap(SCAN_INTERVAL_MS);
            continue;
        }
        if (fd < 0) {
            explain_no_node(seen);
            if (once)
                return 1;
            nap(SCAN_INTERVAL_MS);
            continue;
        }

        if (mirror_session(fd, node, fbpath, force_one, once) < 0 && once) {
            close(fd);
            return 1;
        }
        close(fd);

        if (once)
            return 0;
        /* A session that ended because the connector was not ready yet comes straight
         * back round; the scan interval is what keeps that from being a spin. */
        nap(SCAN_INTERVAL_MS);
    }

    report(STAGE_STOPPED, "mirror: stopped");
    return 0;
}
