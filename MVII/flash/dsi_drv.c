/*
 * dsi_drv.c — MT6592 DSI host + MIPITX D-PHY (J36 Ultra / nv3051f)
 *
 * 1:1 surgical extraction from
 *   Reference/android/mediatek/platform/mt6592/kernel/drivers/video/dsi_drv.c
 * Register sequences, PHY PLL, TIMCON, mode switches, and nv3051f DCS table
 * kept identical to the Android reference (linux glue trimmed).
 */
#include "dsi_drv.h"
#include "dsi_reg.h"

#include <stdint.h>

/* ── Physical bases (bare metal). See dsi_reg.h header note. ── */
#define DSI_BASE          0x1400C000u
#define MIPI_CONFIG_BASE  0x10010000u
#define DSI_EFUSE_RES3    0x10206180u   /* IO_VIRT_TO_PHYS(0xF0206180) */

static PDSI_REGS     const DSI_REG     = (PDSI_REGS)DSI_BASE;
static PDSI_PHY_REGS const DSI_PHY_REG = (PDSI_PHY_REGS)MIPI_CONFIG_BASE;

/* DSI command queue (DSI_BASE + 0x180): 32 x 4 bytes. */
#define DSI_CMDQ(i)      (DSI_BASE + 0x180u + ((i) * 4u))
#define DSI_CMDQ_WORDS   32u

/* ── Panel parameters (the kernel's lcm_params.dsi). J36 Ultra / nv3051f. ── */
typedef struct {
    unsigned int PLL_CLOCK;             /* MHz; data_rate = PLL_CLOCK*2 */
    unsigned int LANE_NUM;              /* 1..4 */
    unsigned int mode;                  /* DSI_*_VDO_MODE */
    unsigned int ssc_disable;
    unsigned int ssc_range;             /* 0 => default delta1 = 5 */
    unsigned int rgb565;                /* 0 => RGB888 (3 bytes/pixel) */

    unsigned int vertical_sync_active;
    unsigned int vertical_backporch;
    unsigned int vertical_frontporch;
    unsigned int vertical_active_line;

    unsigned int horizontal_sync_active;
    unsigned int horizontal_backporch;
    unsigned int horizontal_frontporch;
    unsigned int horizontal_active_pixel;
    unsigned int horizontal_bllp;
} dsi_lcm_params;

/* Values: board header (mt6592_board_j36.h) + RE_FINDINGS.md DSI host dump
 * (VBP=0x0e, VFP=0x10, VACT=0x1e0). PLL_CLOCK=100 => 200 Mbps/lane => txdiv=4. */
static const dsi_lcm_params g_lcm = {
    .PLL_CLOCK = 100,
    .LANE_NUM  = 3,
    .mode      = DSI_BURST_VDO_MODE,
    .ssc_disable = 0,
    .ssc_range   = 0,
    .rgb565      = 0,

    .vertical_sync_active   = 2,
    .vertical_backporch     = 14,
    .vertical_frontporch    = 16,
    .vertical_active_line   = 480,

    .horizontal_sync_active = 2,
    .horizontal_backporch   = 24,
    .horizontal_frontporch  = 30,
    .horizontal_active_pixel= 640,
    .horizontal_bllp        = 0,
};

/* ── freestanding helpers (replace mdelay / ASSERT) ── */
static void mdelay(uint32_t ms)      { while (ms--) for (volatile uint32_t i = 0; i < 12000u; ++i) {} }
static void udelay_cycles(uint32_t c){ for (volatile uint32_t i = 0; i < c; ++i) {} }

/* ============================ DSI host ============================ */

void DSI_PowerOn(void)
{
    /* The kernel enables MT_CG_DISP1_DSI_ENGINE / DSI_DIGITAL clocks here; on
     * this target the MMSYS DISP clock gates are opened by lcd_drv. Assert the
     * DSI engine enable bit (DSI_EnableClk equivalent). */
    OUTREGBIT(DSI_COM_CTRL_REG, DSI_REG->DSI_COM_CTRL, DSI_EN, 1);
}

void DSI_Reset(void)
{
    OUTREGBIT(DSI_COM_CTRL_REG, DSI_REG->DSI_COM_CTRL, DSI_RESET, 1);
    OUTREGBIT(DSI_COM_CTRL_REG, DSI_REG->DSI_COM_CTRL, DSI_RESET, 0);
}

void DSI_SetMode(unsigned int mode)
{
    OUTREGBIT(DSI_MODE_CTRL_REG, DSI_REG->DSI_MODE_CTRL, MODE, mode);
}

void DSI_EnableClk(void)
{
    OUTREGBIT(DSI_COM_CTRL_REG, DSI_REG->DSI_COM_CTRL, DSI_EN, 1);
}

void DSI_Start(void)
{
    OUTREGBIT(DSI_START_REG, DSI_REG->DSI_START, DSI_START, 0);
    OUTREGBIT(DSI_START_REG, DSI_REG->DSI_START, DSI_START, 1);
}

int DSI_clk_HS_state(void)
{
    return DSI_REG->DSI_PHY_LCCON.LC_HS_TX_EN ? 1 : 0;
}

void DSI_clk_HS_mode(int enter)
{
    DSI_PHY_LCCON_REG tmp = DSI_REG->DSI_PHY_LCCON;
    if (enter && !DSI_clk_HS_state()) {
        tmp.LC_HS_TX_EN = 1;
        OUTREG32(&DSI_REG->DSI_PHY_LCCON, AS_UINT32(&tmp));
    } else if (!enter && DSI_clk_HS_state()) {
        tmp.LC_HS_TX_EN = 0;
        OUTREG32(&DSI_REG->DSI_PHY_LCCON, AS_UINT32(&tmp));
    }
}

