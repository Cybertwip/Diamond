// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "../../../device/j36-ultra/mvii-board/mt6592_disp_hw.h"

// Preserve LK's latched diamond. Only adjust the duty of an already
// running RAM64 backlight, without touching the panel, mux or clocks.
struct j36_light { uint32_t last; int dim; };

static inline void j36_idle_light(struct j36_light *light, uint32_t now, int active) {
    if (active) light->last=now;
    int dim=!active && (light->dim || now-light->last>=30000u);
    if (dim==light->dim) return;
    // An unmatched handoff stays untouched, even if it already uses 6%.
    light->last=now;
    unsigned pin=MTK_BACKLIGHT_GPIO;
    unsigned mux=REG(MTK_GPIO_BASE+MTK_GPIO_MODE_BASE+pin/5*MTK_GPIO_STRIDE);
    if (((mux>>((pin%5)*3))&7)!=1) return;
    if (!(REG(MTK_SPM_BASE+MTK_SPM_PWR_STATUS)&
          REG(MTK_SPM_BASE+MTK_SPM_PWR_STATUS_S)&MTK_DIS_PWR_STA_MASK)) return;
    if ((REG(MTK_MMSYS_BASE+MTK_MMSYS_CG_CON0)&0x001fffffu) ||
        (REG(MTK_MMSYS_BASE+MTK_MMSYS_CG_CON1)&0xfu)) return;
    if (!(REG(MTK_BLS_BASE+MTK_BLS_EN)&MTK_BLS_ENABLE_BIT)) return;
    const unsigned normal=1023u | ((12u*1023u/100u)<<16);
    const unsigned low=1023u | ((6u*1023u/100u)<<16);
    if (REG(MTK_BLS_BASE+MTK_BLS_PWM_CON_1)==(dim ? normal : low)) {
        REG(MTK_BLS_BASE+MTK_BLS_PWM_CON_1)=dim ? low : normal;
        light->dim=dim;
    }
}
