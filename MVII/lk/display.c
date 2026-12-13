#include <stdint.h>
#include "mt6592_pwrap.h"
#include "backlight.h"
#include "lcd_drv.h"
#include "dsi_drv.h"
#include "mt6592_uart.h"
#if MVII_J36_LK_JD9365
#include "../../device/j36-ultra/mvii-board/mt6592_disp_hw.h"
#else
#include "mt6592_disp_hw.h"
#endif
#if MVII_J36_LK_JD9365
#include "../../device/j36-ultra/mvii-board/panel_bringup.h"
#endif

volatile uint32_t mt6592_stage1_abort_flag;
volatile uint32_t mt6592_stage1_abort_resume;

#if MVII_LK_DISPLAY_TEST
/* Stage1 inherits the preloader UART. Keep this test independent of UART MMIO. */
#define mt6592_uart_puts(text) ((void)0)
#define mt6592_uart_put_hex32(value) ((void)0)
#endif

#if MVII_J36_LK_JD9365
static void panel_gpio_output(uint32_t pin, uint32_t level) {
    mtk_gpio_write(pin, level);
    mtk_gpio_set_mode(pin, 0u);
    mtk_gpio_dir_output(pin);
}

static uint32_t lk_panel_power_on(void) {
    /* Board reset, PMIC and enable sequence from generate_dts.py. */
    panel_gpio_output(MT6592_PANEL_GPIO_RESET, 0u);
    mtk_delay_ms(10u);
    mtk_gpio_write(MT6592_PANEL_GPIO_RESET, 1u);
    mtk_delay_ms(10u);
    uint32_t rails = mt6592_j36_panel_rails_off();
    mtk_delay_ms(10u);
    rails |= mt6592_j36_panel_rails_on() << 4;
    mtk_delay_ms(10u);
    panel_gpio_output(MT6592_PANEL_GPIO_PWR0, 1u);
    mtk_delay_ms(10u);
    mtk_gpio_write(MT6592_PANEL_GPIO_PWR0, 0u);
    mtk_delay_ms(150u);
    mtk_gpio_write(MT6592_PANEL_GPIO_PWR0, 1u);
    mtk_delay_ms(100u);
    panel_gpio_output(MT6592_PANEL_GPIO_PWR1, 1u);
    return rails;
}

#endif

