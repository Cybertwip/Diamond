/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#include "warm.h"

extern const uint8_t embedded_ctw[], embedded_end[];

int warm_main(uint32_t tag, struct tv_warm *board) {
    if (tag != TV_WARM_V1 || !board) return -1;
    board->prepared_fdt = 0;
    if (board->action == TV_MENU && board->services)
        return mt5387_start(&board->arena, board->timer_hz, board->services);
    if (board->action != TV_PREPARE && board->action != TV_RUN) return -1;
    struct tv_linux image;
    size_t bytes = (uintptr_t)embedded_end - (uintptr_t)embedded_ctw;
    if (tv_linux_verify(embedded_ctw, bytes, &image)) return -2;
    struct mt5387 tv = {.osd = board->arena, .timer = {.hz = board->timer_hz}};
    if (mt5387_display(&tv.screen, board->plane, &tv.osd)) return -3;
    void *kernel = (void *)(uintptr_t)board->kernel_base;
    if (mt5387_prepare_linux(&tv, &image, kernel, board->kernel_base, board->kernel_bytes,
                             &board->prepared_fdt)) return -4;
    if (board->action == TV_PREPARE) return 0;
    return tv_linux_jump(kernel, (void *)(uintptr_t)board->prepared_fdt);
}
