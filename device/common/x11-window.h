/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#ifndef DIAMOND_X11_WINDOW_H
#define DIAMOND_X11_WINDOW_H
#include <X11/Xutil.h>
#include <stdbool.h>
#include <string.h>
#include <strings.h>

/* The minimal X server need not have a cursor font. The top left pixel is
 * the hotspot in both the XWD framebuffer and the software cursor. */
static const char diamond_arrow[][17] = {
    "#",
    "##",
    "#.#",
    "#..#",
    "#...#",
    "#....#",
    "#.....#",
    "#......#",
    "#.......#",
    "#........#",
    "#.........#",
    "#..........#",
    "#......######",
    "#...#..#",
    "#..# #..#",
    "#.#  #..#",
    "##    #..#",
    "#     #..#",
    "       ##",
};
enum { DIAMOND_ARROW_HEIGHT = sizeof diamond_arrow / sizeof diamond_arrow[0] };

static inline void diamond_root_pointer(Display *display) {
    Window root = DefaultRootWindow(display);
    unsigned char bits[DIAMOND_ARROW_HEIGHT * 2] = {0}, mask[sizeof bits] = {0};
    for (unsigned y = 0; y < DIAMOND_ARROW_HEIGHT; ++y) {
        for (unsigned x = 0; diamond_arrow[y][x]; ++x) {
            unsigned i = y * 2 + x / 8, bit = 1u << (x % 8);
            if (diamond_arrow[y][x] != ' ') mask[i] |= bit;
            if (diamond_arrow[y][x] == '.') bits[i] |= bit;
        }
    }
    Pixmap shape = XCreateBitmapFromData(display, root, (char *)bits, 16, DIAMOND_ARROW_HEIGHT);
    Pixmap outline = XCreateBitmapFromData(display, root, (char *)mask, 16, DIAMOND_ARROW_HEIGHT);
    if (shape && outline) {
        XColor white = {.red = 65535, .green = 65535, .blue = 65535}, black = {0};
        Cursor cursor = XCreatePixmapCursor(display, shape, outline, &white, &black, 0, 0);
        XDefineCursor(display, root, cursor);
        XFreeCursor(display, cursor);
    }
    if (shape) XFreePixmap(display, shape);
    if (outline) XFreePixmap(display, outline);
}

/* Keep the client geometry for fixed dialogs and Wine top-level windows.
 * Wine can also create tiny auxiliary windows without a transient owner.
 * Forcing those to fill the screen can cover the actual input target. */
static inline bool diamond_client_geometry(Display *display, Window window) {
    XClassHint cls = {0};
    if (XGetClassHint(display, window, &cls)) {
        const char *suffix = cls.res_class ? strrchr(cls.res_class, '.') : NULL;
        bool wine = suffix && !strcasecmp(suffix, ".exe");
        if (cls.res_name) XFree(cls.res_name);
        if (cls.res_class) XFree(cls.res_class);
        if (wine) return true;
    }
    XSizeHints hints;
    long supplied;
    return XGetWMNormalHints(display, window, &hints, &supplied)
        && (hints.flags & (PMinSize | PMaxSize)) == (PMinSize | PMaxSize)
        && hints.min_width == hints.max_width && hints.min_height == hints.max_height;
}
#endif
