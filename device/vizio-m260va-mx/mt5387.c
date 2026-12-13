/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
/* MT5387 VA, physical addresses from the V2.19 firmware. */
#include "mt5387.h"
#include "mt5387_usb.h"

enum {
    BIM = 0x20008000, IRRX = 0x20028200,
    TIMER2_LIMIT = 0x70/4, TIMER2_VALUE = 0x74/4, TIMER_CTRL = 0x78/4,
    TIMER2_ENABLE_RELOAD = 3u << 16,
    IR_COUNT = 0, IR_MID = 1, IR_CLEAR_BUSY = 0x18/4,
    OSD_RGB565 = 11, OSD_ARGB8888 = 14
};

static void *map_osd(const struct tv_osd *arena, uint32_t address, size_t length) {
    if (address < arena->physical || length > arena->bytes ||
        address - arena->physical > arena->bytes - length) return NULL;
    return (uint8_t *)arena->cpu + (address - arena->physical);
}

/* Only accept a single uncompressed direct-color region. Leave the
 * vendor's panel, gamma, scaler, clock and backlight settings intact. */
int mt5387_display(struct tv_screen *out, const volatile uint32_t *plane, const struct tv_osd *arena) {
    if (!out || !plane || !arena || !arena->cpu || !arena->bytes ||
        ((uintptr_t)arena->cpu | arena->physical) % 16 ||
        arena->bytes > UINT32_MAX - arena->physical || (plane[0] & 5) != 1) return -1;
    uint32_t pointer = plane[1];
    if (pointer > UINT32_MAX >> 4) return -1;
    uint32_t header = pointer << 4;
    const volatile uint32_t *desc = map_osd(arena, header, 32);
    if (!desc || (desc[0] & (1u << 27)) || (desc[6] & (1u << 11))) return -1;
    unsigned mode = desc[0] >> 28;
    if (mode != OSD_ARGB8888 && mode != OSD_RGB565) return -1;
    uint32_t bpp = mode == OSD_RGB565 ? 2 : 4;
    uint32_t packed = desc[4];
    uint32_t width = packed & 4095, height = (packed >> 12) & 2047;
    uint32_t pitch = (packed >> 23) * 16;
    if (!width || !height || width > 1920 || height > 1080 || width*bpp > pitch ||
        (desc[2] & 0x00ffffffu) || (desc[3] & 0xc0000000u)) return -1;
    uint32_t start = (desc[1] & 0xffffffu) << 4;
    uint32_t bytes = height*pitch;
    void *pixels = map_osd(arena, start, bytes);
    if (!pixels || (header < start + bytes && start < header + 32)) return -1;
    *out = (struct tv_screen){pixels, width, height, pitch, bpp};
    return 0;
}

/* Preserve an already driven VA panel. Do not turn on clocks or LVDS
 * using a compiled default for a different panel size. */
int mt5387_boot_display(struct mt5387 *tv, const volatile uint32_t *ckgen) {
    struct tv_av_status av = tv_av_read(ckgen, NULL);
    if (!tv || av.lvds_power != TV_PRESENT || av.backlight != TV_PRESENT ||
        tv->osd.physical != TV_OSD_BASE || tv->osd.bytes != TV_OSD_BYTES ||
        !tv->plane) return -1;
    uint32_t pointer = tv->plane[1];
    struct tv_screen screen;
    if (mt5387_display(&screen, tv->plane, &tv->osd) ||
        screen.width != 1366 || screen.height != 768 ||
        tv->plane[1] != pointer || (tv->plane[0] & 5) != 1) return -1;
    tv->screen = screen;
    return 0;
}

