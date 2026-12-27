/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
/* Simulate a Linux udl connector and two mmap-backed buffers. */
#define _FILE_OFFSET_BITS 64
#include <assert.h>
#include <stdarg.h>
#include <sys/ioctl.h>
#include <time.h>
static int display_ioctl(int fd, unsigned long request, ...);
static int display_wait(const struct timespec *ts, struct timespec *remaining);
#define ioctl display_ioctl
#define nanosleep display_wait
#define MIRROR_DIR "."
#define main mirror_main
#include "../tools/diamond-mirror.c"
#undef main
#undef nanosleep
#undef ioctl

enum { W = 640, H = 480, STRIDE = W * 4 + 32, PITCH = W * 2 + 16 };
static int panel, connected, modesets, updates, waits;
static uint16_t pixel(int fd, int x, int y)
{
    uint16_t p;
    assert(pread(fd, &p, 2, PITCH * y + 2 * x) == 2);
    return p;
}

static int display_ioctl(int fd, unsigned long request, ...)
{
    va_list args;
    va_start(args, request);
    void *arg = va_arg(args, void *);
    va_end(args);
    switch (request) {
    case FBIOGET_VSCREENINFO: {
        struct fb_var_screeninfo *v = arg;
        v->xres = W;
        v->yres = H;
        v->bits_per_pixel = 32;
        v->red = (struct fb_bitfield){16, 8, 0};
        v->green = (struct fb_bitfield){8, 8, 0};
        v->blue = (struct fb_bitfield){0, 8, 0};
        break;
    }
    case FBIOGET_FSCREENINFO: {
        struct fb_fix_screeninfo *f = arg;
        f->line_length = STRIDE;
        f->smem_len = STRIDE * H;
        break;
    }
    case DRM_IOCTL_MODE_GETRESOURCES: {
        struct drm_mode_card_res *r = arg;
        if (r->connector_id_ptr) {
            *(uint32_t *)(uintptr_t)r->connector_id_ptr = 12;
            *(uint32_t *)(uintptr_t)r->crtc_id_ptr = 19;
        }
        r->count_connectors = r->count_crtcs = 1;
        break;
    }
    case DRM_IOCTL_MODE_GETCONNECTOR: {
        struct drm_mode_get_connector *c = arg;
        assert(c->connector_id == 12);
        c->connection = connected ? DRM_MODE_CONNECTED : 2;
        const struct drm_mode_modeinfo modes[] = {
            {.hdisplay=1920, .vdisplay=1080, .vrefresh=60},
            {.hdisplay=W, .vdisplay=H, .vrefresh=60},
        };
        if (c->count_modes == 2)
            memcpy((void *)(uintptr_t)c->modes_ptr, modes, sizeof(modes));
        c->count_modes = 2;
        break;
    }
    case DRM_IOCTL_MODE_CREATE_DUMB: {
        struct drm_mode_create_dumb *d = arg;
        assert(d->width == W && d->height == H && d->bpp == 16);
        d->pitch = PITCH;
        d->size = PITCH * H;
        d->handle = 11;
        assert(ftruncate(fd, d->size) == 0);
        break;
    }
    case DRM_IOCTL_MODE_ADDFB2: {
        struct drm_mode_fb_cmd2 *f = arg;
        assert(f->handles[0] == 11 && f->pitches[0] == PITCH && f->pixel_format == DRM_FORMAT_RGB565);
        f->fb_id = 17;
        break;
    }
    case DRM_IOCTL_MODE_SETCRTC: {
        struct drm_mode_crtc *c = arg;
        assert(c->fb_id == 17 && c->crtc_id == 19 && c->mode_valid);
        assert(pixel(fd, 0, 0) == 0xf800 && pixel(fd, W-1, H-1) == 0x001f);
        modesets++;
        break;
    }
    case DRM_IOCTL_MODE_DIRTYFB: {
        struct drm_mode_fb_dirty_cmd *d = arg;
        struct drm_clip_rect *r = (void *)(uintptr_t)d->clips_ptr;
        assert(d->fb_id == 17 && d->num_clips == 1);
        assert(r->x1 == 32 && r->x2 == 64 && r->y1 == 16 && r->y2 == 32);
        assert(pixel(fd, 33, 17) == 0x07e0);
        updates++;
        errno = ENODEV; /* adapter detached during submission */
        return -1;
    }
    case DRM_IOCTL_SET_MASTER:
    case DRM_IOCTL_MODE_MAP_DUMB:
    case DRM_IOCTL_MODE_RMFB:
    case DRM_IOCTL_MODE_DESTROY_DUMB:
        break;
    default: assert(0);
    }
    return 0;
}

static int display_wait(const struct timespec *ts, struct timespec *remaining)
{
    (void)ts;
    (void)remaining;
    assert(!waits++); /* Static frames must not trigger DIRTYFB. */
    uint32_t green = 0xff00;
    assert(pwrite(panel, &green, 4, STRIDE * 17 + 33 * 4) == 4);
    return 0;
}

