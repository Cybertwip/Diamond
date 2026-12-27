/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
/* Read-only fbdev mapping shared by the udl mirror and paired video sender.
 * The Linux UAPI layouts are also used by the standalone host tests. */
#ifndef DIAMOND_PANEL_CAPTURE_H
#define DIAMOND_PANEL_CAPTURE_H
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <unistd.h>
#include "../../common/usb-video/encode.h"
#ifdef __ARM_NEON
#include <arm_neon.h>
#endif

#define FBIOGET_VSCREENINFO 0x4600u
#define FBIOGET_FSCREENINFO 0x4602u

struct fb_bitfield {
    uint32_t offset, length, msb_right;
};

struct fb_var_screeninfo {
    uint32_t xres, yres, xres_virtual, yres_virtual, xoffset, yoffset;
    uint32_t bits_per_pixel, grayscale;
    struct fb_bitfield red, green, blue, transp;
    uint32_t nonstd, activate, height, width, accel_flags;
    uint32_t pixclock, left_margin, right_margin, upper_margin, lower_margin;
    uint32_t hsync_len, vsync_len, sync, vmode, rotate, colorspace;
    uint32_t reserved[4];
};

struct fb_fix_screeninfo {
    char          id[16];
    unsigned long smem_start;
    uint32_t      smem_len, type, type_aux, visual;
    uint16_t      xpanstep, ypanstep, ywrapstep;
    uint32_t      line_length;
    unsigned long mmio_start;
    uint32_t      mmio_len, accel;
    uint16_t      capabilities, reserved[2];
};

struct source {
    int fd;
    const uint8_t *pix;
    size_t map_len;
    uint32_t w, h, stride, bytespp;
    int rgb565;
};

typedef void (*panel_log)(const char *format, ...);
static int source_open(struct source *s, const char *path, panel_log note, panel_log chat)
{
    struct fb_var_screeninfo var;
    struct fb_fix_screeninfo fix;
    void *m;

    memset(s, 0, sizeof(*s));
    s->fd = open(path, O_RDONLY | O_CLOEXEC);
    if (s->fd < 0) {
        if (chat) chat("mirror: %s: %s", path, strerror(errno));
        return -1;
    }

    memset(&var, 0, sizeof(var));
    memset(&fix, 0, sizeof(fix));
    if (ioctl(s->fd, FBIOGET_VSCREENINFO, &var) < 0 ||
        ioctl(s->fd, FBIOGET_FSCREENINFO, &fix) < 0) {
        if (note) note("mirror: %s: FBIOGET_?SCREENINFO: %s", path, strerror(errno));
        close(s->fd);
        s->fd = -1;
        return -1;
    }

    s->w = var.xres;
    s->h = var.yres;
    s->stride = fix.line_length;
    s->bytespp = var.bits_per_pixel / 8;

    if (var.bits_per_pixel == 16 && var.red.offset == 11 && var.green.offset == 5 &&
        var.blue.offset == 0 && var.red.length == 5 && var.green.length == 6 && var.blue.length == 5) {
        s->rgb565 = 1;
    } else if (var.bits_per_pixel != 32 || var.red.offset != 16 || var.green.offset != 8 ||
               var.blue.offset || var.red.length != 8 || var.green.length != 8 || var.blue.length != 8) {
        if (note) note("mirror: %s needs RGB565 or XRGB8888", path);
        close(s->fd);
        s->fd = -1;
        return -1;
    }
    if (!s->w || !s->h || var.xoffset || var.yoffset || s->stride % s->bytespp ||
        s->w > s->stride / s->bytespp || (uint64_t)s->stride * s->h > fix.smem_len) {
        if (note) note("mirror: %s reports %ux%u with a %u byte line -- refusing it",
             path, s->w, s->h, s->stride);
        close(s->fd);
        s->fd = -1;
        return -1;
    }

    /* yres and not yres_virtual: a panned framebuffer would need the offset applied
     * per frame and simplefb never pans.  Mapping only what is displayed also means
     * a driver that lies about the virtual size cannot walk this off the end. */
    s->map_len = (size_t)s->stride * s->h;
    m = mmap(NULL, s->map_len, PROT_READ, MAP_SHARED, s->fd, 0);
    if (m == MAP_FAILED) {
        if (note) note("mirror: %s: mmap: %s", path, strerror(errno));
        close(s->fd);
        s->fd = -1;
        return -1;
    }
    s->pix = m;
    return 0;
}

static void source_close(struct source *s)
{
    if (s->pix) {
        munmap((void *)s->pix, s->map_len);
        s->pix = NULL;
    }
    if (s->fd >= 0) {
        close(s->fd);
        s->fd = -1;
    }
}

/* Read the write-combined panel once, in scanline order. Compare after
 * packing, so changes in X and discarded low bits cause no USB traffic.
 */
