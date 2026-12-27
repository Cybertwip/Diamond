/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
/* Bare-metal receiver test board. All addresses are for QEMU Versatile/PB.
 * The UART emulates an ordered byte stream, not USB timing or a DP PHY. */
#include "stream.h"

#define REG(address) (*(volatile uint32_t *)(uintptr_t)(address))
#define PL011(off) REG(0x101f1000u + (off))
#define PL110(off) REG(0x10120000u + (off))

static struct dv_receiver rx;
static uint32_t scanout[2][DV_PIXELS] __attribute__((aligned(16)));

static int uart_read(void *ctx, uint8_t *dst, size_t capacity)
{
    (void)ctx;
    for (size_t i = 0; i < capacity; ++i) {
        while (PL011(0x18) & (1u << 4)) {}
        dst[i] = (uint8_t)PL011(0);
    }
    return (int)capacity;
}

static void reply(char ch)
{
    while (PL011(0x18) & (1u << 5)) {}
    PL011(0) = ch;
}

static void present(uint32_t *out)
{
    for (unsigned i = 0; i < DV_PIXELS; ++i) {
        unsigned c = rx.pixels[i];
        unsigned r = c >> 11, g = (c >> 5) & 63, b = c & 31;
        out[i] = ((r << 3 | r >> 2) << 16) | ((g << 2 | g >> 4) << 8) | (b << 3 | b >> 2);
    }
    PL110(0x10) = (uintptr_t)out;
    PL110(0x18) = (1u << 11) | (1u << 8) | (1u << 5) | (5u << 1) | 1u;
}

void receiver_start(void)
{
    PL110(0) = (DV_WIDTH / 16 - 1) << 2;
    PL110(4) = DV_HEIGHT - 1;
    PL110(8) = (DV_WIDTH - 1) << 16;
    PL011(0x2c) = 0x70;
    PL011(0x30) = 0x301;
    reply('R');
    unsigned back = 0;
    while (dv_receive(&rx, uart_read, NULL) == DV_FRAME) {
        present(scanout[back]);
        back ^= 1;
        reply('F');
    }
    reply('!');
    for (;;) __asm__ volatile("mcr p15, 0, %0, c7, c0, 4" :: "r"(0) : "memory");
}
