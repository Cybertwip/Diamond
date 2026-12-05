/*
 * lcd_drv.c — MT6592 LCD / DDP display path (J36 Ultra)
 *
 * 1:1 surgical extraction from
 *   Reference/android/mediatek/platform/mt6592/kernel/drivers/video/lcd_drv.c
 *   (and supporting core clock/mtcmos). Freestanding, trimmed.
 * Cold APMIXED path is now gated by PRESERVE_USB so that the BROM VCOM
 * stays configured during live stage1 breadcrumbs (fixes "device not configured").
 */
#include "lcd_drv.h"
#include "dsi_drv.h"
#if MVII_J36_LK_JD9365
#include "../../device/j36-ultra/mvii-board/mt6592_disp_hw.h"
#else
#include "mt6592_disp_hw.h"
#endif

#include <stdint.h>

/* Fault-guard globals defined in mt6592_dram.c (resumed by the stage1.S data
 * abort handler) so a protected SPM read returns instead of hanging the bus. */
extern volatile uint32_t mt6592_stage1_abort_flag;
extern volatile uint32_t mt6592_stage1_abort_resume;

static int lcd_safe_read32(uint32_t addr, uint32_t *out) __attribute__((noinline));
static int lcd_safe_read32(uint32_t addr, uint32_t *out)
{
    uint32_t v = 0u;

    mt6592_stage1_abort_flag = 0u;
    mt6592_stage1_abort_resume = (uint32_t)(uintptr_t)&&faulted;
    __asm__ volatile("dsb sy\nisb" ::: "memory");

    v = mtk_read32(addr);

    __asm__ volatile("dsb sy\nisb" ::: "memory");
    mt6592_stage1_abort_resume = 0u;
    if (mt6592_stage1_abort_flag) goto faulted;

    if (out) *out = v;
    return 1;

faulted:
    mt6592_stage1_abort_resume = 0u;
    if (out) *out = 0xdab0da7au;
    return 0;
}

void mt6592_lcd_clean_fb(uintptr_t start, uintptr_t len)
{
    uintptr_t end = start + len;
    if (end < start) return;
    start &= ~(uintptr_t)31u;
    while (start < end) {
        /* DCCMVAC: clean each cache line by VA to PoC. Posted writeback — it
         * does NOT stall on the DRAM write buffer. The OVL reads from DRAM, so
         * the cleaned data reaches scanout without a dsb. (A dsb sy here would
         * hang the AXI bus when the DQS read-gate is untrained.) */
        __asm__ volatile("mcr p15, 0, %0, c7, c10, 1" : : "r"(start) : "memory");
        start += 32u;
    }
}

