/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#include "warm.h"

extern const uint8_t embedded_ctw[], embedded_end[];

static int embedded_linux(struct tv_linux *image) {
    size_t bytes = (uintptr_t)embedded_end - (uintptr_t)embedded_ctw;
    return tv_linux_verify(embedded_ctw, bytes, image);
}

/* X935 supplies no framebuffer pointer. Look for a live OSD before the
 * Linux handoff and keep its descriptors and pixels reserved together. */
int stock_main(void) {
    void *kernel = (void *)(uintptr_t)TV_BOOT_BASE;
    struct tv_linux image;
    uint32_t fdt;
    if (embedded_linux(&image)) return -2;
    struct mt5387 tv = {
        .osd = {(void *)(uintptr_t)TV_OSD_BASE, TV_OSD_BASE, TV_OSD_BYTES},
        .plane = (volatile uint32_t *)TV_OSD1,
        .timer = {.hz = 27000000},
    };
    if (!mt5387_boot_display(&tv, (const volatile uint32_t *)TV_CKGEN)) {
        if (mt5387_prepare_linux(&tv, &image, kernel, TV_BOOT_BASE, TV_BOOT_BYTES, &fdt))
            return -4;
        mt5387_present(&tv.screen, dashboard_boot_screen());
    } else if (mt5387_prepare_headless(&image, kernel, &fdt)) {
        return -4;
    }
    return tv_linux_jump(kernel, (void *)(uintptr_t)fdt);
}

int warm_main(uint32_t tag, struct tv_warm *board) {
    if (tag != TV_WARM_V1 || !board) return -1;
    board->prepared_fdt = 0;
    if (board->action == TV_MENU && board->services)
        return mt5387_start(&board->arena, board->timer_hz, board->services);
    if (board->action != TV_PREPARE && board->action != TV_RUN) return -1;
    struct tv_linux image;
    if (embedded_linux(&image)) return -2;
    struct mt5387 tv = {.osd = board->arena, .timer = {.hz = board->timer_hz}};
    if (mt5387_display(&tv.screen, board->plane, &tv.osd)) return -3;
    void *kernel = (void *)(uintptr_t)board->kernel_base;
    if (mt5387_prepare_linux(&tv, &image, kernel, board->kernel_base, board->kernel_bytes,
                             &board->prepared_fdt)) return -4;
    mt5387_present(&tv.screen, dashboard_boot_screen());
    if (board->action == TV_PREPARE) return 0;
    return tv_linux_jump(kernel, (void *)(uintptr_t)board->prepared_fdt);
}
