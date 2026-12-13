/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
/* QEMU Versatile/PB only. The MT5387 has different peripherals. */
#include "inputs.h"

#define REG(address) (*(volatile uint32_t *)(address))
#define LCD(offset) REG(0x10120000 + (offset))
#define KMI(offset) REG(0x10006000 + (offset))
#define TIMER(offset) REG(0x101e2000 + (offset))
#define UART(offset) REG(0x101f1000 + (offset))

static enum tv_source simulated_input = TV_HDMI1;

void board_inputs(struct tv_inputs *out) {
    *out = (struct tv_inputs){.active = simulated_input, .hdmi1 = TV_PRESENT, .hdmi2 = TV_ABSENT,
        .av = {TV_PRESENT, TV_PRESENT, TV_ABSENT, TV_PRESENT, 32},
        .hdmi_mux = simulated_input == TV_HDMI2 ? TV_HDMI2 : TV_HDMI1};
    if (simulated_input == TV_HDMI1)
        out->rx = (struct tv_hdmi_status){TV_PRESENT, TV_PRESENT, TV_ABSENT, 1280, 720};
}

int board_select(enum tv_source source) {
    simulated_input = source;
    board_log(tv_source_name(source));
    return 0;
}

int board_standby(void) { return -1; }

#ifndef TV_RAM_BOOT
enum update_result board_update(struct tv_pending *pending) {
    (void)pending;
    return USB_UNAVAILABLE;
}
#else
void versatile_display_stop(void) {
    LCD(0x18) = 0;
    KMI(0) = 0;
    TIMER(8) = 0;
    TIMER(0x0c) = 1;
    REG(0x10140014) = 1u << 4;
}
#endif

void board_log(const char *message) {
    while (*message) {
        while (UART(0x18) & (1u << 5)) {}
        UART(0) = (unsigned char)*message++;
    }
    UART(0) = '\n';
}

void board_init(void) {
    board_log("DIAMOND ARM926 Versatile/PB native 64 MiB");
    KMI(0) = 4;                  /* Enable PL050 keyboard. */
    KMI(8) = 0xf4;               /* Start PS/2 scan codes. */
    LCD(0) = (WIDTH / 16 - 1) << 2;
    LCD(4) = HEIGHT - 1;
    LCD(8) = (WIDTH - 1) << 16;
    TIMER(0x00) = 20000;         /* SP804 periodic 20 ms wake-up. */
    TIMER(0x08) = 0xe2;
    REG(0x10140010) = 1u << 4;   /* VIC timer 0, IRQ masked on the core. */
    TIMER(0x20) = 0xffffffffu;
    TIMER(0x28) = 0x82;          /* Timer 1 counts down at 1 MHz. */
}

void board_display(const uint32_t *pixels) {
    LCD(0x10) = (uintptr_t)pixels;
    LCD(0x18) = (1u << 11) | (1u << 8) | (1u << 5) | (5u << 1) | 1u;
}

uint32_t board_seconds(void) {
    return REG(0x101e8000);      /* PL031 UTC. */
}

uint32_t board_ticks(void) {
    return ~TIMER(0x24);
}

void board_wait(void) {
    TIMER(0x0c) = 1;
    __asm__ volatile("mcr p15, 0, %0, c7, c0, 4" :: "r"(0) : "memory");
}

enum key board_key(void) {
    static int release;
    while (KMI(4) & 0x10) {
        unsigned code = KMI(8) & 255;
        if (code == 0xe0) continue;
        if (code == 0xf0) { release = 1; continue; }
        if (release) { release = 0; continue; }
        switch (code) {
        case 0x43: return INPUT_KEY; /* I */
        case 0x4d: return POWER_KEY; /* P */
        case 0x6b: case 0x75: return LEFT;
        case 0x74: case 0x72: return RIGHT;
        case 0x5a: case 0x29: return SELECT;
        case 0x76: case 0x66: return BACK;
        }
    }
    return NONE;
}