/* ── Display MTCMOS power domain ── */
static int mtk_mtcmos_disp_on(void)
{
    /* Ported from mt_spm_mtcmos.c spm_mtcmos_ctrl_disp(STA_POWER_ON). Without
     * this the DSI/MMSYS bus reads back zero even when APMIXED/TOPCKGEN are up.
     * The first SPM access is fault-guarded; if SPM is unreachable we skip and
     * rely on the preloader having left DISP powered. */
    uint32_t pwr_con;

    if (!lcd_safe_read32(MTK_SPM_BASE + MTK_SPM_DIS_PWR_CON, &pwr_con)) {
        return 0;
    }

    if ((pwr_con & (MTK_PWR_ON | MTK_PWR_ON_S)) == (MTK_PWR_ON | MTK_PWR_ON_S) &&
        (pwr_con & MTK_PWR_RST_B) && !(pwr_con & MTK_PWR_ISO) &&
        !(pwr_con & MTK_PWR_CLK_DIS)) {
        /* Already on: just make sure the AXI protection is clear. */
        mtk_update32(MTK_INFRACFG_AO_BASE + MTK_TOPAXI_PROT_EN, MTK_DISP_PROT_MASK, 0u);
        for (uint32_t timeout = 1000000u; mtk_read32(MTK_INFRACFG_AO_BASE + MTK_TOPAXI_PROT_STA1) & MTK_DISP_PROT_MASK;) {
            if (timeout-- == 0) return -1;
        }
        return 0;
    }

    /* Enable SPM register access (project code key + REG_CPU_CLR). */
    mtk_write32(MTK_SPM_BASE + MTK_SPM_POWERON_CONFIG_SET, (0xb16u << 16) | 1u);

    /* PWR_ON / PWR_ON_S */
    mtk_update32(MTK_SPM_BASE + MTK_SPM_DIS_PWR_CON, 0u, MTK_PWR_ON | MTK_PWR_ON_S);
    for (uint32_t timeout = 1000000u;
         !(mtk_read32(MTK_SPM_BASE + MTK_SPM_PWR_STATUS) & MTK_DIS_PWR_STA_MASK) ||
         !(mtk_read32(MTK_SPM_BASE + MTK_SPM_PWR_STATUS_S) & MTK_DIS_PWR_STA_MASK);) {
        if (timeout-- == 0) return -1;
    }

    /* Release CLK_DIS, ISO, assert RST_B, release SRAM_PDN. */
    mtk_update32(MTK_SPM_BASE + MTK_SPM_DIS_PWR_CON, MTK_PWR_CLK_DIS, 0u);
    mtk_update32(MTK_SPM_BASE + MTK_SPM_DIS_PWR_CON, MTK_PWR_ISO, 0u);
    mtk_update32(MTK_SPM_BASE + MTK_SPM_DIS_PWR_CON, 0u, MTK_PWR_RST_B);
    mtk_update32(MTK_SPM_BASE + MTK_SPM_DIS_PWR_CON, MTK_SRAM_PDN, 0u);

    /* Clear TOPAXI protection so display masters can reach the bus. */
    mtk_update32(MTK_INFRACFG_AO_BASE + MTK_TOPAXI_PROT_EN, MTK_DISP_PROT_MASK, 0u);
    for (uint32_t timeout = 1000000u; mtk_read32(MTK_INFRACFG_AO_BASE + MTK_TOPAXI_PROT_STA1) & MTK_DISP_PROT_MASK;) {
        if (timeout-- == 0) return -1;
    }
    return 0;
}

static void mtk_clkmgr_disp_on(void)
{
    /* Enable INFRA clocks feeding the display/SMI/M4U fabric and ungate every
     * DISP0/DISP1 clock gate (mt_clkmgr.c enable_clock for MT_CG_DISP*).
     *
     * For PRESERVE_USB (live VCOM) we deliberately avoid a full 0xffffffff
     * INFRA_PDN_CLR because the BROM USB session may rely on specific infra
     * clock states left by the download mode; only touch MMSYS (display) CGs
     * which are the ones the 1:1 android disp bring-up actually needs. */
#if MVII_MT6592_PRESERVE_USB
    /* Targeted: only the MMSYS display fabric. Full INFRA left alone. */
    mtk_write32(MTK_MMSYS_BASE + MTK_MMSYS_CG_CLR0, 0x001fffffu);
    mtk_write32(MTK_MMSYS_BASE + MTK_MMSYS_CG_CLR1, 0x0000000fu);
#else
    mtk_write32(MTK_INFRACFG_AO_BASE + MTK_INFRA_PDN_CLR, 0xffffffffu);
    mtk_write32(MTK_MMSYS_BASE + MTK_MMSYS_CG_CLR0, 0x001fffffu);
    mtk_write32(MTK_MMSYS_BASE + MTK_MMSYS_CG_CLR1, 0x0000000fu);
#endif
}

/* Safe TOPCKGEN mux for MIPI_26M ref. Called both from cold apmixed and from
 * the PRESERVE_USB / WARM paths (no UNIVPLL power cycle). */
static void mtk_topckgen_enable_mipi_ref(void)
{
    /* The MIPITX D-PHY is fed by MIPI_26M from TOPCKGEN: select CLK26M and
     * enable the gate bits (preserve every other bit). */
    mtk_update32(MTK_TOPCKGEN_BASE + MTK_CLK_CFG_1, 0x00000107u, 0x00000100u);
    mtk_update32(MTK_TOPCKGEN_BASE + MTK_CLK_CFG_8, 0x01010300u, 0x01010300u);
    mtk_delay(1000u);
}