static void test_session(void)
{
    char path[] = "panel-XXXXXX";
    panel = mkstemp(path);
    assert(panel >= 0 && !ftruncate(panel, STRIDE * H));
    uint32_t red = 0xff0000, blue = 0xff;
    assert(pwrite(panel, &red, 4, 0) == 4);
    assert(pwrite(panel, &blue, 4, STRIDE * (H - 1) + 4 * (W - 1)) == 4);
    FILE *file = tmpfile();
    assert(file);
    int fd = fileno(file);
    publishing = 0;
    assert(mirror_session(fd, "udl", path, 1, 0) < 0);
    assert(!modesets && stage_now == STAGE_NO_OUTPUT);
    connected = 1;
    assert(!mirror_session(fd, "udl", path, 1, 0));
    assert(modesets == 1 && updates == 1 && stage_now == STAGE_NO_UDL);
    assert(!mirror_session(fd, "udl", path, 1, 1));
    assert(modesets == 2 && pixel(fd, 33, 17) == 0x07e0);
    fclose(file);
    close(panel);
    unlink(path);
}

static void test_damage(void)
{
    const unsigned w = 637, h = 471;
    uint32_t *src = calloc(w * h, 4);
    uint16_t *dst = calloc(W * H, 2);
    uint8_t *row = malloc(W * 2);
    struct source s = {.pix=(uint8_t *)src, .w=w, .h=h, .stride=w*4, .bytespp=4};
    struct sink k = {.pix=(uint8_t *)dst, .w=W, .h=H, .pitch=W*2, .bytespp=2};
    struct drm_clip_rect clips[MAX_CLIPS];
    struct layout l;
    layout_compute(&l, &s, &k, 1);
    assert(l.off_x == 1 && l.off_y == 4);
    memset(src, 0xa5, w*h*4); /* Matches the previous shadow's fill pattern. */
    assert(copy_frame(&s, &k, &l, row, clips) == 1);
    assert(clips[0].x1 == 1 && clips[0].x2 == w+1 && clips[0].y1 == 4 && clips[0].y2 == h+4);
    assert(dst[4 * W] == 0 && dst[4 * W + 1] == 0xa534 && dst[(h+3) * W + w] == 0xa534);
    src[0] ^= 0xff070307; /* X and low RGB bits do not affect the output. */
    assert(!copy_frame(&s, &k, &l, row, clips));
    for (unsigned y = 0; y < h; y += TILE_HEIGHT) {
        for (unsigned x = (y/TILE_HEIGHT & 1) * TILE_WIDTH; x < w; x += TILE_WIDTH*2)
            src[y*w+x] = 0xffffff;
    }
    src[w*h-1] = 0xffffff;
    assert(copy_frame(&s, &k, &l, row, clips) == 1); /* overflow, full frame */
    assert(clips[0].x1 == 1 && clips[0].x2 == w+1 && clips[0].y2 == h+4);
    assert(dst[(h+3)*W+w] == 0xffff);
    assert(!copy_frame(&s, &k, &l, row, clips));
    free(row);
    free(dst);
    free(src);
}

static void test_pacing(void)
{
    struct pacing p = {.fps = 30};
    assert(frame_delay(&p, 0, 10000, 1) == 23333);
    for (int i = 0; i < 4; i++) frame_delay(&p, 0, 35000, 1);
    assert(p.fps == 24 && frame_delay(&p, 0, 35000, 1) == 6666);
    assert(!frame_delay(&p, 0, 50000, 1));
    for (int i = 0; i < 48; i++) frame_delay(&p, 0, 20000, 1);
    assert(p.fps == 30);
    assert(frame_delay(&p, 340000, 341000, 0) == 79000);
}

static void test_last_sample(void)
{
    struct sink k = {.w=W, .h=H, .bytespp=2};
    publishing = 1;
    display_sample(&k, "480", 30, 150, 149, 5000000);
    display_sample(&k, "480", 30, 62, 0, 5000000);
    publish(STAGE_STOPPED, "disconnected");
    char line[192];
    assert(!read_line_file(LAST_PATH, line, sizeof(line)));
    assert(strstr(line, "640x480 16 bpp, USB 480 Mb/s, target 30 fps, 29.8 updates/s"));
    assert(!unlink(LAST_PATH) && !unlink(STATUS_PATH));
}

int main(void)
{
    char work[] = "udl-test-XXXXXX";
    assert(mkdtemp(work) && !chdir(work));
    struct drm_mode_modeinfo modes[] = {
        {.hdisplay=320, .vdisplay=240}, {.hdisplay=640, .vdisplay=480, .flags=DRM_MODE_FLAG_INTERLACE},
        {.hdisplay=1920, .vdisplay=1080}, {.hdisplay=800, .vdisplay=600},
        {.hdisplay=640, .vdisplay=480, .vrefresh=75}, {.hdisplay=640, .vdisplay=480, .vrefresh=60}
    };
    assert(select_mode(modes, 2, W, H, 1) == -1);
    assert(select_mode(modes, 4, W, H, 1) == 3);
    assert(select_mode(modes, 6, W, H, 1) == 5);
    assert(select_mode(modes, 6, W, H, 0) == 2);
    test_session();
    test_damage();
    test_pacing();
    test_last_sample();
    assert(!chdir("..") && !rmdir(work));
    puts("DisplayLink mirror tests passed");
    return 0;
}
