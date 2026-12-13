/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#include <stdint.h>

/* The QEMU loader has copied all three images into guest RAM. */
extern int tv_linux_jump(const void *kernel, const void *fdt);
extern void board_log(const char *message);

void dashboard(void) {
    const uint32_t *kernel = (const uint32_t *)0x02000000;
    const uint32_t *fdt = (const uint32_t *)0x02f00000;
    const uint8_t *initrd = (const uint8_t *)0x03000000;
    if (kernel[9] != 0x016f2818 || kernel[11] - kernel[10] != KERNEL_BYTES ||
        fdt[0] != 0xedfe0dd0 || __builtin_bswap32(fdt[1]) != FDT_BYTES ||
        initrd[0] != 0x1f || initrd[1] != 0x8b) {
        board_log("Invalid RAM boot inputs");
        return;
    }
    board_log("Diamond RAM boot -> Linux ARMv5");
    tv_linux_jump(kernel, fdt);
    board_log("Unsupported CPU state");
}

/* The RAM test does not turn on the PL110 or start any DMA. */
void board_init(void) {}

void board_log(const char *message) {
    volatile uint32_t *uart = (volatile uint32_t *)0x101f1000;
    while (*message) {
        while (uart[6] & 32u) {}
        uart[0] = (unsigned char)*message++;
    }
    uart[0] = '\n';
}
