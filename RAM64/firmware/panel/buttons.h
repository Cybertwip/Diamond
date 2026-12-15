// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "panel.h"

#if BOARD==1
#include "../../../device/j36-ultra/mvii-board/mt6592_board_j36.h"
// Ignore each held input until that same input has been seen released.
// In particular GPIO 93 can idle low even with the pull-up enabled.
struct j36_buttons { unsigned matrix, pad, power; };
static inline enum key j36_sample(struct j36_buttons *b,unsigned matrix,
                                  unsigned pad,int power) {
    b->matrix|=~matrix;
    b->pad|=~pad;
    if (!power) b->power=1;
    if (power>0 && b->power) return POWER;
    matrix&=b->matrix;
    pad&=b->pad;
#define PRESSED(k) (matrix & (1u << MT6592_J36_KEY_##k##_MATRIX))
    if (PRESSED(MENU)) return MENU;
    if (PRESSED(START)) return START;
    if (PRESSED(SELECT)) return SELECT_LINK;
    if (PRESSED(A)) return ACCEPT;
    if (PRESSED(B)) return BACK;
    if (PRESSED(X)) return DEL;
    if (PRESSED(Y)) return REVEAL;
    if (PRESSED(VOL_UP) || PRESSED(L1)) return UP;
    if (PRESSED(VOL_DOWN) || PRESSED(R1)) return DOWN;
#undef PRESSED
    for (unsigned i=0;i<4;i++) if (pad&(1u<<i)) return UP+i;
    return NONE;
}
#else
static inline enum key pixi_sample(int valid,unsigned pon,int volume_up) {
    if (valid && (pon&1)) return POWER;
    if (valid && (pon&2)) return DOWN;
    if (volume_up) return valid ? UP : SINGLE;
    return NONE;
}
#endif