static void pack565(uint16_t *out, const uint32_t *in, uint32_t count)
{
#ifdef __ARM_NEON
    for (; count >= 8; count -= 8, in += 8, out += 8) {
        uint8x8x4_t bgrx = vld4_u8((const uint8_t *)in);
        uint16x8_t r = vshlq_n_u16(vmovl_u8(bgrx.val[2]), 8);
        uint16x8_t g = vshlq_n_u16(vmovl_u8(bgrx.val[1]), 8);
        uint16x8_t b = vshlq_n_u16(vmovl_u8(bgrx.val[0]), 8);
        vst1q_u16(out, vsriq_n_u16(vsriq_n_u16(r, g, 5), b, 11));
    }
#endif
    for (uint32_t i = 0; i < count; ++i) {
        uint32_t p = in[i];
        out[i] = ((p >> 8) & 0xf800) | ((p >> 5) & 0x7e0) | ((p >> 3) & 0x1f);
    }
}

/* A connection owns its own previous image. Only an explicit request opens
 * the panel. The sender neither polls in the background nor queues frames. */
enum { DV_PCM_BYTES=32768, DV_PREFIX=64, DV_AV_HEADER=8 };
struct dv_capture {
    struct source panel;
    uint16_t pixels[DV_PIXELS];
    uint8_t wire[DV_PREFIX + DV_AV_HEADER + DV_MAX_PACKET + 4 + DV_PCM_BYTES];
    uint8_t *packet;
    int playback;
    uint16_t sequence;
    int first;
};

static struct dv_capture *dv_capture_open(const char *path)
{
    struct dv_capture *c = calloc(1, sizeof *c);
    if (!c) return NULL;
    if (source_open(&c->panel, path, NULL, NULL) ||
        c->panel.w != DV_WIDTH || c->panel.h != DV_HEIGHT) {
        source_close(&c->panel);
        free(c);
        return NULL;
    }
    c->first = 1;
    c->packet = c->wire + DV_PREFIX + DV_AV_HEADER;
    c->playback = -1;
    return c;
}

static void dv_capture_close(struct dv_capture *c)
{
    if (!c) return;
    if (c->playback>=0) close(c->playback);
    source_close(&c->panel);
    free(c);
}

static size_t dv_capture_next(struct dv_capture *c)
{
    uint16_t row[DV_WIDTH];
    uint8_t dirty[DV_TILES] = {0};
    const struct source *s = &c->panel;
    for (unsigned y = 0; y < DV_HEIGHT; ++y) {
        const uint8_t *src = s->pix + (size_t)y * s->stride;
        uint16_t *dst = c->pixels + y * DV_WIDTH;
        if (s->rgb565) memcpy(row, src, sizeof row);
        else pack565(row, (const uint32_t *)src, DV_WIDTH);
        if (!c->first) {
            if (!memcmp(row, dst, sizeof row)) continue;
            uint8_t *tiles = dirty + (y / DV_TH) * DV_COLS;
            for (unsigned t = 0; t < DV_COLS; ++t) {
                unsigned off = t * DV_TW;
                if (!tiles[t] && memcmp(row + off, dst + off, DV_TW * sizeof *row))
                    tiles[t] = 1;
            }
        }
        memcpy(dst, row, sizeof row);
    }
    size_t size = dv_encode(c->packet, c->sequence, c->pixels, c->first ? NULL : dirty);
    if (size) ++c->sequence;
    c->first = 0;
    return size;
}

/* AV1 keeps the DVF1 delta intact, followed by zero or more stereo frames.
 * Read after scanout, including when the screen hasn't changed. */
static inline size_t dv_capture_pull(struct dv_capture *c, int audio, uint8_t **data)
{
    if (audio && c->playback==-1) {
        c->playback=open("/dev/diamond-playback",O_RDONLY|O_NONBLOCK|O_CLOEXEC|O_NOFOLLOW);
        if (c->playback<0) c->playback=-2;
    } else if (!audio && c->playback!=-1) {
        if (c->playback>=0) close(c->playback);
        c->playback=-1;
    }
    size_t video=dv_capture_next(c);
    *data=c->packet;
    if (!audio) return video;
    *data-=DV_AV_HEADER;
    dv_put32(*data,video);
    dv_put32(*data+4,0);
    size_t size=DV_AV_HEADER+video;
    if (c->playback>=0) {
        uint8_t *pcm=c->packet+video;
        ssize_t bytes=read(c->playback,pcm,4+DV_PCM_BYTES);
        if (bytes>=8 && !(bytes%4) && dv_get32(pcm)>=8000 && dv_get32(pcm)<=48000) {
            dv_put32(*data+4,dv_get32(pcm));
            memmove(pcm,pcm+4,bytes-4);
            size+=bytes-4;
        }
    }
    return size;
}
#endif