void mt5387_present(const struct tv_screen *out, const uint32_t *source) {
    /* Use integer stepping. Pixel centers are sampled with no divisions in
     * the inner loop, even on the 1366 x 768 panel. */
    for (unsigned y = 0; y < out->height; ++y) {
        uint8_t *row = (uint8_t *)out->pixels + y*out->pitch;
        unsigned sy = ((2*y + 1)*HEIGHT) / (2*out->height);
        const uint32_t *src = source + sy*WIDTH;
        unsigned sx = 0, step = WIDTH/2;
        for (unsigned x = 0; x < out->width; ++x) {
            while (step >= out->width) {
                step -= out->width;
                ++sx;
            }
            uint32_t rgb = src[sx];
            if (out->pixel_bytes == 4) {
                ((volatile uint32_t *)row)[x] = rgb | 0xff000000u;
            } else {
                ((volatile uint16_t *)row)[x] =
                    ((rgb >> 8) & 0xf800) | ((rgb >> 5) & 0x07e0) | ((rgb >> 3) & 31);
            }
            step += WIDTH;
        }
    }
}

int mt5387_attach(struct mt5387 *tv, const struct tv_osd *arena, uint32_t timer_hz) {
    if (!tv || !tv->bim || !tv->ir || (timer_hz != 27000000 && timer_hz != 54000000) ||
        (tv->bim[TIMER_CTRL] & TIMER2_ENABLE_RELOAD) != TIMER2_ENABLE_RELOAD ||
        tv->bim[TIMER2_LIMIT] != UINT32_MAX ||
        mt5387_display(&tv->screen, tv->plane, arena) != 0) return -1;
    tv->timer = (struct tv_timer){.previous = tv->bim[TIMER2_VALUE], .hz = timer_hz};
    tv->osd = *arena;
    tv->last_key = NONE;
    return 0;
}

void mt5387_poll_timer(struct mt5387 *tv) {
    struct tv_timer *t = &tv->timer;
    uint32_t now = tv->bim[TIMER2_VALUE];
    uint32_t delta = t->previous - now;  /* 32-bit downcounter with auto-reload */
    t->previous = now;
    uint32_t rate = t->hz / 1000000;
    uint32_t whole = delta / rate;
    t->remainder += delta % rate;
    if (t->remainder >= rate) {
        ++whole;
        t->remainder -= rate;
    }
    t->micros += whole;
    t->fraction += whole;
    t->seconds += t->fraction / 1000000;
    t->fraction %= 1000000;
}

enum key mt5387_read_key(struct mt5387 *tv) {
    uint32_t count = tv->ir[IR_COUNT] & 63;
    if (!count) return NONE;
    uint32_t code = tv->ir[IR_MID];
    tv->ir[IR_CLEAR_BUSY] = 1;
    if ((count != 32 && count != 33) || (code & 0xffff) != 0xfb04 ||
        (((code >> 16) ^ (code >> 24)) & 255) != 255) return NONE;
    enum key key;
    switch ((code >> 16) & 255) {
    case 0x00: case 0x03: case 0x45: case 0x47: key = LEFT; break;
    case 0x01: case 0x02: case 0x46: case 0x48: key = RIGHT; break;
    case 0x08: key = POWER_KEY; break;
    case 0x2f: key = INPUT_KEY; break;
    case 0x43: case 0x44: key = SELECT; break; /* Menu or OK */
    case 0x49: case 0x4a: key = BACK; break;   /* Exit or Back */
    default: return NONE;
    }
    int repeat = key == tv->last_key && tv->timer.micros - tv->last_press < 250000;
    tv->last_key = key;
    tv->last_press = tv->timer.micros;
    return repeat ? NONE : key;
}

#ifndef TV_TEST
static struct mt5387 tv = {
    .bim = (volatile uint32_t *)BIM,
    .ir = (volatile uint32_t *)IRRX,
    .plane = (volatile uint32_t *)TV_OSD1,
};

static struct tv_buttons keys;
static const struct tv_services *services;
static const volatile uint32_t *const pdwnc = (const volatile uint32_t *)TV_PDWNC;