#if !MVII_MT6592_WARM_LK && !MVII_MT6592_PRESERVE_USB
static void mtk_apmixed_enable_mipi_ref(void)
{
    /* Cold-boot UNIVPLL bring-up for the MIPITX HS byte-clock reference. Values
     * from the MT6592 preloader (drivers/pll.c). Skipped for PRESERVE_USB live
     * VCOM (and WARM LK) to avoid disturbing the USB phy clock. */
    uint32_t v;

    mtk_write32(MTK_APMIXED_BASE + MTK_AP_PLL_CON3, 0x00780000u);

    v = mtk_read32(MTK_APMIXED_BASE + MTK_UNIVPLL_PWR_CON0);
    mtk_write32(MTK_APMIXED_BASE + MTK_UNIVPLL_PWR_CON0, v | 0x1u);
    mtk_delay_ms(1u);
    v = mtk_read32(MTK_APMIXED_BASE + MTK_UNIVPLL_PWR_CON0);
    mtk_write32(MTK_APMIXED_BASE + MTK_UNIVPLL_PWR_CON0, v & ~0x2u);

    mtk_write32(MTK_APMIXED_BASE + MTK_UNIVPLL_CON1, 0x800c0000u);

    v = mtk_read32(MTK_APMIXED_BASE + MTK_UNIVPLL_CON0);
    mtk_write32(MTK_APMIXED_BASE + MTK_UNIVPLL_CON0, v | 0x1u);
    mtk_delay_ms(1u);

    v = mtk_read32(MTK_APMIXED_BASE + MTK_UNIVPLL_CON0);
    mtk_write32(MTK_APMIXED_BASE + MTK_UNIVPLL_CON0, v | 0x01000000u);

    v = mtk_read32(MTK_APMIXED_BASE + MTK_AP_PLL_CON1);
    mtk_write32(MTK_APMIXED_BASE + MTK_AP_PLL_CON1, v & 0xffccfdccu);
    v = mtk_read32(MTK_APMIXED_BASE + MTK_AP_PLL_CON2);
    mtk_write32(MTK_APMIXED_BASE + MTK_AP_PLL_CON2, v & 0xfffffffcu);
    mtk_write32(MTK_APMIXED_BASE + MTK_AP_PLL_CON0, 0x00000133u);
    mtk_delay_ms(1u);

    mtk_topckgen_enable_mipi_ref();

    mtk_write32(MTK_PERICFG_BASE + MTK_PERI_PDN0_CLR, 0x000fffffu);
    mtk_delay(1000u);
}
#endif /* !WARM && !PRESERVE */

int mt6592_lcd_clocks_on(void)
{
    if (mtk_mtcmos_disp_on() != 0) return -1;   /* power up SYS_DIS before touching clocks */
    mtk_clkmgr_disp_on();   /* INFRA + DISP_CG gates */

    /* Ensure every DSI/MMSYS clock gate is open before the MIPI reference PLL
     * and any MIPITX/DSI PHY register access. Use targeted mask when preserving
     * USB VCOM so we don't touch unrelated fabric clocks. */
#if MVII_MT6592_PRESERVE_USB
    mtk_write32(MTK_MMSYS_BASE + MTK_MMSYS_CG_CLR0, 0x001fffffu);
    mtk_write32(MTK_MMSYS_BASE + MTK_MMSYS_CG_CLR1, 0x0000000fu);
#else
    mtk_write32(MTK_MMSYS_BASE + MTK_MMSYS_CG_CLR0, 0xffffffffu);
    mtk_write32(MTK_MMSYS_BASE + MTK_MMSYS_CG_CLR1, 0xffffffffu);
#endif

#if !MVII_MT6592_WARM_LK && !MVII_MT6592_PRESERVE_USB
    mtk_apmixed_enable_mipi_ref();   /* cold full PLL; skipped to keep USB VCOM live */
#else
    mtk_topckgen_enable_mipi_ref();  /* just mux, preserve USB ref clock */
#endif
    /* Do NOT clear CLK_CFG_1[2:0] here: the MIPI_26M source is already
     * selected; re-gating it would kill the DSI HS byte clock. */
    mtk_write32(MTK_MMSYS_BASE + MTK_MMSYS_LCM_RST_B, 0u);
    mtk_delay(100000u);
    mtk_write32(MTK_MMSYS_BASE + MTK_MMSYS_LCM_RST_B, 1u);
    mtk_delay(200000u);
    return 0;
}

