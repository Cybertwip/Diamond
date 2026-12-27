/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
/* Read-only fbdev mapping shared by the udl mirror and paired video sender.
 * The Linux UAPI layouts are also used by the standalone host tests. */
#ifndef DIAMOND_PANEL_CAPTURE_H
#define DIAMOND_PANEL_CAPTURE_H
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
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
        /* Issue contiguous loads from the write-combined framebuffer.
         * The upper bits of each narrowed lane hold R, G and B in turn. */
        uint32x4_t lo=vld1q_u32(in), hi=vld1q_u32(in+4);
        uint16x8_t rg=vcombine_u16(vshrn_n_u32(lo,8),vshrn_n_u32(hi,8));
        uint16x8_t gb=vcombine_u16(vmovn_u32(lo),vmovn_u32(hi));
        vst1q_u16(out,vsriq_n_u16(vsriq_n_u16(rg,gb,5),vshlq_n_u16(gb,8),11));
    }
#endif
    for (uint32_t i = 0; i < count; ++i) {
        uint32_t p = in[i];
        out[i] = ((p >> 8) & 0xf800) | ((p >> 5) & 0x7e0) | ((p >> 3) & 0x1f);
    }
}

/* A connection owns its own previous image. Only an explicit request opens
 * the panel. The sender neither polls in the background nor queues frames. */
enum { DV_PCM_BYTES=32768, DV_PREFIX=64, DV_AV_HEADER=8, DV_HELPERS=3 };
struct dv_worker {
    struct dv_capture *capture;
    pthread_t thread;
    unsigned index;
};
struct dv_capture {
    struct source panel;
    uint16_t pixels[DV_PIXELS];
    uint8_t wire[DV_PREFIX + DV_AV_HEADER + DV_MAX_PACKET + 4 + DV_PCM_BYTES];
    uint8_t *packet;
    int playback;
    uint16_t sequence;
    int first;
    uint8_t dirty[DV_TILES];
    struct dv_band bands[DV_HELPERS + 1];
    struct dv_worker workers[DV_HELPERS];
    unsigned helpers, generation, pending;
    int closing;
    pthread_mutex_t lock;
    pthread_cond_t start, done;
};

/* Split on tile-row boundaries. The same worker packs, compares and
 * encodes its own rows while they're still in the local cache. */
static void dv_scan_band(struct dv_capture *c, unsigned index)
{
    const unsigned bands=c->helpers+1, rows=DV_HEIGHT/DV_TH;
    const unsigned first=(rows*index/bands)*DV_TH, end=(rows*(index+1)/bands)*DV_TH;
    const struct source *s=&c->panel;
    uint16_t row[DV_WIDTH];
    for (unsigned y=first; y<end; ++y) {
        const uint8_t *src=s->pix+(size_t)y*s->stride;
        uint16_t *dst=c->pixels+y*DV_WIDTH;
        if (s->rgb565) memcpy(row,src,sizeof row);
        else pack565(row,(const uint32_t *)src,DV_WIDTH);
        if (!c->first) {
            if (!memcmp(row,dst,sizeof row)) continue;
            uint8_t *tiles=c->dirty+(y/DV_TH)*DV_COLS;
            for (unsigned t=0; t<DV_COLS; ++t) {
                unsigned off=t*DV_TW;
                if (!tiles[t] && memcmp(row+off,dst+off,DV_TW*sizeof *row))
                    tiles[t]=1;
            }
        }
        memcpy(dst,row,sizeof row);
    }
    c->bands[index]=dv_encode_band(c->packet,c->pixels,c->first ? NULL : c->dirty,
                                    first/DV_TH*DV_COLS,end/DV_TH*DV_COLS);
}

static void *dv_worker_loop(void *opaque)
{
    struct dv_worker *worker=opaque;
    struct dv_capture *c=worker->capture;
    unsigned seen=0;
    pthread_mutex_lock(&c->lock);
    for (;;) {
        while (seen==c->generation && !c->closing)
            pthread_cond_wait(&c->start,&c->lock);
        if (c->closing) break;
        seen=c->generation;
        pthread_mutex_unlock(&c->lock);
        dv_scan_band(c,worker->index);
        pthread_mutex_lock(&c->lock);
        if (!--c->pending) pthread_cond_signal(&c->done);
    }
    pthread_mutex_unlock(&c->lock);
    return NULL;
}

static void dv_start_workers(struct dv_capture *c)
{
    long cpus=sysconf(_SC_NPROCESSORS_ONLN);
    if (cpus<2 || pthread_mutex_init(&c->lock,NULL)) return;
    if (pthread_cond_init(&c->start,NULL)) goto destroy_lock;
    if (pthread_cond_init(&c->done,NULL)) goto destroy_start;
    pthread_attr_t attr;
    if (!pthread_attr_init(&attr)) {
        pthread_attr_setstacksize(&attr,128*1024);
        while (c->helpers<DV_HELPERS && c->helpers+1<(unsigned)cpus) {
            struct dv_worker *w=&c->workers[c->helpers];
            w->capture=c;
            w->index=c->helpers+1;
            if (pthread_create(&w->thread,&attr,dv_worker_loop,w)) break;
            ++c->helpers;
        }
        pthread_attr_destroy(&attr);
    }
    if (c->helpers) return;
    pthread_cond_destroy(&c->done);
destroy_start:
    pthread_cond_destroy(&c->start);
destroy_lock:
    pthread_mutex_destroy(&c->lock);
}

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
    dv_start_workers(c);
    return c;
}

static void dv_capture_close(struct dv_capture *c)
{
    if (!c) return;
    if (c->helpers) {
        pthread_mutex_lock(&c->lock);
        c->closing=1;
        pthread_cond_broadcast(&c->start);
        pthread_mutex_unlock(&c->lock);
        for (unsigned i=0;i<c->helpers;++i) pthread_join(c->workers[i].thread,NULL);
        pthread_cond_destroy(&c->done);
        pthread_cond_destroy(&c->start);
        pthread_mutex_destroy(&c->lock);
    }
    if (c->playback>=0) close(c->playback);
    source_close(&c->panel);
    free(c);
}

static size_t dv_capture_next(struct dv_capture *c)
{
    memset(c->dirty,0,sizeof c->dirty);
    if (c->helpers) {
        pthread_mutex_lock(&c->lock);
        c->pending=c->helpers;
        ++c->generation;
        pthread_cond_broadcast(&c->start);
        pthread_mutex_unlock(&c->lock);
    }
    dv_scan_band(c,0);
    if (c->helpers) {
        pthread_mutex_lock(&c->lock);
        while (c->pending) pthread_cond_wait(&c->done,&c->lock);
        pthread_mutex_unlock(&c->lock);
    }
    size_t size = dv_finish_frame(c->packet, c->sequence, c->bands, c->helpers+1);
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