int mt5387_start(const struct tv_osd *arena, uint32_t timer_hz, const struct tv_services *io) {
    if (mt5387_attach(&tv, arena, timer_hz)) return -1;
    unsigned attempts = 10000;
    while (tv.bim[TIMER2_VALUE] == tv.timer.previous) {
        if (!--attempts) return -1;
    }
    services = io;
    dashboard();
    return 0;
}

enum key board_key(void) {
    enum tv_button button = services && services->exclusive_key_adc ?
                            tv_buttons_refresh(&keys, services->exclusive_key_adc, tv.timer.micros) :
                            tv_buttons_poll(&keys, pdwnc, tv.timer.micros);
    enum key remote = mt5387_read_key(&tv);
    enum key local = tv_button_key(button);
    return local != NONE ? local : remote;
}

void board_inputs(struct tv_inputs *out) {
    const struct tv_tuner *tuner = services ? services->tuner : NULL;
    const volatile uint32_t *ckgen = (const volatile uint32_t *)TV_CKGEN;
    const volatile uint32_t *rx = services && services->enabled_receiver ?
                                  services->enabled_receiver(services->context) : NULL;
    *out = (struct tv_inputs){
        .active = services && services->active_source ?
                  services->active_source(services->context) : TV_SOURCE_UNKNOWN,
        .hdmi_mux = tv_hdmi_selected(ckgen),
        .av = tv_av_read(ckgen, pdwnc), .rx = tv_hdmi_read(rx),
        .hdmi1 = tv_hdmi_power(pdwnc, TV_HDMI1),
        .hdmi2 = tv_hdmi_power(pdwnc, TV_HDMI2),
        .tuner_lock = tv_tuner_pll_lock(tuner),
        .tuner = tuner ? tuner->model : TV_TUNER_UNKNOWN
    };
}

int board_select(enum tv_source source) {
    if (!services || !services->select_source || source < TV_RF || source > TV_PHOTO) return -1;
    return services->select_source(services->context, source);
}

int board_standby(void) {
    return services && services->standby ? services->standby(services->context) : -1;
}

static void run_linux(void *context, const struct tv_linux *image) {
    (void)context;
    void *kernel = (void *)(uintptr_t)services->linux_base;
    uint32_t fdt;
    if (mt5387_prepare_linux(&tv, image, kernel, services->linux_base,
                              services->linux_bytes, &fdt)) return;
    if (services->quiesce(services->context)) return;
    tv_linux_jump(kernel, (void *)(uintptr_t)fdt);
}

enum update_result board_update(struct tv_pending *pending) {
    const struct tv_upgrade *io = services ? services->upgrade : NULL;
    if (!io || !pending) return USB_UNAVAILABLE;
    struct tv_upgrade mounted = *io;
    if (!mounted.run_linux && services->quiesce && services->linux_base && services->linux_bytes)
        mounted.run_linux = run_linux;
    if (!services->exclusive_usb) return tv_usb_update(&mounted, pending);
    static struct tv_msc disk;
    struct mt5387_usb controller = {.base = services->exclusive_usb, .micros = board_ticks};
    struct tv_usb_host host;
    if (mt5387_usb_host(&controller, &host) || tv_msc_open(&disk, &host)) {
        pending->version = 0;
        return USB_UNAVAILABLE;
    }
    mounted.media = &disk;
    mounted.sector = tv_msc_sector;
    mounted.sectors = disk.sectors;
    return tv_usb_update(&mounted, pending);
}
uint32_t board_seconds(void) { mt5387_poll_timer(&tv); return tv.timer.seconds; }
uint32_t board_ticks(void) { mt5387_poll_timer(&tv); return tv.timer.micros; }
void board_display(const uint32_t *pixels) { mt5387_present(&tv.screen, pixels); }
void board_log(const char *message) { (void)message; }
void board_wait(void) {
    uint32_t start = board_ticks();
    for (uint32_t i = 0; i < 1000000; ++i) {
        if (board_ticks() - start >= 10000 || (tv.ir[IR_COUNT] & 63)) break;
    }
}
#endif
