/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#pragma once
#include <stddef.h>
#include <stdint.h>
#include "inputs.h"

/* A board port hands over an initialized panel, an exclusively owned OSD
 * arena mapped uncached, a running BIM timer 2, and a configured NEC receiver. */
struct tv_osd {
    void *cpu;
    uint32_t physical;
    uint32_t bytes;
};

struct tv_screen {
    void *pixels;
    uint32_t width, height, pitch, pixel_bytes;
};

struct tv_timer {
    uint32_t previous, hz, remainder, micros, seconds, fraction;
};

/* The ARM zImage decompressor uses BSS, stack and heap above the file.
 * Give it a full MiB of private space even for a maximum-size kernel. */
enum { TV_KERNEL_MAX = 4 << 20, TV_FDT_OFFSET = 5 << 20, TV_INITRD_OFFSET = 6 << 20 };

struct mt5387 {
    struct tv_screen screen;
    struct tv_osd osd;
    struct tv_timer timer;
    volatile uint32_t *bim;
    volatile uint32_t *ir;
    volatile uint32_t *plane;
    enum key last_key;
    uint32_t last_press;
};

/* A board owner must stop capture before changing the HDMI mux, then
 * restore the receiver and audio pipeline for the selected input. */
struct tv_services {
    void *context;
    const struct tv_upgrade *upgrade;
    const struct tv_tuner *tuner;
    volatile uint32_t *exclusive_key_adc; /* NULL leaves the keypad read-only. */
    /* Only supply a quiesced USB block satisfying mt5387_usb.h. */
    volatile uint32_t *exclusive_usb;
    /* Return NULL when the HDMI block is powered down or inaccessible. */
    const volatile uint32_t *(*enabled_receiver)(void *context);
    enum tv_source (*active_source)(void *context);
    int (*select_source)(void *context, enum tv_source source);
    int (*standby)(void *context);
    /* Optional dedicated Linux buffer, outside the loader, stack, staging
     * area and display. quiesce must stop all DMA except the live OSD and
     * leave the CPU in the identity-mapped state required by linux_jump.S. */
    uint32_t linux_base, linux_bytes;
    int (*quiesce)(void *context);
};

int mt5387_prepare_linux(const struct mt5387 *tv, const struct tv_linux *image,
                         void *dest, uint32_t physical, uint32_t bytes, uint32_t *fdt);
/* X935 supplies no display descriptor. Keep the upper 16 MiB outside Linux. */
enum { TV_BOOT_BASE = 32 << 20, TV_BOOT_BYTES = 16 << 20,
       TV_OSD_BASE = TV_BOOT_BASE + TV_BOOT_BYTES, TV_OSD_BYTES = 16 << 20,
       TV_OSD1 = 0x20021100 };
int mt5387_prepare_headless(const struct tv_linux *image, void *dest, uint32_t *fdt);
int mt5387_display(struct tv_screen *out, const volatile uint32_t *plane, const struct tv_osd *arena);
int mt5387_boot_display(struct mt5387 *tv, const volatile uint32_t *ckgen);
void mt5387_present(const struct tv_screen *out, const uint32_t *source);
int mt5387_attach(struct mt5387 *tv, const struct tv_osd *arena, uint32_t timer_hz);
void mt5387_poll_timer(struct mt5387 *tv);
enum key mt5387_read_key(struct mt5387 *tv);
int mt5387_start(const struct tv_osd *arena, uint32_t timer_hz, const struct tv_services *services);
