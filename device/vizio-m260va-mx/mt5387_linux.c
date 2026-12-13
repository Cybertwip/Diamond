/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
/* Linux handoff for the 64 MiB Vizio VA profile. Never obtain load addresses from USB. */
#include "mt5387.h"
#include <string.h>

enum { RAM_SIZE = 64 << 20, ZIMAGE_MIN = 32 << 20, LOW_RESERVED = 16 << 20 };

static uint32_t get32(const uint8_t *p) {
    return (uint32_t)p[0] << 24 | (uint32_t)p[1] << 16 | (uint32_t)p[2] << 8 | p[3];
}

static void put32(uint8_t *p, uint32_t value) {
    p[0] = value >> 24;
    p[1] = value >> 16;
    p[2] = value >> 8;
    p[3] = value;
}

enum node { OTHER, ROOT, CHOSEN, FB, RESERVED, OSD, MEMORY, SOC, TIMER };

static enum node child(enum node parent, const char *name) {
    if (parent == ROOT) {
        if (!strcmp(name, "chosen")) return CHOSEN;
        if (!strcmp(name, "reserved-memory")) return RESERVED;
        if (!strcmp(name, "memory@0")) return MEMORY;
        if (!strcmp(name, "soc")) return SOC;
    }
    if (parent == CHOSEN && !strcmp(name, "framebuffer@0")) return FB;
    if (parent == RESERVED && !strcmp(name, "osd@0")) return OSD;
    if (parent == SOC && !strcmp(name, "timer@20008060")) return TIMER;
    return OTHER;
}

enum field {
    MODEL, RAM, RD_START, RD_END, OSD_REG, FB_TYPE, FB_REG, WIDTH_PROP,
    HEIGHT_PROP, STRIDE, FORMAT, STATUS, CLOCK_HZ, FIELD_COUNT
};

static const char model[] = "vizio,m260va-mx\0mediatek,mt5387";
static const char framebuffer[] = "simple-framebuffer";

/* Locate fixed-width properties in an authenticated v17 FDT. Do not grow
 * the blob or change offsets, and reject missing or duplicate entries. */
static int fields(uint8_t *dt, uint32_t size, uint8_t **out) {
    static const struct { enum node node; const char *name; uint32_t length; } props[] = {
        {ROOT, "compatible", sizeof(model)}, {MEMORY, "reg", 8},
        {CHOSEN, "linux,initrd-start", 4}, {CHOSEN, "linux,initrd-end", 4},
        {OSD, "reg", 8}, {FB, "compatible", sizeof(framebuffer)}, {FB, "reg", 8},
        {FB, "width", 4}, {FB, "height", 4}, {FB, "stride", 4},
        {FB, "format", 9}, {FB, "status", 9}, {TIMER, "clock-frequency", 4}
    };
    _Static_assert(sizeof(props)/sizeof(props[0]) == FIELD_COUNT, "Missing FDT fields");
    if (size < 40 || get32(dt) != 0xd00dfeed || get32(dt+4) != size || get32(dt+20) != 17)
        return -1;
    uint32_t at = get32(dt+8), strings = get32(dt+12);
    uint32_t names = get32(dt+32), bytes = get32(dt+36);
    if (at < 56 || (at | bytes) % 4 || at > strings || strings > size ||
        names > size-strings || bytes > strings-at) return -1;
    uint32_t end = at+bytes, depth = 0, matched = 0;
    enum node stack[12];
    int root = 0;
    while (end-at >= 4) {
        uint32_t token = get32(dt+at);
        at += 4;
        if (token == 1) { /* FDT_BEGIN_NODE */
            const char *name = (const char *)dt+at;
            const char *nul = memchr(name, 0, end-at);
            if (!nul || depth == sizeof(stack)/sizeof(stack[0])) return -1;
            if (!depth && (root || *name)) return -1;
            stack[depth] = depth ? child(stack[depth-1], name) : ROOT;
            ++depth;
            root = 1;
            at += ((uint32_t)(nul-name)+4) & ~3u;
        } else if (token == 2) {
            if (!depth) return -1;
            --depth;
        } else if (token == 3) { /* FDT_PROP */
            if (!depth || end-at < 8) return -1;
            uint32_t len = get32(dt+at), offset = get32(dt+at+4);
            at += 8;
            if (len > end-at || offset >= names) return -1;
            const char *name = (const char *)dt+strings+offset;
            if (!memchr(name, 0, names-offset)) return -1;
            for (unsigned i = 0; i < FIELD_COUNT; ++i) {
                if (stack[depth-1] != props[i].node || strcmp(name, props[i].name)) continue;
                if (out[i] || props[i].length != len) return -1;
                out[i] = dt+at;
                ++matched;
            }
            at += (len+3) & ~3u;
        } else if (token == 9) {
            return at == end && !depth && matched == FIELD_COUNT ? 0 : -1;
        } else if (token != 4) return -1;
    }
    return -1;
}

static int overlaps(const void *a, uint32_t an, const void *b, uint32_t bn) {
    uintptr_t x = (uintptr_t)a, y = (uintptr_t)b;
    return x <= y ? y-x < an : x-y < bn;
}

