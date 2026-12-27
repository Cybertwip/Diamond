/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#ifndef DIAMOND_APP_KEYBOARD_H
#define DIAMOND_APP_KEYBOARD_H
#include <X11/extensions/Xfixes.h>
#include <time.h>
#include <strings.h>

/* /tmp is private to the running session. The guest requests visibility
 * only. Keystrokes stay on the existing XTest path to the focus owner. */
#define DIAMOND_IME_PATH "/tmp/diamond-ime-request"

static inline char diamond_ime_request(void) {
    struct stat st;
    char kind = 0;
    /* Take the published file before reading. A focus change during read
     * atomically replaces the request and will be picked up next frame. */
    if (rename(DIAMOND_IME_PATH, DIAMOND_IME_PATH ".read")) return 0;
    int fd = open(DIAMOND_IME_PATH ".read", O_RDONLY | O_NONBLOCK | O_NOFOLLOW | O_CLOEXEC);
    if (fd >= 0) {
        if (!fstat(fd, &st) && S_ISREG(st.st_mode) && st.st_uid == 65534 && st.st_size == 1 &&
            read(fd, &kind, 1) != 1) kind = 0;
        close(fd);
    }
    unlink(DIAMOND_IME_PATH ".read");
    return kind == 'T' || kind == 'P' || kind == 'H' ? kind : 0;
}

/* Wine may create an unnamed IDC_IBEAM from a Windows bitmap. Check both
 * end caps, a thin stem and a centred hotspot to exclude arrows and crosses. */
static inline bool diamond_text_cursor(const XFixesCursorImage *cursor) {
    if (!cursor) return false;
    if (cursor->name && *cursor->name)
        return !strcasecmp(cursor->name, "text") || !strcasecmp(cursor->name, "xterm") ||
               !strcasecmp(cursor->name, "ibeam") || !strcasecmp(cursor->name, "vertical-text");
    int w = cursor->width, h = cursor->height, left = w, right = -1, top = h, bottom = -1;
    if (w > 128 || h > 128 || !cursor->pixels) return false;
    int spans[128] = {0};
    for (int y = 0; y < h; ++y) {
        int start = w;
        for (int x = 0; x < w; ++x) {
            if (!(cursor->pixels[y*w+x] & 0x80000000UL)) continue;
            if (x < start) start = x;
            if (x < left) left = x;
            if (x > right) right = x;
            if (y < top) top = y;
            bottom = y;
            spans[y] = x - start + 1;
        }
    }
    int height = bottom - top + 1, width = right - left + 1;
    if (height < 9 || width < 4 || width >= height ||
        abs(2*cursor->xhot - left - right) > width/2 + 1 ||
        abs(2*cursor->yhot - top - bottom) > height/2) return false;
    bool upper = false, lower = false;
    for (int i = 0; i < height/3; ++i) {
        upper |= spans[top+i] * 4 >= width * 3;
        lower |= spans[bottom-i] * 4 >= width * 3;
    }
    for (int y = top + height/3; y <= bottom - height/3; ++y)
        if (!spans[y] || spans[y]*3 > width*2) return false;
    return upper && lower;
}

struct diamond_ime {
    bool android, windows, editing;
    uint64_t check_at;
    char pending;
};
static inline uint64_t diamond_ime_time(void) {
    struct timespec now;
    clock_gettime(CLOCK_MONOTONIC, &now);
    return (uint64_t)now.tv_sec * 1000 + now.tv_nsec / 1000000;
}
static inline void diamond_ime_click(struct diamond_ime *ime) {
    if (ime->windows) ime->check_at = diamond_ime_time() + 40;
}
static inline void diamond_ime_poll(struct diamond_ime *ime, Display *display) {
    if (ime->android) {
        char request = diamond_ime_request();
        if (request) ime->pending = request;
    }
    if (!ime->check_at || diamond_ime_time() < ime->check_at) return;
    ime->check_at = 0;
    int event, error;
    if (!XFixesQueryExtension(display, &event, &error)) return;
    XFixesCursorImage *cursor = XFixesGetCursorImage(display);
    if (cursor) {
        bool text = diamond_text_cursor(cursor);
        XFree(cursor);
        if (text || ime->editing) ime->pending = text ? 'T' : 'H';
        ime->editing = text;
    }
}
#endif
