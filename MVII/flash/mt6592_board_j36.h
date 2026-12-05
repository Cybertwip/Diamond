#ifndef MT6592_BOARD_J36_H
#define MT6592_BOARD_J36_H

/*
 * J36 Ultra board facts from Hardware/Virtua/KiCad:
 *   - sheet_12_lcd_ctp: CON901 main LCM connector, U902 GT913 touch.
 *   - sheet_04_swchr_backlight_driver: U901 TPS61161 backlight driver.
 *   - sheet_02_mt6592_baseband: MT6592 DSI TX and LCD sideband balls.
 *   - MT6592 DCT pinmux: GPIO90 mode 1 is DISP_PWM; GPIO157 mode 1 is TDP0.
 *
 * The handheld shell is a J36 Ultra / R36 Ultra clone. The panel observed on
 * the target is HL-PGDM035HD-C-V2, a 3.5-inch R35S/R36S/R36 Ultra-class
 * 640x480 MIPI replacement panel. Keep the DSI lane count from this MT6592
 * board wiring until the exact panel init table is recovered.
 * The original stock-phone LK metadata still mentions LP050APKP163A /
 * HS052NH_02E, which belongs to the donor Android image rather than this shell.
 */
enum {
    MT6592_J36_PANEL_WIDTH = 640u,
    MT6592_J36_PANEL_HEIGHT = 480u,
    /*
     * R36S/R36 Ultra panel-family timing from the ArkOS Panel 4 V22 DTS
     * (elida,kd35t133 / simple-panel-dsi), adapted to this board's 3-lane
     * MT6592 wiring. The old VGA-ish 25 MHz timing brought the panel up but
     * left video scanout marginal; these wider porches also avoid invalid
     * small DSI horizontal packet word counts.
     */
    /* Pixel/byte clock MUST match the DSI word-counts programmed in
     * mtk_dsi_video_mode (which are the stock nv3051f narrow-porch values).
     * Stock LCM get_params reports PLL_CLOCK=100 => ~200 Mbps/lane =>
     * 25 MHz pixel (640x480x24bpp / 3 lanes). The old 58 MHz drove the byte
     * clock ~2.3x too fast for the (now stock) timing, so the panel could not
     * lock the stream -> SOF generated but blank. This is the documented
     * first-light TUNABLE: if 25 MHz doesn't lock, sweep ~21-26 MHz. The
     * porches below are also the stock nv3051f set for coherence. */
    MT6592_J36_PANEL_PIXEL_CLOCK_HZ = 25000000u,
    MT6592_J36_PANEL_HFP = 30u,
    MT6592_J36_PANEL_HSYNC = 2u,
    MT6592_J36_PANEL_HBP = 24u,
    MT6592_J36_PANEL_VFP = 16u,
    MT6592_J36_PANEL_VSYNC = 2u,
    MT6592_J36_PANEL_VBP = 14u,
    MT6592_J36_PANEL_DSI_LANES = 3u,

    MT6592_J36_DISP_PWM0_BASE = 0x1400a000u,
    MT6592_J36_DISP_PWM_GPIO = 90u,

    /*
     * Handheld button -> MT6592 GPIO map.
     *
     * TODO(J36 wiring): replace each MT6592_J36_KEY_GPIO_UNMAPPED with the real
     * GPIO number from the J36 Ultra board. The reader skips unmapped buttons,
     * so the build is correct before the map is complete. Convention is
     * active-low (button shorts the GPIO to GND when pressed); flip
     * MT6592_J36_KEY_ACTIVE_LOW if the board wires them active-high.
     *
     * Power is not the stock SW902/KCOL0 rescue key (that mapping was wrong and
     * has been removed). On MT6592 the Power button is usually the MT6322 PMIC
     * PWRKEY, read over PWRAP rather than as a GPIO -- leave POWER unmapped if
     * so. If it is wired to a plain GPIO on this board, set MT6592_J36_KEY_POWER_GPIO.
     */
    MT6592_J36_KEY_GPIO_UNMAPPED = 0xffffffffu,
    MT6592_J36_KEY_ACTIVE_LOW = 1u,