void DSI_Set_VM_CMD(void)
{
    OUTREGBIT(DSI_VM_CMD_CON_REG, DSI_REG->DSI_VM_CMD_CON, TS_VFP_EN, 1);
    OUTREGBIT(DSI_VM_CMD_CON_REG, DSI_REG->DSI_VM_CMD_CON, VM_CMD_EN, 1);
}

/* ── DSI_TXRX_Control (lane-enable mask encoding from the stock switch) ── */
void DSI_TXRX_Control(void)
{
    DSI_TXRX_CTRL_REG tmp = DSI_REG->DSI_TXRX_CTRL;

    switch (g_lcm.LANE_NUM) {
        case 1: tmp.LANE_NUM = 1;   break;
        case 2: tmp.LANE_NUM = 3;   break;
        case 3: tmp.LANE_NUM = 0x7; break;
        case 4: tmp.LANE_NUM = 0xF; break;
        default: tmp.LANE_NUM = 0x7; break;
    }
    tmp.VC_NUM       = 0;
    tmp.DIS_EOT      = 1;   /* MIPI_DSI_MODE_NO_EOT_PACKET */
    tmp.NULL_EN      = 0;
    tmp.MAX_RTN_SIZE = 0;
    tmp.HSTX_CKLP_EN = 1;   /* MIPI_DSI_CLOCK_NON_CONTINUOUS */
    OUTREG32(&DSI_REG->DSI_TXRX_CTRL, AS_UINT32(&tmp));
}

/* ── DSI_PS_Control: DSI_PS_SEL = (ps_type > LOOSELY) ? 5-ps_type : ps_type ── */
void DSI_PS_Control(void)
{
    DSI_PSCTRL_REG tmp = DSI_REG->DSI_PSCTRL;
    unsigned int ps_type = g_lcm.rgb565 ? PACKED_PS_16BIT_RGB565 : PACKED_PS_24BIT_RGB888;
    unsigned int dsiTmpBufBpp = g_lcm.rgb565 ? 2u : 3u;
    unsigned int ps_wc = g_lcm.horizontal_active_pixel * dsiTmpBufBpp;
    unsigned int vact_line = g_lcm.vertical_active_line;

    if (ps_type > LOOSELY_PS_18BIT_RGB666)
        tmp.DSI_PS_SEL = (5u - ps_type);   /* RGB888(2) => 3 */
    else
        tmp.DSI_PS_SEL = ps_type;
    tmp.DSI_PS_WC = ps_wc;

    OUTREG32(&DSI_REG->DSI_VACT_NL, AS_UINT32(&vact_line));
    OUTREG32(&DSI_REG->DSI_PSCTRL, AS_UINT32(&tmp));
    OUTREG32(&DSI_REG->DSI_HSTX_CKL_WC, ps_wc);
}

/* ── DSI_Config_VDO_Timing ── */
#define ALIGN_TO(x, n)  (((x) + ((n) - 1)) & ~((n) - 1))

void DSI_Config_VDO_Timing(void)
{
    unsigned int horizontal_sync_active_byte = 0;
    unsigned int horizontal_backporch_byte;
    unsigned int horizontal_frontporch_byte;
    unsigned int horizontal_bllp_byte;
    unsigned int dsiTmpBufBpp = g_lcm.rgb565 ? 2u : 3u;

    OUTREG32(&DSI_REG->DSI_VSA_NL, g_lcm.vertical_sync_active);
    OUTREG32(&DSI_REG->DSI_VBP_NL, g_lcm.vertical_backporch);
    OUTREG32(&DSI_REG->DSI_VFP_NL, g_lcm.vertical_frontporch);
    OUTREG32(&DSI_REG->DSI_VACT_NL, g_lcm.vertical_active_line);

    if (g_lcm.mode == DSI_SYNC_EVENT_VDO_MODE || g_lcm.mode == DSI_BURST_VDO_MODE) {
        horizontal_backporch_byte =
            ((g_lcm.horizontal_backporch + g_lcm.horizontal_sync_active) * dsiTmpBufBpp - 10);
    } else {
        horizontal_sync_active_byte = (g_lcm.horizontal_sync_active * dsiTmpBufBpp - 10);
        horizontal_backporch_byte   = (g_lcm.horizontal_backporch * dsiTmpBufBpp - 10);
    }

    horizontal_frontporch_byte = (g_lcm.horizontal_frontporch * dsiTmpBufBpp - 12);
    horizontal_bllp_byte       = (g_lcm.horizontal_bllp * dsiTmpBufBpp);

    OUTREG32(&DSI_REG->DSI_HSA_WC, ALIGN_TO(horizontal_sync_active_byte, 4));
    OUTREG32(&DSI_REG->DSI_HBP_WC, ALIGN_TO(horizontal_backporch_byte, 4));
    OUTREG32(&DSI_REG->DSI_HFP_WC, ALIGN_TO(horizontal_frontporch_byte, 4));
    OUTREG32(&DSI_REG->DSI_BLLP_WC, ALIGN_TO(horizontal_bllp_byte, 4));
}

