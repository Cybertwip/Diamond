/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#include "mt5387.h"
#include "mt5387_usb.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

static void test_display(void) {
    static _Alignas(16) uint32_t memory[TV_OSD_BYTES/4];
    uint32_t active[] = {1, TV_OSD_BASE >> 4};
    struct mt5387 startup = {
        .plane = active, .osd = {memory, TV_OSD_BASE, sizeof(memory)}
    };
    uint32_t ckgen[80] = {[0x118/4] = (1u << 15) | (1u << 17), [0x108/4] = 1u << 15};
    memory[0] = 14u << 28;
    memory[1] = active[1]+2;
    memory[4] = 1366 | (768 << 12) | (342u << 23);
    assert(!mt5387_boot_display(&startup, ckgen));
    assert(startup.screen.pixels == memory+8 && startup.screen.pitch == 5472);
    ckgen[0x108/4] |= 1u << 17; /* Backlight off */
    assert(mt5387_boot_display(&startup, ckgen));
    ckgen[0x108/4] = 0; /* LVDS off */
    assert(mt5387_boot_display(&startup, ckgen));
    ckgen[0x108/4] = 1u << 15;
    active[0] = 0;
    assert(mt5387_boot_display(&startup, ckgen));
    active[0] = 1;
    active[1] |= 1u << 28; /* Invalid descriptor that would wrap to the arena */
    assert(mt5387_boot_display(&startup, ckgen));
    active[1] = TV_OSD_BASE >> 4;
    memory[4] -= 1;
    assert(mt5387_boot_display(&startup, ckgen));

    _Alignas(16) uint32_t map[32] = {0};
    struct tv_osd arena = {map, 0x100000, sizeof(map)};
    uint32_t plane[] = {1, arena.physical >> 4};
    uint32_t bim[32] = {[0x70/4] = UINT32_MAX, [0x74/4] = 20, [0x78/4] = 3 << 16};
    uint32_t ir[7] = {0};
    struct mt5387 tv = {.bim = bim, .ir = ir, .plane = plane};
    map[0] = 14u << 28;
    map[1] = plane[1]+2;
    map[4] = 2 | (2 << 12) | (1 << 23);
    assert(mt5387_attach(&tv, &arena, 27000000) == 0);
    static uint32_t pixels[WIDTH*HEIGHT];
    pixels[(HEIGHT/4)*WIDTH+WIDTH/4] = 0xff0000;
    pixels[(HEIGHT*3/4)*WIDTH+WIDTH*3/4] = 0x00ff00;
    mt5387_present(&tv.screen, pixels);
    assert(map[8] == 0xffff0000 && map[9] == 0xff000000 && map[13] == 0xff00ff00);
    map[0] = 11u << 28;
    assert(mt5387_display(&tv.screen, plane, &arena) == 0);
    mt5387_present(&tv.screen, pixels);
    uint16_t colors[2];
    memcpy(colors, map+8, 4);
    assert(colors[0] == 0xf800 && colors[1] == 0);
    memcpy(colors, map+12, 4);
    assert(colors[0] == 0 && colors[1] == 0x07e0);
    map[1] = plane[1];
    assert(mt5387_display(&tv.screen, plane, &arena) != 0);
    map[1] = plane[1]+7;
    assert(mt5387_display(&tv.screen, plane, &arena) != 0);
    map[1] = plane[1]+2;
    map[4] |= 16;
    assert(mt5387_display(&tv.screen, plane, &arena) != 0);
    map[4] &= ~16u;
    map[0] |= 1 << 27;
    assert(mt5387_display(&tv.screen, plane, &arena) != 0);
    map[0] &= ~(1u << 27);
    assert(mt5387_attach(&tv, &arena, 0) != 0);
    bim[0x74/4] -= 26;
    mt5387_poll_timer(&tv);
    assert(!tv.timer.micros);
    bim[0x74/4] -= 27000001;
    mt5387_poll_timer(&tv);
    assert(tv.timer.micros == 1000001 && tv.timer.seconds == 1);
    ir[0] = 33;
    ir[1] = 0xb847fb04;
    assert(mt5387_read_key(&tv) == LEFT && ir[6] == 1);
    assert(mt5387_read_key(&tv) == NONE);
    ir[1] ^= 0x10000;
    assert(mt5387_read_key(&tv) == NONE);
    ir[0] = 32;
    ir[1] = 0xbb44fb04;
    assert(mt5387_read_key(&tv) == SELECT);
    ir[1] = 0xb649fb04;
    assert(mt5387_read_key(&tv) == BACK);
    ir[1] = 0xd02ffb04;
    assert(mt5387_read_key(&tv) == INPUT_KEY);
    ir[1] = 0xf708fb04;
    assert(mt5387_read_key(&tv) == POWER_KEY);
    for (unsigned n = 0; n < 6; ++n) {
        tv.timer.micros += 110000;
        assert(mt5387_read_key(&tv) == NONE);
    }
    puts("MT5387 simulated OSD, timer wrap and NEC input passed");
}

