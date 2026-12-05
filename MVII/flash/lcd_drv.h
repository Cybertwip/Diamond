/*
 * lcd_drv.h — MT6592 LCD / DDP display path (J36 Ultra)
 *
 * Surgical extraction of the MediaTek lcd_drv.c / disp_drv DDP path: display
 * MTCMOS power domain, MMSYS/INFRA clock gates, and the OVL -> RDMA -> COLOR/BLS
 * -> DSI video scanout pipeline. Linux deps removed.
 */
#ifndef MT6592_LCD_DRV_H
#define MT6592_LCD_DRV_H

#include <stdint.h>

/* Power up the display MTCMOS domain and ungate the INFRA/MMSYS/DISP clocks
 * (plus the cold MIPI reference PLL unless MVII_MT6592_WARM_LK). */
int mt6592_lcd_clocks_on(void);

/* Bring up the OVL/RDMA/COLOR/BLS DDP route and the DSI video engine, then
 * commit the DDP mutex so frames scan out continuously.
 *
 *   fb_addr     : ARGB8888 framebuffer physical address (layer 0 source).
 *   solid_color : if non-zero, the OVL outputs this ARGB colour from its ROI
 *                 background with NO DRAM reads (layer 0 stays disabled) — use
 *                 0xFFFFFFFF to paint the whole panel white without touching
 *                 DRAM. If zero, layer 0 reads the framebuffer at fb_addr.
 *
 * Returns 0 on success (the mutex SOF poll is advisory and non-fatal). */
int mt6592_lcd_scanout(uint32_t fb_addr, uint32_t solid_color);

/* Clean (writeback) a CPU framebuffer range to PoC so the OVL/RDMA reads see
 * the painted pixels. Posted writeback, no dsb drain (see notes in the .c). */
void mt6592_lcd_clean_fb(uintptr_t start, uintptr_t len);

#endif /* MT6592_LCD_DRV_H */