/* ── DSI_PHY_clk_setting: MIPITX D-PHY PLL (RMW bitfields, stock order) ── */
void DSI_PHY_clk_setting(void)
{
    unsigned int data_Rate = g_lcm.PLL_CLOCK * 2;
    unsigned int txdiv = 1, pcw;
    unsigned int delta1 = 5;     /* default SSC range 0%~-5% */
    unsigned int pdelta1;
    uint32_t m_hw_res3, temp1, temp2, temp3, temp4, temp5;

    /* Per-lane RT_CODE from efuse 0x10206180 (default 0x8 when zero). */
    m_hw_res3 = INREG32(DSI_EFUSE_RES3);
    temp1 = (m_hw_res3 >> 28) & 0xF;
    temp2 = (m_hw_res3 >> 24) & 0xF;
    temp3 = (m_hw_res3 >> 20) & 0xF;
    temp4 = (m_hw_res3 >> 16) & 0xF;
    temp5 = (m_hw_res3 >> 12) & 0xF;

    OUTREGBIT(MIPITX_DSI_TOP_CON_REG, DSI_PHY_REG->MIPITX_DSI_TOP_CON, RG_DSI_LNT_IMP_CAL_CODE, 8);
    OUTREGBIT(MIPITX_DSI_TOP_CON_REG, DSI_PHY_REG->MIPITX_DSI_TOP_CON, RG_DSI_LNT_HS_BIAS_EN, 1);

    OUTREGBIT(MIPITX_DSI_BG_CON_REG, DSI_PHY_REG->MIPITX_DSI_BG_CON, RG_DSI_V032_SEL, 4);
    OUTREGBIT(MIPITX_DSI_BG_CON_REG, DSI_PHY_REG->MIPITX_DSI_BG_CON, RG_DSI_V04_SEL, 4);
    OUTREGBIT(MIPITX_DSI_BG_CON_REG, DSI_PHY_REG->MIPITX_DSI_BG_CON, RG_DSI_V072_SEL, 4);
    OUTREGBIT(MIPITX_DSI_BG_CON_REG, DSI_PHY_REG->MIPITX_DSI_BG_CON, RG_DSI_V10_SEL, 4);
    OUTREGBIT(MIPITX_DSI_BG_CON_REG, DSI_PHY_REG->MIPITX_DSI_BG_CON, RG_DSI_V12_SEL, 4);
    OUTREGBIT(MIPITX_DSI_BG_CON_REG, DSI_PHY_REG->MIPITX_DSI_BG_CON, RG_DSI_BG_CKEN, 1);
    OUTREGBIT(MIPITX_DSI_BG_CON_REG, DSI_PHY_REG->MIPITX_DSI_BG_CON, RG_DSI_BG_CORE_EN, 1);

    mdelay(10);

    OUTREGBIT(MIPITX_DSI0_CON_REG, DSI_PHY_REG->MIPITX_DSI0_CON, RG_DSI0_CKG_LDOOUT_EN, 1);
    OUTREGBIT(MIPITX_DSI0_CON_REG, DSI_PHY_REG->MIPITX_DSI0_CON, RG_DSI0_LDOCORE_EN, 1);

    OUTREGBIT(MIPITX_DSI_PLL_PWR_REG, DSI_PHY_REG->MIPITX_DSI_PLL_PWR, DA_DSI0_MPPLL_SDM_PWR_ON, 1);
    OUTREGBIT(MIPITX_DSI_PLL_PWR_REG, DSI_PHY_REG->MIPITX_DSI_PLL_PWR, DA_DSI0_MPPLL_SDM_ISO_EN, 1);
    mdelay(10);
    OUTREGBIT(MIPITX_DSI_PLL_PWR_REG, DSI_PHY_REG->MIPITX_DSI_PLL_PWR, DA_DSI0_MPPLL_SDM_ISO_EN, 0);

    OUTREGBIT(MIPITX_DSI_PLL_CON0_REG, DSI_PHY_REG->MIPITX_DSI_PLL_CON0, RG_DSI0_MPPLL_PREDIV, 0);
    OUTREGBIT(MIPITX_DSI_PLL_CON0_REG, DSI_PHY_REG->MIPITX_DSI_PLL_CON0, RG_DSI0_MPPLL_POSDIV, 0);

    if (data_Rate != 0) {
        if (data_Rate >= 500)      txdiv = 1;
        else if (data_Rate >= 250) txdiv = 2;
        else if (data_Rate >= 125) txdiv = 4;
        else if (data_Rate > 62)   txdiv = 8;
        else                       txdiv = 16;

        switch (txdiv) {
            case 1:
                OUTREGBIT(MIPITX_DSI_PLL_CON0_REG, DSI_PHY_REG->MIPITX_DSI_PLL_CON0, RG_DSI0_MPPLL_TXDIV0, 0);
                OUTREGBIT(MIPITX_DSI_PLL_CON0_REG, DSI_PHY_REG->MIPITX_DSI_PLL_CON0, RG_DSI0_MPPLL_TXDIV1, 0);
                break;
            case 2:
                OUTREGBIT(MIPITX_DSI_PLL_CON0_REG, DSI_PHY_REG->MIPITX_DSI_PLL_CON0, RG_DSI0_MPPLL_TXDIV0, 1);
                OUTREGBIT(MIPITX_DSI_PLL_CON0_REG, DSI_PHY_REG->MIPITX_DSI_PLL_CON0, RG_DSI0_MPPLL_TXDIV1, 0);
                break;
            case 4:
                OUTREGBIT(MIPITX_DSI_PLL_CON0_REG, DSI_PHY_REG->MIPITX_DSI_PLL_CON0, RG_DSI0_MPPLL_TXDIV0, 2);
                OUTREGBIT(MIPITX_DSI_PLL_CON0_REG, DSI_PHY_REG->MIPITX_DSI_PLL_CON0, RG_DSI0_MPPLL_TXDIV1, 0);
                break;
            case 8:
                OUTREGBIT(MIPITX_DSI_PLL_CON0_REG, DSI_PHY_REG->MIPITX_DSI_PLL_CON0, RG_DSI0_MPPLL_TXDIV0, 2);
                OUTREGBIT(MIPITX_DSI_PLL_CON0_REG, DSI_PHY_REG->MIPITX_DSI_PLL_CON0, RG_DSI0_MPPLL_TXDIV1, 1);
                break;
            case 16:
                OUTREGBIT(MIPITX_DSI_PLL_CON0_REG, DSI_PHY_REG->MIPITX_DSI_PLL_CON0, RG_DSI0_MPPLL_TXDIV0, 2);
                OUTREGBIT(MIPITX_DSI_PLL_CON0_REG, DSI_PHY_REG->MIPITX_DSI_PLL_CON0, RG_DSI0_MPPLL_TXDIV1, 2);
                break;
            default: break;
        }

        /* pcw = data_Rate*txdiv/13; Post-DIV=4 folded into the /13 ref math. */
        pcw = data_Rate * txdiv / 13;
        OUTREGBIT(MIPITX_DSI_PLL_CON2_REG, DSI_PHY_REG->MIPITX_DSI_PLL_CON2, RG_DSI0_MPPLL_SDM_PCW_H, (pcw & 0x7F));
        OUTREGBIT(MIPITX_DSI_PLL_CON2_REG, DSI_PHY_REG->MIPITX_DSI_PLL_CON2, RG_DSI0_MPPLL_SDM_PCW_16_23,
                  ((256 * (data_Rate * txdiv % 13) / 13) & 0xFF));
        OUTREGBIT(MIPITX_DSI_PLL_CON2_REG, DSI_PHY_REG->MIPITX_DSI_PLL_CON2, RG_DSI0_MPPLL_SDM_PCW_8_15,
                  ((256 * (256 * (data_Rate * txdiv % 13) % 13) / 13) & 0xFF));
        OUTREGBIT(MIPITX_DSI_PLL_CON2_REG, DSI_PHY_REG->MIPITX_DSI_PLL_CON2, RG_DSI0_MPPLL_SDM_PCW_0_7,
                  ((256 * (256 * (256 * (data_Rate * txdiv % 13) % 13) % 13) / 13) & 0xFF));

        if (g_lcm.ssc_disable != 1) {
            OUTREGBIT(MIPITX_DSI_PLL_CON1_REG, DSI_PHY_REG->MIPITX_DSI_PLL_CON1, RG_DSI0_MPPLL_SDM_SSC_PH_INIT, 1);
            OUTREGBIT(MIPITX_DSI_PLL_CON1_REG, DSI_PHY_REG->MIPITX_DSI_PLL_CON1, RG_DSI0_MPPLL_SDM_SSC_PRD, 0x1B1);
            if (g_lcm.ssc_range != 0)
                delta1 = g_lcm.ssc_range;
            pdelta1 = (delta1 * data_Rate * txdiv * 262144 + 281664) / 563329;
            OUTREGBIT(MIPITX_DSI_PLL_CON3_REG, DSI_PHY_REG->MIPITX_DSI_PLL_CON3, RG_DSI0_MPPLL_SDM_SSC_DELTA, pdelta1);
            OUTREGBIT(MIPITX_DSI_PLL_CON3_REG, DSI_PHY_REG->MIPITX_DSI_PLL_CON3, RG_DSI0_MPPLL_SDM_SSC_DELTA1, pdelta1);
        }
    }
    OUTREGBIT(MIPITX_DSI_PLL_CON1_REG, DSI_PHY_REG->MIPITX_DSI_PLL_CON1, RG_DSI0_MPPLL_SDM_FRA_EN, 1);

    OUTREGBIT(MIPITX_DSI0_CLOCK_LANE_REG, DSI_PHY_REG->MIPITX_DSI0_CLOCK_LANE, RG_DSI0_LNTC_RT_CODE, (temp1 == 0) ? 0x8 : temp1);
    OUTREGBIT(MIPITX_DSI0_CLOCK_LANE_REG, DSI_PHY_REG->MIPITX_DSI0_CLOCK_LANE, RG_DSI0_LNTC_PHI_SEL, 0x1);
    OUTREGBIT(MIPITX_DSI0_CLOCK_LANE_REG, DSI_PHY_REG->MIPITX_DSI0_CLOCK_LANE, RG_DSI0_LNTC_LDOOUT_EN, 1);
    if (g_lcm.LANE_NUM > 0) {
        OUTREGBIT(MIPITX_DSI0_DATA_LANE0_REG, DSI_PHY_REG->MIPITX_DSI0_DATA_LANE0, RG_DSI0_LNT0_RT_CODE, (temp2 == 0) ? 0x8 : temp2);
        OUTREGBIT(MIPITX_DSI0_DATA_LANE0_REG, DSI_PHY_REG->MIPITX_DSI0_DATA_LANE0, RG_DSI0_LNT0_LDOOUT_EN, 1);
    }
    if (g_lcm.LANE_NUM > 1) {
        OUTREGBIT(MIPITX_DSI0_DATA_LANE1_REG, DSI_PHY_REG->MIPITX_DSI0_DATA_LANE1, RG_DSI0_LNT1_RT_CODE, (temp3 == 0) ? 0x8 : temp3);
        OUTREGBIT(MIPITX_DSI0_DATA_LANE1_REG, DSI_PHY_REG->MIPITX_DSI0_DATA_LANE1, RG_DSI0_LNT1_LDOOUT_EN, 1);
    }
    if (g_lcm.LANE_NUM > 2) {
        OUTREGBIT(MIPITX_DSI0_DATA_LANE2_REG, DSI_PHY_REG->MIPITX_DSI0_DATA_LANE2, RG_DSI0_LNT2_RT_CODE, (temp4 == 0) ? 0x8 : temp4);
        OUTREGBIT(MIPITX_DSI0_DATA_LANE2_REG, DSI_PHY_REG->MIPITX_DSI0_DATA_LANE2, RG_DSI0_LNT2_LDOOUT_EN, 1);
    }
    if (g_lcm.LANE_NUM > 3) {
        OUTREGBIT(MIPITX_DSI0_DATA_LANE3_REG, DSI_PHY_REG->MIPITX_DSI0_DATA_LANE3, RG_DSI0_LNT3_RT_CODE, (temp5 == 0) ? 0x8 : temp5);
        OUTREGBIT(MIPITX_DSI0_DATA_LANE3_REG, DSI_PHY_REG->MIPITX_DSI0_DATA_LANE3, RG_DSI0_LNT3_LDOOUT_EN, 1);
    }

    OUTREGBIT(MIPITX_DSI_PLL_CON0_REG, DSI_PHY_REG->MIPITX_DSI_PLL_CON0, RG_DSI0_MPPLL_PLL_EN, 1);
    mdelay(1);
    if ((data_Rate != 0) && (g_lcm.ssc_disable != 1))
        OUTREGBIT(MIPITX_DSI_PLL_CON1_REG, DSI_PHY_REG->MIPITX_DSI_PLL_CON1, RG_DSI0_MPPLL_SDM_SSC_EN, 1);
    else
        OUTREGBIT(MIPITX_DSI_PLL_CON1_REG, DSI_PHY_REG->MIPITX_DSI_PLL_CON1, RG_DSI0_MPPLL_SDM_SSC_EN, 0);

    /* default POSDIV by 4 */
    OUTREGBIT(MIPITX_DSI_PLL_TOP_REG, DSI_PHY_REG->MIPITX_DSI_PLL_TOP, RG_MPPLL_PRESERVE_L, 3);
    OUTREGBIT(MIPITX_DSI_TOP_CON_REG, DSI_PHY_REG->MIPITX_DSI_TOP_CON, RG_DSI_PAD_TIE_LOW_EN, 0);
}

