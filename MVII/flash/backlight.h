/*
 * backlight.h — MT6592 / J36 Ultra panel backlight + LCD power rails
 *
 * Surgical extraction of the backlight path from the MediaTek kernel
 * (Reference/.../video + leds/pwm): PMIC DIGLDO LCD rails, DISP_PWM (BLS),
 * and the TPS61161 GPIO90 one-shot wake pulse train.
 */
#ifndef MT6592_BACKLIGHT_H
#define MT6592_BACKLIGHT_H

#include <stdint.h>

/* Enable the PMIC DIGLDO rails that power the LCD (VIO28/VIO18/VGP1).
 * Returns 0 on success, or a bitmask of the rails that failed. */
uint32_t mt6592_backlight_power_rails(void);
#if MVII_J36_LK_JD9365
uint32_t mt6592_j36_panel_rails_off(void);
uint32_t mt6592_j36_panel_rails_on(void);
#endif

/* Program DISP_PWM duty + wake the panel backlight to `pct` (0..100). */
void mt6592_backlight_on(uint32_t pct);

#endif /* MT6592_BACKLIGHT_H */