static void test_linux(void) {
    _Alignas(16) uint8_t osd[4096], tree[4096];
    static _Alignas(16) uint8_t dest[TV_INITRD_OFFSET+4096];
    FILE *input = fopen("board.dtb", "rb");
    assert(input);
    uint32_t size = fread(tree, 1, sizeof(tree), input);
    assert(size > 40 && size < 4000 && feof(input));
    fclose(input);
    const uint8_t kernel[57] = {1}, initrd[64] = {2};
    struct tv_linux image = {kernel, tree, initrd, sizeof(kernel), size, sizeof(initrd)};
    struct mt5387 tv = {
        .osd = {osd, 0x03800000, sizeof(osd)},
        .screen = {osd+32, 4, 4, 16, 2},
        .timer = {.hz = 54000000}
    };
    uint32_t base = 0x02000000, fdt = 0;
    assert(mt5387_prepare_linux(&tv, &image, dest, base, TV_INITRD_OFFSET+63, &fdt));
    assert(mt5387_prepare_linux(&tv, &image, dest, base-4096, sizeof(dest), &fdt));
    assert(mt5387_prepare_linux(&tv, &image, dest, 0x03fff000, sizeof(dest), &fdt));
    assert(mt5387_prepare_linux(&tv, &image, dest, tv.osd.physical-4096, sizeof(dest), &fdt));
    struct tv_linux overlap = image;
    overlap.dtb = dest+32;
    assert(mt5387_prepare_linux(&tv, &overlap, dest, base, sizeof(dest), &fdt));
    assert(mt5387_prepare_headless(&overlap, dest, &fdt));
    assert(mt5387_prepare_linux(NULL, &image, dest, base, sizeof(dest), &fdt));
    tv.screen.pixels = osd+sizeof(osd)-32;
    assert(mt5387_prepare_linux(&tv, &image, dest, base, sizeof(dest), &fdt));
    tv.screen.pixels = osd+32;
    for (uint32_t i = 0; i+15 <= size; i++) {
        if (!memcmp(tree+i, "vizio,m260va-mx", 15)) {
            tree[i] ^= 1;
            assert(mt5387_prepare_linux(&tv, &image, dest, base, sizeof(dest), &fdt));
            tree[i] ^= 1;
            break;
        }
    }
    tree[8] ^= 0x80;  /* invalid FDT structure offset */
    assert(mt5387_prepare_linux(&tv, &image, dest, base, sizeof(dest), &fdt));
    assert(mt5387_prepare_headless(&image, dest, &fdt));
    tree[8] ^= 0x80;
    assert(!fdt);
    assert(!mt5387_prepare_headless(&image, dest, &fdt));
    assert(fdt == TV_BOOT_BASE+TV_FDT_OFFSET && !memcmp(kernel, dest, sizeof(kernel)) &&
           !memcmp(initrd, dest+TV_INITRD_OFFSET, sizeof(initrd)));
    FILE *headless = fopen("headless.dtb", "wb");
    assert(headless && fwrite(dest+TV_FDT_OFFSET, 1, size, headless) == size && !fclose(headless));
    for (int bpp = 2; bpp <= 4; bpp += 2) {
        tv.screen.pixel_bytes = bpp;
        assert(!mt5387_prepare_linux(&tv, &image, dest, base, sizeof(dest), &fdt));
        assert(fdt == base+TV_FDT_OFFSET && !memcmp(kernel, dest, sizeof(kernel)) &&
               !memcmp(initrd, dest+TV_INITRD_OFFSET, sizeof(initrd)));
        FILE *output = fopen(bpp == 2 ? "handoff2.dtb" : "handoff4.dtb", "wb");
        assert(output && fwrite(dest+TV_FDT_OFFSET, 1, size, output) == size && !fclose(output));
    }
}

