/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
/* Exercise the real mirror entry point with a stride-padded framebuffer. */
#define _FILE_OFFSET_BITS 64
#include <assert.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/ioctl.h>
#include <time.h>
#include "../j36-ultra/tools/stream-pad.h"
/* Test the negotiated reports without ever opening a real controller. */
static int fixture_pad(struct stream_pad *pad, const uint8_t *state)
{
    (void)pad;
    if (!stream_pad_valid(state)) return -1;
    if (getenv("DIAMOND_STREAM_TEST_DIR")) {
        FILE *trace = fopen("pad.bin", "ab");
        assert(trace && fwrite(state,1,8,trace)==8 && !fclose(trace));
    }
    return 0;
}
#define stream_pad_apply fixture_pad
static int fb_ioctl(int fd, unsigned long request, ...);
static int advance(const struct timespec *delay, struct timespec *left);
static int pull_frame(void);
#define main mirror_main
#define ioctl fb_ioctl
#define nanosleep advance
#define getchar pull_frame
#include "../j36-ultra/tools/diamond-mirror.c"
#undef nanosleep
#undef getchar
#undef ioctl
#undef main
#undef stream_pad_apply

enum { STRIDE = DV_WIDTH * 4 + 64 };
static int panel, ticks;

static int fb_ioctl(int fd, unsigned long request, ...)
{
    (void)fd;
    va_list args;
    va_start(args, request);
    void *arg = va_arg(args, void *);
    va_end(args);
    if (request == FBIOGET_VSCREENINFO) {
        struct fb_var_screeninfo *v = arg;
        v->xres = DV_WIDTH;
        v->yres = DV_HEIGHT;
        v->bits_per_pixel = 32;
        v->red = (struct fb_bitfield){16, 8, 0};
        v->green = (struct fb_bitfield){8, 8, 0};
        v->blue = (struct fb_bitfield){0, 8, 0};
    } else {
        assert(request == FBIOGET_FSCREENINFO);
        struct fb_fix_screeninfo *f = arg;
        f->line_length = STRIDE;
        f->smem_len = STRIDE * DV_HEIGHT;
    }
    return 0;
}

static int advance(const struct timespec *delay, struct timespec *left)
{
    (void)delay;
    (void)left;
    switch (++ticks) {
    case 1: break; /* no change */
    case 2: {
        uint32_t cyan = 0x00ffff, white = 0xffffff;
        assert(pwrite(panel, &cyan, 4, 17 * STRIDE + 33 * 4) == 4);
        assert(pwrite(panel, &white, 4, 479 * STRIDE + 639 * 4) == 4);
        break;
    }
    default: stop_requested = 1; break;
    }
    return 0;
}

static int pull_frame(void)
{
    static int first = 1;
    int c = getchar();
    if (c == 'F' || c=='P' || c=='A' || c=='B' || c=='V') {
        if (!first) advance(NULL, NULL);
        first = 0;
    }
    return c;
}

static void mirror_fixture(int pull)
{
    char path[] = "panel-XXXXXX";
    panel = mkstemp(path);
    assert(panel >= 0);
    const uint32_t bars[] = {0xff0000, 0xff00, 0xff, 0xffffff, 0};
    uint32_t row[STRIDE / 4] = {0};
    for (unsigned x = 0; x < DV_WIDTH; ++x) row[x] = bars[x / 128];
    for (unsigned i = 0; i < DV_HEIGHT; ++i)
        assert(write(panel, row, sizeof row) == sizeof row);
    /* Exercise the actual capture envelope with signed stereo samples,
     * including the audio-only case after a static video frame. */
    struct dv_capture *av=dv_capture_open(path);
    assert(av);
    int pcm[2];
    assert(pipe(pcm)==0);
    av->playback=pcm[0];
    uint8_t sample[]={0x80,0xbb,0,0,0,0x80,0xff,0x7f}, *data=NULL;
    for (int i=0;i<2;++i) {
        assert(write(pcm[1],sample,sizeof sample)==sizeof sample);
        size_t n=dv_capture_pull(av,1,&data);
        assert((i ? n==12 : n>12) && n==12+dv_get32(data));
        assert(dv_get32(data+4)==48000 && !memcmp(data+n-4,sample+4,4));
    }
    close(pcm[1]);
    assert(dv_capture_pull(av,1,&data)==8 && !dv_get32(data+4));
    dv_capture_close(av);
    char *args[] = {"mirror", pull ? "-p" : "-w", "-v", "-f", path, NULL};
    assert(!mirror_main(5, args));
    if (!pull) assert(ticks == 3);
    close(panel);
    assert(!unlink(path));
}

struct fragment { const uint8_t *p; size_t left, chunk; };
static int fragment_read(void *ctx, uint8_t *out, size_t n)
{
    struct fragment *f = ctx;
    if (n > f->left) n = f->left;
    if (n > f->chunk) n = f->chunk;
    memcpy(out, f->p, n);
    f->p += n;
    f->left -= n;
    return (int)n;
}

