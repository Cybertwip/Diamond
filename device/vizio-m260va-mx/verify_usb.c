/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
/* QEMU-only integration test. Use the board library's actual signed CTW
 * reader and FDT preparation. Only the final machine description changes
 * for the QEMU peripherals. No persistent storage callbacks are provided. */
#include <string.h>
#include "mt5387.h"
#include "usb_storage.h"

extern int versatile_usb_open(struct tv_msc *disk);
extern void versatile_usb_stop(void);
extern void versatile_display_stop(void);
extern const uint8_t versatile_dtb[], versatile_end[];

enum {
    STAGING = 0x01800000, KERNEL = 0x02000000, VERSATILE_FDT = 0x03400000,
    DISPLAY = 0x03800000
};

static void verify_linux(void *context, const struct tv_linux *image) {
    (void)context;
    const struct mt5387 board = {
        .osd = {(void *)DISPLAY, DISPLAY, 5 << 20},
        .screen = {(void *)(DISPLAY+4096), 1366, 768, 5472, 4},
        .timer = {.hz = 27000000}
    };
    uint32_t fdt;
    if (mt5387_prepare_linux(&board, image, (void *)KERNEL, KERNEL, 16 << 20, &fdt)) {
        board_log("MT5387 memory or device tree rejected");
        return;
    }
    board_log("MT5387 RAM handoff prepared");
    board_log("Switching to the QEMU Versatile/PB peripheral tree");
    size_t size = (uintptr_t)versatile_end - (uintptr_t)versatile_dtb;
    if (size > DISPLAY-VERSATILE_FDT) return;
    memcpy((void *)VERSATILE_FDT, versatile_dtb, size);
    versatile_usb_stop();
    versatile_display_stop();
    board_log("Diamond RAM boot -> Linux ARMv5");
    tv_linux_jump((void *)KERNEL, (void *)VERSATILE_FDT);
}

enum update_result board_update(struct tv_pending *pending) {
    static struct tv_msc disk;
    if (!disk.sectors) {
        if (versatile_usb_open(&disk)) return USB_UNAVAILABLE;
        board_log("USB mass storage ready");
    }
    const struct tv_upgrade io = {
        .media = &disk, .sectors = disk.sectors, .sector = tv_msc_sector,
        .staging = (void *)STAGING, .capacity = 4 << 20,
        .running_version = 1, .run_linux = verify_linux
    };
    return tv_usb_update(&io, pending);
}