int lk_display(uint32_t fb, uint32_t brightness) {
    mt6592_uart_puts("Diamond LK: PMIC\n");
    /* Match MVIILoaderLK's warm-entry sequence. An already initialized
     * preloader may leave rails usable even when a diagnostic probe fails. */
    if (mt6592_pwrap_init() != 0)
        mt6592_uart_puts("Diamond LK: PMIC init failed\n");
    /* Microsoft MVIILoaderLK enables LCD rails before display clocks. */
#if !MVII_J36_LK_JD9365
    uint32_t rails = mt6592_backlight_power_rails();
#endif
    mt6592_uart_puts("Diamond LK: display clocks\n");
    if (mt6592_lcd_clocks_on() != 0) {
        mt6592_uart_puts("Diamond LK: display clock init failed\n");
        return -3;
    }
#if MVII_J36_LK_JD9365
    mt6592_uart_puts("Diamond LK: JD9365 power and reset\n");
    uint32_t rails = lk_panel_power_on();
#else
    /* Microsoft stage1_lcm_reset() is a no-op in its default LK build.
     * Do not apply GPIOs from a different panel profile. */
    mt6592_uart_puts("Diamond LK: Microsoft NV3051F three-lane profile\n");
#endif
    if (rails != 0) {
        mt6592_uart_puts("Diamond LK: panel rail failure mask ");
        mt6592_uart_put_hex32(rails);
        mt6592_uart_puts("\n");
    }
    mt6592_uart_puts("Diamond LK: DSI setup\n");
    mt6592_dsi_video_setup();
#if !MVII_J36_LK_JD9365
    mt6592_backlight_on(brightness);
#endif
    mt6592_uart_puts("Diamond LK: panel init\n");
    if (mt6592_dsi_panel_init() != 0) return -4;
#if MVII_J36_LK_JD9365
    mt6592_uart_puts("Diamond LK: DSI busy samples ");
    mt6592_uart_put_hex32(mt6592_dsi_busy_stalls());
    mt6592_uart_puts("\n");
#else
    /* Explicit DISPON follows the NV3051F program in Microsoft stage1. */
    // Original stage1 continues after the extra DISPON command.
    if (DSI_dcs_write_short(DSI_DCS_DISPON, 0, 0) != 0)
        mt6592_uart_puts("Diamond LK: extra DISPON failed\n");
#endif
#if MVII_J36_LK_JD9365 && MVII_LK_DISPLAY_TEST
    /* Prove the DSI and display route without a framebuffer memory fetch. */
    if (mt6592_lcd_scanout(0u, 0xffffffffu) != 0) return -5;
#else
#if MVII_LK_DISPLAY_TEST
    volatile uint32_t *pixels = (volatile uint32_t *)(uintptr_t)fb;
    for (uint32_t i = 0; i < 640u * 480u; ++i)
        pixels[i] = 0xffffffffu;
#endif
    /* Rust has already rendered the diamond into the framebuffer. */
    mt6592_lcd_clean_fb(fb, 640u * 480u * 4u);
    /* Microsoft stage1 deliberately uses posted framebuffer cache cleans. */
    mt6592_uart_puts("Diamond LK: scanout\n");
    if (mt6592_lcd_scanout(fb, 0) != 0) return -5;
#endif
    mt6592_backlight_on(brightness);
#if defined(MVII_LK_DISPLAY_TRACE)
#if MVII_J36_LK_JD9365
    uint32_t regs[12];
#else
    uint32_t regs[8];
#endif
    mt6592_dsi_readback(regs);
    mt6592_uart_puts("Diamond LK: DSI readback");
    for (uint32_t i = 0; i < sizeof(regs) / sizeof(regs[0]); ++i) {
        mt6592_uart_puts(" ");
        mt6592_uart_put_hex32(regs[i]);
    }
    mt6592_uart_puts("\n");
    /* Observe fresh RDMA frame-end events after the display is armed. */
    uint32_t frames = 0;
    mtk_write32(MTK_RDMA0_BASE + MTK_RDMA_INT_STATUS, 0u);
    for (uint32_t i = 0; i < 250u && frames < 2u; ++i) {
        if (mtk_read32(MTK_RDMA0_BASE + MTK_RDMA_INT_STATUS) & (1u << 2)) {
            ++frames;
            mtk_write32(MTK_RDMA0_BASE + MTK_RDMA_INT_STATUS, 0u);
        }
        mtk_delay_ms(1u);
    }
    mt6592_uart_puts(frames == 2u ? "Diamond LK: RDMA frames active\n" :
                    "Diamond LK: RDMA frame timeout\n");
    mt6592_uart_puts("Diamond LK: OVL SRC / RDMA GLOBAL / RDMA MEM\n");
    mt6592_uart_put_hex32(mtk_read32(MTK_OVL0_BASE + MTK_OVL_SRC_CON));
    mt6592_uart_puts(" ");
    mt6592_uart_put_hex32(mtk_read32(MTK_RDMA0_BASE + MTK_RDMA_GLOBAL_CON));
    mt6592_uart_puts(" ");
    mt6592_uart_put_hex32(mtk_read32(MTK_RDMA0_BASE + MTK_RDMA_MEM_CON));
    mt6592_uart_puts("\n");
    mtk_delay_ms(500u);
#endif
    return 0;
}

void lk_display_refresh(uint32_t fb, uint32_t bytes) {
    mt6592_lcd_clean_fb(fb, bytes);
}