/* ── DSI_PHY_TIMCONFIG ── */
#define NS_TO_CYCLE(n, c) ((n) / (c))

void DSI_PHY_TIMCONFIG(void)
{
    DSI_PHY_TIMCON0_REG timcon0 = {0, 0, 0, 0};
    DSI_PHY_TIMCON1_REG timcon1 = {0, 0, 0, 0};
    DSI_PHY_TIMCON2_REG timcon2 = {0, 0, 0, 0};
    DSI_PHY_TIMCON3_REG timcon3 = {0, 0, 0, 0};
    unsigned int cycle_time, ui;
    unsigned int hs_trail_m, hs_trail_n;

    /* PLL_CLOCK path: ui/cycle_time from the bit clock (data_rate=PLL_CLOCK*2). */
    ui         = 1000 / (g_lcm.PLL_CLOCK * 2) + 0x01;
    cycle_time = 8000 / (g_lcm.PLL_CLOCK * 2) + 0x01;

    hs_trail_m = 1;
    hs_trail_n = NS_TO_CYCLE(((hs_trail_m * 0x4) + 0x60), cycle_time);
    timcon0.HS_TRAIL = ((hs_trail_m > hs_trail_n) ? hs_trail_m : hs_trail_n) + 0x0a;

    timcon0.HS_PRPR = NS_TO_CYCLE((0x40 + 0x5 * ui), cycle_time);
    if (timcon0.HS_PRPR == 0) timcon0.HS_PRPR = 1;

    timcon0.HS_ZERO = NS_TO_CYCLE((0xC8 + 0x0a * ui), cycle_time);
    if (timcon0.HS_ZERO > timcon0.HS_PRPR) timcon0.HS_ZERO -= timcon0.HS_PRPR;

    timcon0.LPX = NS_TO_CYCLE(0x50, cycle_time);
    if (timcon0.LPX == 0) timcon0.LPX = 1;

    timcon1.TA_GET     = 0x5 * timcon0.LPX;
    timcon1.TA_SURE    = 0x3 * timcon0.LPX / 0x2;
    timcon1.TA_GO      = 0x4 * timcon0.LPX;
    timcon1.DA_HS_EXIT = NS_TO_CYCLE((0x3c + 0x80 * ui), cycle_time);

    timcon2.CLK_TRAIL = NS_TO_CYCLE(0x64, cycle_time) + 0x0a;
    if (timcon2.CLK_TRAIL < 2) timcon2.CLK_TRAIL = 2;
    timcon2.CONT_DET = 0;
    timcon2.CLK_ZERO = NS_TO_CYCLE(0x190, cycle_time);

    timcon3.CLK_HS_PRPR = NS_TO_CYCLE(0x40, cycle_time);
    if (timcon3.CLK_HS_PRPR == 0) timcon3.CLK_HS_PRPR = 1;
    timcon3.CLK_HS_EXIT = 2 * timcon0.LPX;
    timcon3.CLK_HS_POST = NS_TO_CYCLE((0x3c + 0x80 * ui), cycle_time);

    OUTREGBIT(DSI_PHY_TIMCON0_REG, DSI_REG->DSI_PHY_TIMECON0, LPX, timcon0.LPX);
    OUTREGBIT(DSI_PHY_TIMCON0_REG, DSI_REG->DSI_PHY_TIMECON0, HS_PRPR, timcon0.HS_PRPR);
    OUTREGBIT(DSI_PHY_TIMCON0_REG, DSI_REG->DSI_PHY_TIMECON0, HS_ZERO, timcon0.HS_ZERO);
    OUTREGBIT(DSI_PHY_TIMCON0_REG, DSI_REG->DSI_PHY_TIMECON0, HS_TRAIL, timcon0.HS_TRAIL);

    OUTREGBIT(DSI_PHY_TIMCON1_REG, DSI_REG->DSI_PHY_TIMECON1, TA_GO, timcon1.TA_GO);
    OUTREGBIT(DSI_PHY_TIMCON1_REG, DSI_REG->DSI_PHY_TIMECON1, TA_SURE, timcon1.TA_SURE);
    OUTREGBIT(DSI_PHY_TIMCON1_REG, DSI_REG->DSI_PHY_TIMECON1, TA_GET, timcon1.TA_GET);
    OUTREGBIT(DSI_PHY_TIMCON1_REG, DSI_REG->DSI_PHY_TIMECON1, DA_HS_EXIT, timcon1.DA_HS_EXIT);

    OUTREGBIT(DSI_PHY_TIMCON2_REG, DSI_REG->DSI_PHY_TIMECON2, CONT_DET, timcon2.CONT_DET);
    OUTREGBIT(DSI_PHY_TIMCON2_REG, DSI_REG->DSI_PHY_TIMECON2, CLK_ZERO, timcon2.CLK_ZERO);
    OUTREGBIT(DSI_PHY_TIMCON2_REG, DSI_REG->DSI_PHY_TIMECON2, CLK_TRAIL, timcon2.CLK_TRAIL);

    OUTREGBIT(DSI_PHY_TIMCON3_REG, DSI_REG->DSI_PHY_TIMECON3, CLK_HS_PRPR, timcon3.CLK_HS_PRPR);
    OUTREGBIT(DSI_PHY_TIMCON3_REG, DSI_REG->DSI_PHY_TIMECON3, CLK_HS_POST, timcon3.CLK_HS_POST);
    OUTREGBIT(DSI_PHY_TIMCON3_REG, DSI_REG->DSI_PHY_TIMECON3, CLK_HS_EXIT, timcon3.CLK_HS_EXIT);
}

