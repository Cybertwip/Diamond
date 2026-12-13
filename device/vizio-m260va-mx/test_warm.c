/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
/* Separate QEMU caller for the exact bytes recovered from the P935 record.
 * This file is never linked into the board payload. */
#include "warm.h"
#include <string.h>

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

#ifdef TEST_X935
/* Only fit.py's exact, locally verified X935 can be mapped here. Exercise
 * its read-only configuration and filename helpers in isolation. No loader
 * startup, package processing, USB hardware or flash device is involved. */
static int check_discovery(void) {
    uintptr_t (*config)(unsigned) = (void *)0x00d0406b;
    int (*panel_setting)(unsigned, uint32_t *) = (void *)0x00d0b6f9;
    const char *(*panel_name)(unsigned) = (void *)0x00d0abc1;
    const char *(*find)(const char *, const char *) = (void *)0x00d05af1;
    int (*family)(const char *) = (void *)0x00d05b33;
    static const char good[64] = "VIZIO_VA19222426_USA_MT5387_ALL_ATSC_TEST.pkg";
    static const char wrong[64] = "VIZIO_VA19222426_USA_MT5366_ALL_ATSC_TEST.pkg";
    static const char short_name[64] = "VIZIO_VA19222426_USA_MT5387_ALL_ATSC.pkg";
    uint32_t value;
    return !panel_setting(97, &value) && value == 1 &&
           !panel_setting(98, &value) && value == 0x39f &&
           !panel_setting(112, &value) && value == 0 &&
           !strcmp(panel_name(130), "PANEL_LG_26_EXN") &&
           config(47) == 1 && config(49) == 0x00d0493c &&
           !strcmp((const char *)config(49), "upgrade.pkg") &&
           find(good, ".pkg") && !find(good, ".PKG") &&
           family(good) && !family(wrong) && !family(short_name);
}
#endif

void fixture(void) {
    typedef int (*warm_entry)(uint32_t, struct tv_warm *);
    const warm_entry enter = (warm_entry)0x10000;
#ifdef TEST_X935
    if (!check_discovery()) {
        serial("Discovery failed\n");
    } else {
        serial("X935 startup scan and filename checks passed\n");
        /* The final X935 call is blx r0. No valid Diamond board pointer. */
        enter(0x10000, (struct tv_warm *)(uintptr_t)0xffffffff);
        serial("Boot entry failed\n");
    }
#else
    uint32_t *desc = (uint32_t *)0x03800000;
    const volatile uint32_t *pixels = desc+1024;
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
        *(uint32_t *)(uintptr_t)request.prepared_fdt != 0xedfe0dd0 ||
        pixels[0] != 0xff171c23 || pixels[280*1368+690] != 0xff64ebbc ||
        pixels[1366] || pixels[1367]) {
        serial("Preparation failed\n");
    } else {
        serial("Diamond splash rendered into 1366x768 ARGB, padding preserved\n");
        serial("MT5387 tree prepared, switching to Versatile/PB peripherals\n");
        tv_linux_jump((void *)(uintptr_t)request.kernel_base, (void *)0x01800000);
    }
#endif
    for (;;) {}
}