/* J36 cold panel setup uses the DDP route from the commit recorded in
 * device/j36-ultra/mvii-board/PROVENANCE.txt. The local board header supplies
 * the register definitions; the alternate profile retains its old path. */
#if MVII_J36_LK_JD9365
static void mtk_color_bypass(void)
{
    mtk_write32(MTK_COLOR_BASE + 0x0400u, 0x2000323cu);
    mtk_write32(MTK_COLOR_BASE + 0x0f00u, 0x00000001u);
    mtk_write32(MTK_COLOR_BASE + 0x0f50u, DISP_WIDTH);
    mtk_write32(MTK_COLOR_BASE + 0x0f54u, DISP_HEIGHT);
}

static void mtk_bls_video_bypass(void)
{

    mtk_write32(MTK_BLS_BASE + 0x00a0u, 0u);
    mtk_write32(MTK_BLS_BASE + 0x00a8u, (uint32_t)DISP_HEIGHT << 16);
    mtk_write32(MTK_BLS_BASE + MTK_BLS_EN, 0x00010000u);
    mtk_write32(MTK_BLS_BASE + MTK_BLS_DEBUG, 0u);
}

static void mtk_ddp_lk_video_route(void)
{

    mtk_write32(MTK_MUTEX_BASE + MTK_MUTEX0_MOD, MTK_MUTEX_MOD_DSI_VDO);
    mtk_write32(MTK_MUTEX_BASE + MTK_MUTEX0_SOF, 1u);
    mtk_write32(MTK_MUTEX_BASE + MTK_MUTEX_INTSTA, MTK_MUTEX_INT_MUTEX0 | MTK_MUTEX_INT_TO0);
    mtk_write32(MTK_MUTEX_BASE + MTK_MUTEX_INTEN, 0x0000ffffu);
    mtk_write32(MTK_MUTEX_BASE + MTK_MUTEX0_EN, 1u);
    mtk_write32(MTK_MMSYS_BASE + MTK_MMSYS_OVL0_MOUT_EN, 0x00000001u);
    mtk_write32(MTK_MMSYS_BASE + MTK_MMSYS_DISP_OUT_SEL, 0x00000000u);
}

static void mtk_ovl_stop_lk(void)
{
    mtk_write32(MTK_OVL0_BASE + MTK_OVL_INTEN, 0u);
    mtk_write32(MTK_OVL0_BASE + MTK_OVL_EN, 0u);
    mtk_write32(MTK_OVL0_BASE + MTK_OVL_INTSTA, 0u);
}

static void mtk_ovl_roi_lk(uint32_t width, uint32_t height, uint32_t bg_color)
{
    mtk_write32(MTK_OVL0_BASE + MTK_OVL_ROI_SIZE, (height << 16) | width);
    mtk_write32(MTK_OVL0_BASE + MTK_OVL_ROI_BGCLR, bg_color);
}

static uint32_t mtk_ovl_layer_reg(uint32_t layer, uint32_t l0_reg)
{
    return l0_reg + layer * 0x20u;
}

static void mtk_ovl_layer_enable_lk(uint32_t layer, uint32_t enable)
{
    uint32_t bit = 1u << (layer & 3u);
    uint32_t src = mtk_read32(MTK_OVL0_BASE + MTK_OVL_SRC_CON);
    src = enable ? (src | bit) : (src & ~bit);
    mtk_write32(MTK_OVL0_BASE + MTK_OVL_SRC_CON, src);
}

static void mtk_ovl_layers_disable_all_lk(void)
{
    mtk_write32(MTK_OVL0_BASE + MTK_OVL_SRC_CON, 0u);
    mtk_write32(MTK_OVL0_BASE + MTK_OVL_RDMA0_CTRL, 0u);
    mtk_write32(MTK_OVL0_BASE + MTK_OVL_RDMA1_CTRL, 0u);
    mtk_write32(MTK_OVL0_BASE + MTK_OVL_RDMA2_CTRL, 0u);
    mtk_write32(MTK_OVL0_BASE + MTK_OVL_RDMA3_CTRL, 0u);
}