/* ============================ DCS transport ============================ */

static int DSI_WaitNotBusy(void)
{
    for (uint32_t i = 0; i < 4096u; ++i) {
        if (DSI_REG->DSI_INTSTA.BUSY == 0) return 0;
        udelay_cycles(64u);
    }
    return -1;
}

/* DSI_set_cmdq equivalent: write the cmdq words, set size, pulse START. */
static int dsi_send_cmdq(const uint32_t *words, uint32_t count)
{
    if (!words || count == 0 || count > DSI_CMDQ_WORDS) return -1;
    if (DSI_WaitNotBusy() != 0) return -1;

    OUTREGBIT(DSI_START_REG, DSI_REG->DSI_START, DSI_START, 0);
    OUTREG32(&DSI_REG->DSI_INTSTA, 0);
    for (uint32_t i = 0; i < count; ++i)
        OUTREG32(DSI_CMDQ(i), words[i]);
    OUTREG32(&DSI_REG->DSI_CMDQ_SIZE, count);

    OUTREGBIT(DSI_START_REG, DSI_REG->DSI_START, DSI_START, 0);
    OUTREGBIT(DSI_START_REG, DSI_REG->DSI_START, DSI_START, 1);

    if (DSI_WaitNotBusy() != 0) return -1;
    return 0;
}