static volatile uint32_t regs[0x1000/4];
static int respond;
static uint32_t clock_us(void) {
    static uint32_t now;
    now += 10000;
    unsigned index = (regs[0x80c/4] >> 16) & 255;
    if (respond && index == 1) regs[0x810/4] &= ~(1u << 16);
    if (respond && index == 2 && (regs[0x814/4] & (32u << 16))) {
        regs[0x814/4] = (1u << 16) | 64;
        regs[0x818/4] = 3;
        regs[0x828/4] = 0x00adcafe;
    }
    return now;
}

static void test_usb_host(void) {
    struct mt5387_usb port = {.base = regs, .micros = clock_us};
    struct tv_usb_host bus;
    assert(mt5387_usb_host(&port, &bus) != 0);
    regs[0x420/4] = 0x1f0f;
    regs[0x860/4] = 0x0606001d;
    regs[0x864/4] = (8u << 16) | 8;
    assert(mt5387_usb_host(&port, &bus) != 0); /* overlapping FIFO allocations */
    regs[0x864/4] = (72u << 16) | 8;
    regs[0x808/4] = 1;
    assert(mt5387_usb_host(&port, &bus) != 0 && !regs[0x800/4]);
    regs[0x808/4] = 0;
    assert(mt5387_usb_host(&port, &bus) == 0);
    assert(port.speed == 0x80 && !regs[0x800/4]);
    uint8_t data[3] = {1, 2, 3};
    respond = 1;
    assert(bus.bulk(bus.context, 1, 1, 64, data, 3) == 3);
    assert(regs[0x824/4] == 0x030201 && regs[0x6ec/4] == 4);
    assert(bus.bulk(bus.context, 1, 0x82, 64, data, 3) == 3);
    assert(data[0] == 0xfe && data[1] == 0xca && data[2] == 0xad);
    respond = 0;
    assert(bus.bulk(bus.context, 1, 1, 64, data, 3) == -1 && port.failed);
    puts("MT5387 USB ownership checks, FIFO tails and timeout passed");
}

enum { FILE_BYTES = 1152 };
struct device {
    uint8_t file[FILE_BYTES], staging[FILE_BYTES], inactive[FILE_BYTES];
    int fat32, no_file, broken_chain, corrupt_read, fail_write, writes, trial;
};

static void put16(uint8_t *dst, uint32_t n) {
    dst[0] = n;
    dst[1] = n >> 8;
}
static void put32(uint8_t *dst, uint32_t n) {
    put16(dst, n);
    put16(dst+2, n >> 16);
}

/* Sparse, synthetic FAT16 superfloppy or MBR partition containing FAT32. */
static int sector(void *context, uint32_t lba, uint8_t *out) {
    struct device *d = context;
    memset(out, 0, 512);
    if (d->fat32 && !lba) {
        out[450] = 12;
        put32(out+454, 1);
        put32(out+458, 70000);
        put16(out+510, 0xaa55);
        return 0;
    }
    lba -= d->fat32;
    uint32_t root = d->fat32 ? 551 : 21;
    if (!lba) {
        out[0] = 0xeb;
        put16(out+11, 512);
        out[13] = out[14] = out[16] = 1;
        if (d->fat32) {
            put32(out+32, 70000);
            put32(out+36, 550);
            put32(out+44, 2);
        } else {
            put16(out+17, 16);
            put16(out+19, 5000);
            put16(out+22, 20);
        }
        put16(out+510, 0xaa55);
    } else if (lba == 1) {
        if (d->fat32) {
            put32(out+8, 0xfffffff);
            put32(out+12, d->broken_chain ? 3 : 6);
            put32(out+24, 4);
            put32(out+16, 0xfffffff);
        } else {
            put16(out+4, d->broken_chain ? 0xffff : 5);
            put16(out+10, 3);
            put16(out+6, 0xffff);
        }
    } else if (lba == root) {
        if (!d->no_file) {
            memcpy(out, "DIAMOND CTW", 11);
            put16(out+26, d->fat32 ? 3 : 2);
            put32(out+28, FILE_BYTES);
        }
    } else if (lba == root+1) memcpy(out, d->file, 512);
    else if (lba == root+4) memcpy(out, d->file+512, 512);
    else if (lba == root+2) memcpy(out, d->file+1024, FILE_BYTES-1024);
    else return -1;
    return 0;
}