static void mtk_ovl_layer_config_lk(uint32_t layer, uint32_t fb_addr,
                                    uint32_t width, uint32_t height,
                                    uint32_t pitch, uint32_t fmt)
{
    uint32_t con;
    uint32_t con_reg;
    uint32_t pitch_reg;

    layer &= 3u;
    con_reg = mtk_ovl_layer_reg(layer, MTK_OVL_L0_CON);
    pitch_reg = mtk_ovl_layer_reg(layer, MTK_OVL_L0_PITCH);

    mtk_write32(MTK_OVL0_BASE + mtk_ovl_layer_reg(layer, MTK_OVL_L0_SRC_SIZE),
                (height << 16) | width);

    mtk_write32(MTK_OVL0_BASE + MTK_OVL_RDMA0_CTRL + layer * 0x20u, 1u);
    mtk_write32(MTK_OVL0_BASE + mtk_ovl_layer_reg(layer, MTK_OVL_L0_OFFSET), 0u);

    con = mtk_read32(MTK_OVL0_BASE + con_reg);
    con &= 0x8fff0e00u;
    con |= (fmt & 0x0fu) << 12;
    con |= 0xffu;
    mtk_write32(MTK_OVL0_BASE + con_reg, con);

    mtk_write32(MTK_OVL0_BASE + pitch_reg,
                (pitch & 0xffffu) | (mtk_read32(MTK_OVL0_BASE + pitch_reg) & 0xffff0000u));
    mtk_write32(MTK_OVL0_BASE + mtk_ovl_layer_reg(layer, MTK_OVL_L0_SRCKEY), 0u);
    mtk_write32(MTK_OVL0_BASE + mtk_ovl_layer_reg(layer, MTK_OVL_L0_ADDR), fb_addr);
}

static void mtk_ovl_start_lk(void)
{
    mtk_write32(MTK_OVL0_BASE + MTK_OVL_INTEN, 0x0fu);
    mtk_write32(MTK_OVL0_BASE + MTK_OVL_EN, 1u);
}

static void mtk_rdma_stop_lk(void)
{
    mtk_update32(MTK_RDMA0_BASE + MTK_RDMA_GLOBAL_CON, 0x00000001u, 0u);
    mtk_write32(MTK_RDMA0_BASE + MTK_RDMA_INT_ENABLE, 0u);
    mtk_write32(MTK_RDMA0_BASE + MTK_RDMA_INT_STATUS, 0u);
}

static void mtk_rdma_reset_lk(void)
{
    mtk_update32(MTK_RDMA0_BASE + MTK_RDMA_GLOBAL_CON, 0u, 0x00000010u);
    for (uint32_t i = 0; i < 0x2711u; ++i) {
        if ((mtk_read32(MTK_RDMA0_BASE + MTK_RDMA_GLOBAL_CON) & 0x00000700u) != 0x00000100u) {
            break;
        }
    }
    mtk_update32(MTK_RDMA0_BASE + MTK_RDMA_GLOBAL_CON, 0x00000010u, 0u);
}

static void mtk_rdma_config_direct_lk(uint32_t format, uint32_t width,
                                      uint32_t height, uint32_t pitch)
{
    uint32_t size0 = mtk_read32(MTK_RDMA0_BASE + MTK_RDMA_SIZE_CON_0);
    uint32_t size1 = mtk_read32(MTK_RDMA0_BASE + MTK_RDMA_SIZE_CON_1);

    mtk_update32(MTK_RDMA0_BASE + MTK_RDMA_GLOBAL_CON, 0x00000002u, 0u);
    mtk_update32(MTK_RDMA0_BASE + MTK_RDMA_MEM_CON, 0x000001f0u, (format & 0x1fu) << 4);
    mtk_write32(MTK_RDMA0_BASE + MTK_RDMA_MEM_START, 0u);
    mtk_write32(MTK_RDMA0_BASE + MTK_RDMA_MEM_SRC_PITCH, pitch);

    size0 &= 0x1ffff000u;
    size0 |= width & 0x00000fffu;
    size1 &= 0xfff00000u;
    size1 |= height & 0x000fffffu;
    mtk_write32(MTK_RDMA0_BASE + MTK_RDMA_SIZE_CON_0, size0);
    mtk_write32(MTK_RDMA0_BASE + MTK_RDMA_SIZE_CON_1, size1);
}