/* CONFG byte for a LP short/long DCS write: type[1:0], HS=0 (bit3), CL=0. */
int DSI_dcs_write_short(uint8_t cmd, int has_param, uint8_t param)
{
    uint32_t w0;
    /* DSI_DCS_SHORT_PACKET_ID_0 (0x05, no param) / _1 (0x15, one param). */
    if (has_param)
        w0 = ((uint32_t)param << 24) | ((uint32_t)cmd << 16) | (0x15u << 8) | 0x00u;
    else
        w0 = ((uint32_t)cmd << 16) | (0x05u << 8) | 0x00u;
    return dsi_send_cmdq(&w0, 1u);
}

int DSI_dcs_write_long(uint8_t cmd, const uint8_t *params, uint32_t count)
{
    uint32_t words[DSI_CMDQ_WORDS];
    uint32_t bytes = count + 1u;                  /* DCS cmd + params */
    uint32_t word_count = 1u + ((bytes + 3u) / 4u);

    if (count && !params) return -1;
    if (word_count > DSI_CMDQ_WORDS) return -1;

    for (uint32_t i = 0; i < DSI_CMDQ_WORDS; ++i) words[i] = 0u;
    /* DSI_DCS_LONG_PACKET_ID = 0x39, CONFG type=LONG_PACKET_W(2), CL_8BITS. */
    words[0] = (bytes << 16) | (0x39u << 8) | 0x02u;
    for (uint32_t i = 0; i < bytes; ++i) {
        uint8_t b = (i == 0u) ? cmd : params[i - 1u];
        words[1u + (i >> 2)] |= (uint32_t)b << ((i & 3u) * 8u);
    }
    return dsi_send_cmdq(words, word_count);
}