static int check_display(const struct mt5387 *tv, void *dest, uint32_t physical,
                         uint32_t used, uint32_t *pixel_address) {
    const struct tv_osd *osd = &tv->osd;
    const struct tv_screen *s = &tv->screen;
    if (!osd->cpu || !s->pixels || osd->physical < LOW_RESERVED || osd->physical >= RAM_SIZE ||
        !osd->bytes || osd->bytes > RAM_SIZE-osd->physical ||
        (osd->physical | osd->bytes) % 4096 ||
        (physical < osd->physical+osd->bytes && osd->physical < physical+used) ||
        overlaps(dest, used, osd->cpu, osd->bytes)) return -1;
    uintptr_t delta = (uintptr_t)s->pixels - (uintptr_t)osd->cpu;
    if (delta >= osd->bytes || !s->height || !s->width || s->width > 1920 || s->height > 1080 ||
        (s->pixel_bytes != 2 && s->pixel_bytes != 4) || s->pitch < s->width*s->pixel_bytes ||
        s->pitch > (osd->bytes-delta)/s->height ||
        (tv->timer.hz != 27000000 && tv->timer.hz != 54000000)) return -1;

    *pixel_address = osd->physical+delta;
    return 0;
}

static void configure_display(const struct mt5387 *tv, uint8_t **p, uint32_t pixel_address) {
    const struct tv_osd *osd = &tv->osd;
    const struct tv_screen *s = &tv->screen;
    put32(p[CLOCK_HZ], tv->timer.hz);
    put32(p[OSD_REG], osd->physical);
    put32(p[OSD_REG]+4, osd->bytes);
    put32(p[FB_REG], pixel_address);
    put32(p[FB_REG]+4, s->pitch*s->height);
    put32(p[WIDTH_PROP], s->width);
    put32(p[HEIGHT_PROP], s->height);
    put32(p[STRIDE], s->pitch);
    memcpy(p[FORMAT], s->pixel_bytes == 4 ? "a8r8g8b8" : "r5g6b5\0\0", 9);
    memcpy(p[STATUS], "okay\0\0\0\0", 9);
}

static int prepare_linux(const struct mt5387 *tv, const struct tv_linux *image,
                         void *dest, uint32_t physical, uint32_t bytes, uint32_t *fdt) {
    if (!image || !dest || !fdt || !image->kernel || !image->dtb || !image->initrd ||
        physical < ZIMAGE_MIN || physical >= RAM_SIZE || physical % 4096 ||
        !bytes || bytes > RAM_SIZE-physical || image->kernel_size < 48 ||
        image->kernel_size > TV_KERNEL_MAX || image->dtb_size < 40 ||
        image->dtb_size > TV_INITRD_OFFSET-TV_FDT_OFFSET || image->initrd_size < 18) return -1;
    const uint32_t tree = TV_FDT_OFFSET, rd = TV_INITRD_OFFSET;
    if (rd > bytes || image->initrd_size > bytes-rd) return -1;
    uint32_t used = rd+image->initrd_size;
    uint32_t pixel_address = 0;
    if (tv && check_display(tv, dest, physical, used, &pixel_address)) return -1;
    if (overlaps(dest, used, image->kernel, image->kernel_size) ||
        overlaps(dest, used, image->dtb, image->dtb_size) ||
        overlaps(dest, used, image->initrd, image->initrd_size)) return -1;

    uint8_t *data = dest, *p[FIELD_COUNT] = {0};
    memcpy(data+tree, image->dtb, image->dtb_size);
    if (fields(data+tree, image->dtb_size, p) || memcmp(p[MODEL], model, sizeof(model)) ||
        memcmp(p[FB_TYPE], framebuffer, sizeof(framebuffer)) || get32(p[RAM]) ||
        get32(p[RAM]+4) != RAM_SIZE || memcmp(p[STATUS], "disabled", 9)) return -1;
    put32(p[RD_START], physical+rd);
    put32(p[RD_END], physical+used);
    if (tv) {
        configure_display(tv, p, pixel_address);
    } else {
        /* The X935 entry supplies neither an active plane nor its memory bounds.
         * Leave simplefb disabled and retain the signed board clock setting. */
        if (get32(p[CLOCK_HZ]) != 27000000 && get32(p[CLOCK_HZ]) != 54000000) return -1;
        put32(p[OSD_REG], TV_BOOT_BASE+TV_BOOT_BYTES);
        put32(p[OSD_REG]+4, RAM_SIZE-(TV_BOOT_BASE+TV_BOOT_BYTES));
    }
    memcpy(data, image->kernel, image->kernel_size);
    memcpy(data+rd, image->initrd, image->initrd_size);
    *fdt = physical+tree;
    return 0;
}

int mt5387_prepare_linux(const struct mt5387 *tv, const struct tv_linux *image,
                         void *dest, uint32_t physical, uint32_t bytes, uint32_t *fdt) {
    if (!tv) return -1;
    return prepare_linux(tv, image, dest, physical, bytes, fdt);
}

int mt5387_prepare_headless(const struct tv_linux *image, void *dest, uint32_t *fdt) {
    return prepare_linux(NULL, image, dest, TV_BOOT_BASE, TV_BOOT_BYTES, fdt);
}