static void mtk_rdma_start_lk(void)
{
    mtk_write32(MTK_RDMA0_BASE + MTK_RDMA_INT_ENABLE, 0x3fu);
    mtk_update32(MTK_RDMA0_BASE + MTK_RDMA_GLOBAL_CON, 0u, MTK_RDMA_ENGINE_EN);
}

static void mtk_ddp_commit_lk(void)
{

    mtk_write32(MTK_MUTEX_BASE + MTK_MUTEX0_EN, 1u);
    mtk_write32(MTK_MUTEX_BASE + MTK_MUTEX0, 1u);
    for (uint32_t i = 0; i < 0x2711u; ++i) {
        if (mtk_read32(MTK_MUTEX_BASE + MTK_MUTEX0) & MTK_MUTEX_ACQUIRED) break;
        mtk_delay(64u);
    }
    __asm__ volatile("dsb sy" ::: "memory");
    mtk_write32(MTK_MUTEX_BASE + MTK_MUTEX0, 0u);
}

static int mt6592_lcd_scanout_layer_config(uint32_t layer, uint32_t fb_addr,
                                           uint32_t layer_width, uint32_t layer_height,
                                           uint32_t layer_pitch, uint32_t ovl_format,
                                           uint32_t rdma_format, uint32_t bg_color,
                                           uint32_t enable_layer)
{

    if (layer_width == 0u || layer_width > DISP_WIDTH) layer_width = DISP_WIDTH;
    if (layer_height == 0u || layer_height > DISP_HEIGHT) layer_height = DISP_HEIGHT;
    if (layer_pitch == 0u) layer_pitch = DISP_PITCH;


    mt6592_dsi_video_start();

    mtk_ddp_lk_video_route();
    mtk_ovl_stop_lk();
    mtk_ovl_roi_lk(DISP_WIDTH, DISP_HEIGHT, bg_color ? bg_color : 0xff000000u);

    mtk_ovl_layers_disable_all_lk();
    if (enable_layer) {
        mtk_ovl_layer_config_lk(layer, fb_addr, layer_width, layer_height, layer_pitch, ovl_format);
        mtk_ovl_layer_enable_lk(layer, 1u);
    }
    mtk_ovl_start_lk();

    mtk_color_bypass();
    mtk_bls_video_bypass();


    mtk_rdma_stop_lk();
    mtk_rdma_reset_lk();
    mtk_rdma_config_direct_lk(rdma_format, DISP_WIDTH, DISP_HEIGHT, layer_pitch);
    mtk_rdma_start_lk();

    mtk_ddp_commit_lk();


    mt6592_dsi_video_kick();

    return 0;
}


int mt6592_lcd_scanout(uint32_t fb_addr, uint32_t solid_color)
{
    return mt6592_lcd_scanout_layer_config(2u, fb_addr, DISP_WIDTH, DISP_HEIGHT,
        DISP_PITCH, MTK_OVL_INPUT_ARGB8888, MTK_RDMA_INPUT_RGB888,
        solid_color ? solid_color : 0xff000000u, !solid_color);
}
#else
/* ── DDP route ── */
static int mtk_ddp_mutex_take(void)
{
    mtk_write32(MTK_MUTEX_BASE + MTK_MUTEX0, 0u);
    mtk_write32(MTK_MUTEX_BASE + MTK_MUTEX0_EN, 0u);
    mtk_write32(MTK_MUTEX_BASE + MTK_MUTEX0_RST, 1u);
    mtk_delay(100u);
    mtk_write32(MTK_MUTEX_BASE + MTK_MUTEX0_RST, 0u);
    mtk_write32(MTK_MUTEX_BASE + MTK_MUTEX0_MOD, MTK_MUTEX_MOD_DSI_VDO);
    mtk_write32(MTK_MUTEX_BASE + MTK_MUTEX0_SOF, 1u);
    mtk_write32(MTK_MUTEX_BASE + MTK_MUTEX_INTSTA, MTK_MUTEX_INT_MUTEX0 | MTK_MUTEX_INT_TO0);
    mtk_write32(MTK_MUTEX_BASE + MTK_MUTEX_INTEN, MTK_MUTEX_INTEN0);
    __asm__ volatile("dsb sy\nisb" ::: "memory");

    mtk_write32(MTK_MUTEX_BASE + MTK_MUTEX0_EN, 1u);
    mtk_write32(MTK_MUTEX_BASE + MTK_MUTEX0, 1u);
    for (uint32_t i = 0; i < 20000u; ++i) {
        if ((mtk_read32(MTK_MUTEX_BASE + MTK_MUTEX0) & MTK_MUTEX_ACQUIRED) == MTK_MUTEX_ACQUIRED) return 0;
        mtk_delay(64u);
    }
    return -1;
}