/* ── nv3051f init table (lk.bin LCM driver nv3051f_vga_dsi_vdo_drv) ──
 * 0xFF count=1 selects a register page; the trailing SLPOUT/DISPON are issued by
 * mt6592_dsi_panel_init(). {cmd, param}. Source of truth = lk.bin / RE_FINDINGS. */
typedef struct { uint8_t cmd; uint8_t param; } nv3051f_cmd;
static const nv3051f_cmd k_nv3051f_init[] = {
    {0xff,0x30}, {0xff,0x52}, {0xff,0x01}, {0xe3,0x00}, {0x25,0x10}, {0x28,0x6f},
    {0x29,0x01}, {0x2a,0xdf}, {0x2c,0x22}, {0xc3,0x0f}, {0x37,0x9c}, {0x38,0xa7},
    {0x39,0x41}, {0x80,0x20}, {0x91,0x67}, {0x92,0x67}, {0xa0,0x55}, {0xa1,0x50},
    {0xa3,0x58}, {0xa4,0x9c}, {0xa7,0x02}, {0xa8,0x01}, {0xa9,0x21}, {0xaa,0xfc},
    {0xab,0x28}, {0xac,0x06}, {0xad,0x06}, {0xae,0x06}, {0xaf,0x03}, {0xb0,0x08},
    {0xb1,0x26}, {0xb2,0x28}, {0xb3,0x28}, {0xb4,0x03}, {0xb5,0x08}, {0xb6,0x26},
    {0xb7,0x08}, {0xb8,0x26}, {0x2c,0x22}, {0x5c,0x40}, {0xc0,0x00}, {0xc1,0x00},
    {0xc2,0x00}, {0xff,0x30}, {0xff,0x52}, {0xff,0x02}, {0xb0,0x02}, {0xd0,0x02},
    {0xb1,0x0f}, {0xd1,0x10}, {0xb2,0x11}, {0xd2,0x12}, {0xb3,0x32}, {0xd3,0x33},
    {0xb4,0x36}, {0xd4,0x36}, {0xb5,0x3c}, {0xd5,0x3c}, {0xb6,0x20}, {0xd6,0x20},
    {0xb7,0x3e}, {0xd7,0x3e}, {0xb8,0x0e}, {0xd8,0x0d}, {0xb9,0x05}, {0xd9,0x05},
    {0xba,0x11}, {0xda,0x12}, {0xbb,0x11}, {0xdb,0x11}, {0xbc,0x13}, {0xdc,0x14},
    {0xbd,0x14}, {0xdd,0x14}, {0xbe,0x16}, {0xde,0x18}, {0xbf,0x0e}, {0xdf,0x0f},
    {0xc0,0x17}, {0xe0,0x17}, {0xc1,0x07}, {0xe1,0x08}, {0xff,0x30}, {0xff,0x52},
    {0xff,0x03}, {0x08,0x8a}, {0x09,0x8b}, {0x30,0x00}, {0x31,0x00}, {0x32,0x00},
    {0x33,0x00}, {0x34,0x61}, {0x35,0xd4}, {0x36,0x24}, {0x37,0x03}, {0x40,0x86},
    {0x41,0x87}, {0x42,0x84}, {0x43,0x85}, {0x44,0x11}, {0x45,0xde}, {0x46,0xdd},
    {0x47,0x11}, {0x48,0xe0}, {0x49,0xdf}, {0x50,0x82}, {0x51,0x83}, {0x52,0x80},
    {0x53,0x81}, {0x54,0x11}, {0x55,0xe2}, {0x56,0xe1}, {0x57,0x11}, {0x58,0xe4},
    {0x59,0xe3}, {0x82,0x0f}, {0x83,0x0f}, {0x84,0x00}, {0x85,0x0f}, {0x86,0x0f},
    {0x87,0x0e}, {0x88,0x0e}, {0x89,0x06}, {0x8a,0x06}, {0x8b,0x07}, {0x8c,0x07},
    {0x8d,0x04}, {0x8e,0x04}, {0x8f,0x05}, {0x90,0x05}, {0x98,0x0f}, {0x99,0x0f},
    {0x9a,0x00}, {0x9b,0x0f}, {0x9c,0x0f}, {0x9d,0x0e}, {0x9e,0x0e}, {0x9f,0x06},
    {0xa0,0x06}, {0xa1,0x07}, {0xa2,0x07}, {0xa3,0x04}, {0xa4,0x04}, {0xa5,0x05},
    {0xa6,0x05}, {0xe0,0x02}, {0xe1,0x52}, {0xff,0x30}, {0xff,0x52}, {0xff,0x00},
    {0x36,0x02},
};

int mt6592_dsi_panel_init(void)
{
    uint32_t n = (uint32_t)(sizeof(k_nv3051f_init) / sizeof(k_nv3051f_init[0]));

    (void)DSI_dcs_write_short(0x01, 0, 0);   /* SWRESET */
    mdelay(20);
    for (uint32_t i = 0; i < n; ++i) {
        if (DSI_dcs_write_short(k_nv3051f_init[i].cmd, 1, k_nv3051f_init[i].param) != 0)
            return -1;
        /* small settle for page selects / critical regs */
        if (k_nv3051f_init[i].cmd == 0xff) mdelay(1);
    }
    if (DSI_dcs_write_short(0x11, 0, 0) != 0)  /* SLPOUT */
        return -1;
    mdelay(200);
    (void)DSI_dcs_write_short(0x3A, 1, 0x77);  /* COLMOD RGB888 */
    mdelay(5);
    (void)DSI_dcs_write_short(0x29, 0, 0);     /* DISPON */
    mdelay(20);
    return 0;
}

