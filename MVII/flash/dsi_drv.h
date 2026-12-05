/*
 * dsi_drv.h — MT6592 DSI host + MIPITX D-PHY (J36 Ultra / nv3051f)
 *
 * Faithful port of the vendor kernel dsi_drv.c. The public entry points mirror
 * the stock function names and run the genuine register sequences (read-modify-
 * write on the typed register structs), parameterised by a panel-params struct
 * that replaces the kernel's LCM_PARAMS.
 */
#ifndef MT6592_DSI_DRV_H
#define MT6592_DSI_DRV_H

#include <stdint.h>

/* DSI_MODE_CTRL.MODE values (dsi_reg.h DSI_MODE_CTRL enum). */
#define DSI_CMD_MODE            0
#define DSI_SYNC_PULSE_VDO_MODE 1
#define DSI_SYNC_EVENT_VDO_MODE 2
#define DSI_BURST_VDO_MODE      3

/* DSI_PS_Control ps_type (dsi_reg.h DSI_PS_TYPE enum). */
#define PACKED_PS_16BIT_RGB565  0
#define LOOSELY_PS_18BIT_RGB666 1
#define PACKED_PS_24BIT_RGB888  2
#define PACKED_PS_18BIT_RGB666  3

/* ── Genuine dsi_drv.c entry points (stock names) ── */
void DSI_PowerOn(void);          /* enable DSI engine/digital clocks */
void DSI_Reset(void);
void DSI_SetMode(unsigned int mode);
void DSI_PHY_clk_setting(void);  /* MIPITX D-PHY PLL (RMW bitfields) */
void DSI_PHY_TIMCONFIG(void);    /* DSI host D-PHY HS timing */
void DSI_TXRX_Control(void);
void DSI_PS_Control(void);
void DSI_Config_VDO_Timing(void);
void DSI_Set_VM_CMD(void);
void DSI_clk_HS_mode(int enter);
void DSI_EnableClk(void);
void DSI_Start(void);

/* ── DCS panel program (command mode) ── */
int  DSI_dcs_write_short(uint8_t cmd, int has_param, uint8_t param);
int  DSI_dcs_write_long(uint8_t cmd, const uint8_t *params, uint32_t count);
int  mt6592_dsi_panel_init(void);   /* SWRESET + nv3051f table + SLPOUT + COLMOD */

/* Read back 8 key MIPITX-PLL + DSI-host registers (live clock-state probe). */
#if MVII_J36_LK_JD9365
void mt6592_dsi_readback(uint32_t out[12]);
void mt6592_dsi_video_kick(void);
uint32_t mt6592_dsi_busy_stalls(void);
#else
void mt6592_dsi_readback(uint32_t out[8]);
#endif

/* ── High-level bring-up (stock init_dsi order) ──
 * Sequence: mt6592_dsi_video_setup() -> mt6592_dsi_panel_init() (DCS in LP) ->
 * DDP route (lcd_drv) -> mt6592_dsi_video_start(). */
void mt6592_dsi_phy_pll_on(void);   /* DSI_PHY_clk_setting + DSI_PHY_TIMCONFIG */
void mt6592_dsi_video_setup(void);  /* PLL+Init+TXRX+TIMCONFIG+PS+VDO timing+VM_CMD, leaves LP */
void mt6592_dsi_video_start(void);  /* DSI_SetMode(video) + clk_HS + DSI_Start */

#endif /* MT6592_DSI_DRV_H */