static void mtk_color_bypass(void)
{
    mtk_write32(MTK_COLOR_BASE + 0x0f50u, DISP_WIDTH);
    mtk_write32(MTK_COLOR_BASE + 0x0f54u, DISP_HEIGHT);
    mtk_write32(MTK_COLOR_BASE + 0x0400u, 0x2000323cu);
    mtk_write32(MTK_COLOR_BASE + 0x0f00u, 0x00000001u);
}

#if !MVII_J36_LK_JD9365
static void mtk_bls_video_bypass(void)
{
    mtk_write32(MTK_BLS_BASE + 0x0004u, 1u);
    mtk_delay(100u);
    mtk_write32(MTK_BLS_BASE + 0x0004u, 0u);
    mtk_write32(MTK_BLS_BASE + 0x0018u, (DISP_HEIGHT << 16) | DISP_WIDTH);
    mtk_write32(MTK_BLS_BASE + 0x0020u, 0x00010001u);
    mtk_write32(MTK_BLS_BASE + 0x0030u, 0x00000001u);
    mtk_write32(MTK_BLS_BASE + 0x0034u, 0x3fffffffu);
    mtk_write32(MTK_BLS_BASE + 0x00a0u, 0x800003ffu);
    mtk_write32(MTK_BLS_BASE + 0x0008u, 0x0000001fu);
    mtk_write32(MTK_BLS_BASE + 0x0000u, 0x00010001u);
}
#endif