static int prepare(void *ctx, uint32_t size) {
    struct device *d = ctx;
    assert(size == FILE_BYTES);
    ++d->writes;
    memset(d->inactive, 0xff, size);
    return 0;
}

static int write_data(void *ctx, uint32_t at, const uint8_t *p, uint32_t size) {
    struct device *d = ctx;
    if (d->fail_write) return -1;
    assert(at <= FILE_BYTES && size <= FILE_BYTES-at);
    memcpy(d->inactive+at, p, size);
    return 0;
}

static int read_data(void *ctx, uint32_t at, uint8_t *p, uint32_t size) {
    struct device *d = ctx;
    assert(at <= FILE_BYTES && size <= FILE_BYTES-at);
    memcpy(p, d->inactive+at, size);
    if (d->corrupt_read) p[0] ^= 1;
    return 0;
}

static int trial(void *ctx, uint32_t version) {
    struct device *d = ctx;
    assert(version == 2 && !memcmp(d->inactive, d->file, FILE_BYTES));
    ++d->trial;
    return 0;
}

static void fixture(struct device *d, const char *name) {
    FILE *file = fopen(name, "rb");
    assert(file && fread(d->file, 1, FILE_BYTES, file) == FILE_BYTES);
    assert(getc(file) == EOF);
    fclose(file);
}

static void test_updates(int fat32) {
    struct device d = {.fat32 = fat32};
    struct tv_upgrade io = {
        .context = &d, .sectors = fat32 ? 70001 : 5000, .sector = sector,
        .staging = d.staging, .capacity = FILE_BYTES, .running_version = 1, .bank_bytes = FILE_BYTES,
        .prepare_inactive = prepare, .read_inactive = read_data, .write_inactive = write_data,
        .schedule_trial = trial
    };
    struct tv_pending p = {0};
    assert(tv_usb_update(NULL, &p) == USB_UNAVAILABLE);
    d.no_file = 1;
    assert(tv_usb_update(&io, &p) == USB_NONE);
    d.no_file = 0;
    fixture(&d, "other");
    assert(tv_usb_update(&io, &p) == USB_INVALID);
    fixture(&d, "valid");
    --io.sectors;
    assert(tv_usb_update(&io, &p) == USB_INVALID);
    ++io.sectors;
    --io.bank_bytes;
    assert(tv_usb_update(&io, &p) == USB_INVALID);
    ++io.bank_bytes;
    d.broken_chain = 1;
    assert(tv_usb_update(&io, &p) == USB_INVALID);
    d.broken_chain = 0;
    d.file[64] ^= 1;
    assert(tv_usb_update(&io, &p) == USB_INVALID);
    d.file[64] ^= 1;
    d.file[1100] ^= 1;
    assert(tv_usb_update(&io, &p) == USB_INVALID);
    d.file[1100] ^= 1;
    io.running_version = 3;
    assert(tv_usb_update(&io, &p) == USB_OLD);
    io.running_version = 1;
    assert(tv_usb_update(&io, &p) == USB_READY && p.version == 2);
    fixture(&d, "replacement");
    assert(tv_usb_update(&io, &p) == USB_CHANGED && !p.version);
    assert(tv_usb_update(&io, &p) == USB_READY);
    p.version = 0;
    assert(tv_usb_update(&io, &p) == USB_READY && !d.writes);
    d.fail_write = 1;
    assert(tv_usb_update(&io, &p) == USB_FAILED && !d.trial);
    d.fail_write = 0;
    d.corrupt_read = 1;
    assert(tv_usb_update(&io, &p) == USB_READY);
    assert(tv_usb_update(&io, &p) == USB_FAILED && !d.trial);
    d.corrupt_read = 0;
    assert(tv_usb_update(&io, &p) == USB_READY);
    assert(tv_usb_update(&io, &p) == USB_RESTART && d.trial == 1);
    io.running_version = 2;
    assert(tv_usb_update(&io, &p) == USB_OLD && d.trial == 1);
    printf("FAT%d, signature, version, confirmation, failed writes, readback and trial passed\n",
           fat32 ? 32 : 16);
}

int main(void) {
    test_display();
    test_linux();
    test_usb_host();
    test_updates(0);
    test_updates(1);
    return 0;
}
