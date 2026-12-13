/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
/* Separate QEMU caller for the exact bytes recovered from the P935 record.
 * This file is never linked into the board payload. */
#include "warm.h"

__asm__(".section .text.start,\"ax\"\n"
        ".global _start\n"
        "_start: ldr sp, =0x01000000\n"
        "b fixture\n"
        ".text\n");

static void serial(const char *text) {
    volatile uint32_t *port = (volatile uint32_t *)0x101f1000;
    while (*text) {
        while (port[6] & 32) {}
        *port = *text++;
    }
}

void fixture(void) {
    typedef int (*warm_entry)(uint32_t, struct tv_warm *);
    const warm_entry enter = (warm_entry)0x10000;
    uint32_t *desc = (uint32_t *)0x03800000;
    const uint32_t plane[] = {1, (uintptr_t)desc >> 4};
    desc[0] = 14u << 28;
    desc[1] = plane[1]+256;
    desc[4] = 1366 | 768 << 12 | 342u << 23;
    struct tv_warm request = {
        .action = TV_PREPARE, .timer_hz = 27000000,
        .arena = {desc, (uintptr_t)desc, 5 << 20}, .plane = plane,
        .kernel_base = 0x02000000, .kernel_bytes = 16 << 20
    };
    serial("ARM926 calling recovered program\n");
    if (enter(0, &request) != -1 || enter(TV_WARM_V1, &request) ||
        request.prepared_fdt != request.kernel_base+TV_FDT_OFFSET ||
        *(uint32_t *)(uintptr_t)request.prepared_fdt != 0xedfe0dd0) {
        serial("Preparation failed\n");
    } else {
        serial("MT5387 tree prepared, switching to Versatile/PB peripherals\n");
        tv_linux_jump((void *)(uintptr_t)request.kernel_base, (void *)0x03400000);
    }
    for (;;) {}
}