int mt6592_lcd_scanout(uint32_t fb_addr, uint32_t solid_color)
{
    /* The DSI host + MIPITX PLL are already configured (mt6592_dsi_video_setup)
     * and the panel program has been sent in LP. This routine only builds the
     * DDP pixel path (OVL -> RDMA -> COLOR/BLS -> DSI), commits the mutex, then
     * fires the final video start, matching dsi_config_ddp + DSI_StartTransfer. */

    /* KitKat DDP route: OVL layer0 -> RDMA direct-link -> COLOR/BLS -> DSI. */
    mtk_write32(MTK_MMSYS_BASE + MTK_MMSYS_OVL0_MOUT_EN, 0x00000001u);
    mtk_write32(MTK_MMSYS_BASE + MTK_MMSYS_DISP_OUT_SEL, 0x00000000u);
    mtk_write32(MTK_MUTEX_BASE + MTK_MUTEX0_MOD, MTK_MUTEX_MOD_DSI_VDO);
    mtk_write32(MTK_MUTEX_BASE + MTK_MUTEX0_SOF, 1u);
    mtk_write32(MTK_MUTEX_BASE + MTK_MUTEX_INTSTA, MTK_MUTEX_INT_MUTEX0 | MTK_MUTEX_INT_TO0);
    mtk_write32(MTK_MUTEX_BASE + MTK_MUTEX_INTEN, MTK_MUTEX_INTEN0);
    mtk_write32(MTK_MUTEX_BASE + MTK_MUTEX0_EN, 1u);

    mtk_write32(MTK_OVL0_BASE + MTK_OVL_INTEN, 0u);
    mtk_write32(MTK_OVL0_BASE + MTK_OVL_EN, 0u);
    mtk_write32(MTK_OVL0_BASE + MTK_OVL_INTSTA, 0u);
    mtk_write32(MTK_OVL0_BASE + MTK_OVL_RST, 1u);
    mtk_delay(1000u);
    mtk_write32(MTK_OVL0_BASE + MTK_OVL_RST, 0u);
    mtk_write32(MTK_OVL0_BASE + MTK_OVL_ROI_SIZE, (DISP_HEIGHT << 16) | DISP_WIDTH);
    /* ROI background fills wherever no layer covers it. In solid-colour mode
     * we do not configure or enable any layer so no DRAM read can occur. */
    mtk_write32(MTK_OVL0_BASE + MTK_OVL_ROI_BGCLR, solid_color ? solid_color : 0xff000000u);
    mtk_write32(MTK_OVL0_BASE + MTK_OVL_DATAPATH_CON, 0u);
    if (!solid_color) {
        mtk_write32(MTK_OVL0_BASE + MTK_OVL_SRC_CON, 0u);
        mtk_write32(MTK_OVL0_BASE + MTK_OVL_RDMA0_CTRL, 1u);
        mtk_write32(MTK_OVL0_BASE + MTK_OVL_L0_CON,
                    (MTK_OVL_INPUT_ARGB8888 << 12) | (1u << 8) | 0xffu);
        mtk_write32(MTK_OVL0_BASE + MTK_OVL_L0_SRC_SIZE, (DISP_HEIGHT << 16) | DISP_WIDTH);
        mtk_write32(MTK_OVL0_BASE + MTK_OVL_L0_OFFSET, 0u);
        mtk_write32(MTK_OVL0_BASE + MTK_OVL_L0_ADDR, fb_addr);
        mtk_write32(MTK_OVL0_BASE + MTK_OVL_L0_PITCH, DISP_PITCH);
        mtk_write32(MTK_OVL0_BASE + MTK_OVL_L0_SRCKEY, 0u);
        mtk_write32(MTK_OVL0_BASE + MTK_OVL_SRC_CON, 1u);
    } else {
        mtk_write32(MTK_OVL0_BASE + MTK_OVL_SRC_CON, 0u);
    }
    mtk_write32(MTK_OVL0_BASE + MTK_OVL_INTEN, 0x0fu);
    mtk_write32(MTK_OVL0_BASE + MTK_OVL_EN, 1u);

    mtk_color_bypass();
#if !MVII_J36_LK_JD9365
    mtk_bls_video_bypass();
#endif

    if (!solid_color) {
        /* RDMA direct-link forwards OVL output without its own memory fetch.
         * The OVL layer reads the framebuffer, as in Microsoft stage1. */
        mtk_write32(MTK_RDMA0_BASE + MTK_RDMA_GLOBAL_CON, 0u);
        mtk_write32(MTK_RDMA0_BASE + MTK_RDMA_INT_ENABLE, 0u);
        mtk_write32(MTK_RDMA0_BASE + MTK_RDMA_INT_STATUS, 0u);
        mtk_write32(MTK_RDMA0_BASE + MTK_RDMA_MEM_CON, MTK_RDMA_INPUT_ARGB << 4);
        mtk_write32(MTK_RDMA0_BASE + MTK_RDMA_SIZE_CON_0, DISP_WIDTH);
        mtk_write32(MTK_RDMA0_BASE + MTK_RDMA_SIZE_CON_1, DISP_HEIGHT);
#if MVII_J36_LK_JD9365
        /* Match the stock J36 Ultra direct-link FIFO and SMI thresholds. */
        mtk_write32(MTK_RDMA0_BASE + MTK_RDMA_MEM_GMC_0, 0x20402040u);
        mtk_write32(MTK_RDMA0_BASE + MTK_RDMA_FIFO_CON, 0x81000010u);
#endif
        mtk_write32(MTK_RDMA0_BASE + MTK_RDMA_INT_ENABLE, 0x3fu);
        mtk_write32(MTK_RDMA0_BASE + MTK_RDMA_GLOBAL_CON,
                    (MTK_RDMA_MODE_DIRECT << 1) | MTK_RDMA_ENGINE_EN);
    }

    /* Commit the DDP route, then arm HS + toggle DSI_START (DSI_StartTransfer).
     * In DSI VIDEO mode the mutex free-runs on each SOF; the 'acquired' poll is
     * advisory (per the MT6592 kernel ddp_path), so leave the mutex enabled and
     * report success even if the poll did not complete. */
#if MVII_J36_LK_JD9365
    /* Video SOF must be available before waiting for mutex acquisition. */
    mt6592_dsi_video_start();
    (void)mtk_ddp_mutex_take();
    mt6592_dsi_video_kick();
#else
    (void)mtk_ddp_mutex_take();
    mt6592_dsi_video_start();   /* DSI_SetMode(video) + clk_HS + DSI_Start */
#endif
    return 0;
}

#endif