    MT6592_J36_KEY_DPAD_UP_GPIO = MT6592_J36_KEY_GPIO_UNMAPPED,
    MT6592_J36_KEY_DPAD_DOWN_GPIO = MT6592_J36_KEY_GPIO_UNMAPPED,
    MT6592_J36_KEY_DPAD_LEFT_GPIO = MT6592_J36_KEY_GPIO_UNMAPPED,
    MT6592_J36_KEY_DPAD_RIGHT_GPIO = MT6592_J36_KEY_GPIO_UNMAPPED,
    MT6592_J36_KEY_A_GPIO = MT6592_J36_KEY_GPIO_UNMAPPED,
    MT6592_J36_KEY_B_GPIO = MT6592_J36_KEY_GPIO_UNMAPPED,
    MT6592_J36_KEY_X_GPIO = MT6592_J36_KEY_GPIO_UNMAPPED,
    MT6592_J36_KEY_Y_GPIO = MT6592_J36_KEY_GPIO_UNMAPPED,
    MT6592_J36_KEY_L1_GPIO = MT6592_J36_KEY_GPIO_UNMAPPED,
    MT6592_J36_KEY_R1_GPIO = MT6592_J36_KEY_GPIO_UNMAPPED,
    MT6592_J36_KEY_L2_GPIO = MT6592_J36_KEY_GPIO_UNMAPPED,
    MT6592_J36_KEY_R2_GPIO = MT6592_J36_KEY_GPIO_UNMAPPED,
    MT6592_J36_KEY_START_GPIO = MT6592_J36_KEY_GPIO_UNMAPPED,
    MT6592_J36_KEY_SELECT_GPIO = MT6592_J36_KEY_GPIO_UNMAPPED,
    MT6592_J36_KEY_MENU_GPIO = MT6592_J36_KEY_GPIO_UNMAPPED,
    MT6592_J36_KEY_VOL_UP_GPIO = MT6592_J36_KEY_GPIO_UNMAPPED,
    MT6592_J36_KEY_VOL_DOWN_GPIO = MT6592_J36_KEY_GPIO_UNMAPPED,
    MT6592_J36_KEY_POWER_GPIO = MT6592_J36_KEY_GPIO_UNMAPPED,

    MT6592_J36_SOFTWARE_FB_ADDR = 0x82700000u,
    MT6592_J36_SOFTWARE_FB_WIDTH = 640u,
    MT6592_J36_SOFTWARE_FB_HEIGHT = 480u,
    MT6592_J36_SOFTWARE_FB_BPP = 32u,
    MT6592_J36_SOFTWARE_FB_PITCH = MT6592_J36_SOFTWARE_FB_WIDTH * 4u,
};

#define MT6592_J36_PANEL_PART "HL-PGDM035HD-C-V2"
#define MT6592_J36_PANEL_LK_DRIVER MT6592_J36_PANEL_PART
#define MT6592_J36_PANEL_LK_ALIAS "R36 Ultra/R35S/R36S 3.5in 640x480 MIPI"
#define MT6592_J36_PANEL_STOCK_LK_DRIVER "LP050APKP163A"
#define MT6592_J36_PANEL_STOCK_LK_ALIAS "HS052NH_02E"
#define MT6592_J36_LCM_CONNECTOR "CON901/AYF332535_LCM"
#define MT6592_J36_TOUCH_CONTROLLER "GT913"
#define MT6592_J36_BACKLIGHT_DRIVER "TPS61161"

#define MT6592_J36_DSI_CLK_P_BALL "M3"
#define MT6592_J36_DSI_CLK_N_BALL "M4"
#define MT6592_J36_DSI_D0_P_BALL "M1"
#define MT6592_J36_DSI_D0_N_BALL "M2"
#define MT6592_J36_DSI_D1_P_BALL "P2"
#define MT6592_J36_DSI_D1_N_BALL "N2"
#define MT6592_J36_DSI_D2_P_BALL "P1"
#define MT6592_J36_DSI_D2_N_BALL "R1"
#define MT6592_J36_LCM_RST_BALL "U3"
#define MT6592_J36_DSI_TE_BALL "Y3"
#define MT6592_J36_DISP_PWM_BALL "AD9"
#define MT6592_J36_KCOL0_BALL "AB13"

#endif