static struct dv_receiver rx;
static uint8_t packet[DV_MAX_PACKET];
static uint16_t pixels[DV_PIXELS];
static int decode(size_t n, size_t chunk)
{
    struct fragment input = { packet, n, chunk };
    int rc = dv_receive(&rx, fragment_read, &input);
    if (rc == DV_FRAME) {
        assert(rx.valid && !input.left);
        assert(!memcmp(rx.pixels, pixels, sizeof pixels));
    } else assert(!rx.valid);
    return rc;
}

static void roundtrip(void)
{
    uint8_t dirty[DV_TILES] = {0};
    for (size_t i = 0; i < DV_PIXELS; ++i) pixels[i] = (uint16_t)(i * 293u);
    size_t n = dv_encode(packet, 65535, pixels, NULL);
    assert(n == DV_MAX_PACKET);
    assert(decode(n, 1) == DV_FRAME);
    assert(!dv_encode(packet, 0, pixels, dirty));
    pixels[DV_PIXELS - 1] = 1234;
    dirty[DV_TILES - 1] = 1;
    n = dv_encode(packet, 0, pixels, dirty);
    assert(n == DV_HEADER + 4 + DV_TILE_BYTES && decode(n, 511) == DV_FRAME);
    n = dv_encode(packet, 2, pixels, dirty);
    assert(decode(n, 64) == DV_INVALID); /* missing sequence 1 */
    assert(decode(n, 16) == DV_INVALID); /* no base */
    memset(pixels, 0, sizeof pixels);
    n = dv_encode(packet, 42, pixels, NULL);
    assert(n == DV_HEADER + 8 * DV_TILES && decode(n, 512) == DV_FRAME);
    assert(decode(n - 1, 7) == DV_INVALID);
    assert(decode(9, 3) == DV_INVALID);
    packet[n - 1] ^= 1;
    assert(decode(n, 64) == DV_INVALID);
    for (unsigned i = 0; i < 7; ++i) {
        n = dv_encode(packet, 77, pixels, NULL);
        switch (i) {
        case 0: dv_put16(packet + DV_HEADER, DV_TILES); break;
        case 1: dv_put16(packet + DV_HEADER + 2, DV_TILE_BYTES / 4); break;
        case 2: dv_put16(packet + DV_HEADER + 4, 0); break;
        case 3: dv_put16(packet + DV_HEADER + 4, DV_TILE_PIXELS + 1); break;
        case 4: dv_put16(packet + DV_HEADER + 4, DV_TILE_PIXELS - 1); break;
        case 5: dv_put16(packet + DV_HEADER + 8, 0); break;
        case 6: dv_put32(packet + 8, UINT32_MAX); break;
        }
        dv_put32(packet + 12, dv_adler(dv_adler(1, packet, 12), packet + DV_HEADER, n - DV_HEADER));
        assert(decode(n, 512) == DV_INVALID);
    }
    /* Exercise mixed raw and RLE records across tile and row boundaries. */
    for (unsigned i = 0; i < DV_PIXELS; ++i)
        pixels[i] = (uint16_t)((i % DV_WIDTH < 320) ? i : i / 111);
    n = dv_encode(packet, 5, pixels, NULL);
    assert(n < DV_MAX_PACKET && decode(n, 47) == DV_FRAME);

    /* Parallel encoding must match the ordered stream byte for byte,
     * including uneven splits, empty bands and overlapping compaction. */
    static uint8_t split[DV_MAX_PACKET];
    for (unsigned count = 1; count <= DV_HELPERS + 1; ++count) {
        for (unsigned mode = 0; mode < 4; ++mode) {
            struct dv_band bands[DV_HELPERS + 1];
            for (unsigned i = 0; i < DV_TILES; ++i)
                dirty[i] = mode == 0 || (mode == 1 && i >= DV_TILES/2) ||
                           (mode == 2 && i % 113 == 0);
            n = dv_encode(packet, 65535, pixels, dirty);
            memset(split, 0xa5, sizeof split);
            for (unsigned i = count; i-- > 0;) {
                unsigned rows = DV_HEIGHT / DV_TH;
                bands[i] = dv_encode_band(split, pixels, dirty,
                    (i * rows / count) * DV_COLS, ((i+1) * rows / count) * DV_COLS);
            }
            assert(dv_finish_frame(split, 65535, bands, count) == n);
            assert(!memcmp(packet, split, n));
            if (n) assert(dv_get32(split+12) ==
                dv_adler(dv_adler(1, split, 12), split + DV_HEADER, n - DV_HEADER));
        }
    }
}

int main(int argc, char **argv)
{
    roundtrip();
    mirror_fixture(argc == 2 && !strcmp(argv[1], "--pull"));
    return 0;
}