/* ============================ orchestration ============================ */

void mt6592_dsi_phy_pll_on(void)
{
    DSI_PHY_clk_setting();
    DSI_PHY_TIMCONFIG();
}

/* Single video-mode configuration, matching the stock init_dsi() order:
 *   PLL (clk_switch) -> DSI_Init/PowerOn -> TXRX -> TIMCONFIG -> PS ->
 *   Config_VDO_Timing -> Set_VM_CMD -> DSI_EN.
 * The clock lane is LEFT IN LP so the panel DCS init that follows goes out in
 * low-power escape mode. There is NO second reset/reconfigure afterwards — the
 * caller just sends the panel program, then DSI_SetMode(video)+HS+Start. */
void mt6592_dsi_video_setup(void)
{
    DSI_PHY_clk_setting();      /* MIPITX PLL — done first (DSI_PHY_clk_switch) */
    DSI_PowerOn();              /* DSI_Init: assert DSI_EN */
    OUTREG32(&DSI_REG->DSI_INTEN, 0);
    OUTREG32(&DSI_REG->DSI_INTSTA, 0);
    DSI_TXRX_Control();
    DSI_PHY_TIMCONFIG();
    DSI_PS_Control();
    DSI_Config_VDO_Timing();
    DSI_Set_VM_CMD();
    DSI_EnableClk();            /* MASKREG(DSI_COM_CTRL, DSI_EN) */
}

/* Final video start (stock: DSI_SetMode(video) in dsi_init, then
 * DSI_clk_HS_mode(1)+DSI_Start in DSI_StartTransfer, after the DDP route). */
void mt6592_dsi_video_start(void)
{
    DSI_SetMode(DSI_BURST_VDO_MODE);
    DSI_clk_HS_mode(1);
    DSI_Start();
}

/* Read back key MIPITX-PLL + DSI-host registers so the live breadcrumb stream
 * can tell whether the block is actually clocked (writes landed) vs dead
 * (reads back 0x00000000 / 0xffffffff). out[] must hold 8 words. */
void mt6592_dsi_readback(uint32_t out[8])
{
    out[0] = INREG32(&DSI_PHY_REG->MIPITX_DSI_PLL_CON0); /* PLL_EN + txdiv */
    out[1] = INREG32(&DSI_PHY_REG->MIPITX_DSI_PLL_CON2); /* PCW */
    out[2] = INREG32(&DSI_PHY_REG->MIPITX_DSI_PLL_PWR);  /* PWR_ON/ISO/ACK */
    out[3] = INREG32(&DSI_REG->DSI_COM_CTRL);            /* DSI_EN/RESET */
    out[4] = INREG32(&DSI_REG->DSI_MODE_CTRL);           /* MODE */
    out[5] = INREG32(&DSI_REG->DSI_PSCTRL);              /* PS_SEL/PS_WC */
    out[6] = INREG32(&DSI_REG->DSI_TXRX_CTRL);           /* LANE_NUM */
    out[7] = INREG32(&DSI_REG->DSI_INTSTA);              /* BUSY etc. */
}

/* ── Generic MIPI LCD 30 initialization (for panels that are not nv3051f) ──
 * Minimal DCS sequence that works on a wide variety of 3.5" 640x480 / similar
 * MIPI DSI panels (Sitronix, Ilitek, JD, ST7701-class, etc). Uses only the
 * data lane in LP mode (the DSI host is left in the state after video_setup
 * which keeps the clock lane in LP for DCS).
 */
int mt6592_dsi_generic_lcd30_init(void)
{
    /* Some panels are sensitive to the order and need an explicit reset here
     * even if MMSYS already pulsed it. We do a SWRESET too. */
    (void)DSI_dcs_write_short(0x01, 0, 0);   /* SWRESET */
    mdelay(20);

    (void)DSI_dcs_write_short(0x11, 0, 0);   /* SLPOUT */
    mdelay(120);

    (void)DSI_dcs_write_short(0x3A, 1, 0x77); /* COLMOD 24bpp */
    mdelay(5);

    (void)DSI_dcs_write_short(0x36, 1, 0x00); /* MADCTL normal */
    mdelay(5);

    (void)DSI_dcs_write_short(0x29, 0, 0);    /* DISPON */
    mdelay(20);

    return 0;
}

/* Blast a white block directly on the data lane using RAMWR (0x2C).
 * This exercises the data lane with payload bytes (white pixels) after the
 * DCS header. Useful as a "is the data lane talking to the panel controller?"
 * test even before full video scanout is running. We send a modest number of
 * white pixels (one long packet) so it doesn't take forever in LP.
 */
int mt6592_dsi_blast_white_via_data_lane(uint32_t pixel_count)
{
    /* Build a long DCS packet: 0x2C + pixel_count*3 bytes of 0xFF (white RGB888) */
    const uint32_t max_pixels_per_pkt = 200u; /* keep packet reasonable */
    uint32_t n = pixel_count;
    if (n > max_pixels_per_pkt) n = max_pixels_per_pkt;

    uint8_t buf[3 + (200 * 3)];
    buf[0] = 0x2C; /* RAMWR */
    for (uint32_t i = 0; i < n; ++i) {
        buf[1 + i*3 + 0] = 0xFF;
        buf[1 + i*3 + 1] = 0xFF;
        buf[1 + i*3 + 2] = 0xFF;
    }
    return DSI_dcs_write_long(0x2C, &buf[1], n * 3u);
}
