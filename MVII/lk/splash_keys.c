// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
#include <stdint.h>
#include "mt6592_pwrap.h"

#ifdef MVII_J36_LK_JD9365
#include "../../device/j36-ultra/mvii-board/mt6592_board_j36.h"
#include "../../device/j36-ultra/linux/j36_boot_intent.h"
#include "../../device/j36-ultra/linux/j36_brom.h"

#define GPIO_BASE 0x10005000u
#define GPIO_DIR 0x0000u
#define GPIO_PULLEN 0x0100u
#define GPIO_PULLSEL 0x0200u
#define GPIO_MODE 0x0600u
#define KPD_BASE 0x10011000u
#define KPD_CLOCK 0x0040u

static void keypad_pad(unsigned pad, unsigned mode, int strobe)
{
    unsigned bank = GPIO_BASE + (pad / 16) * 0x10;
    uint32_t bit = 1u << (pad % 16);
    volatile uint32_t *mux = (volatile uint32_t *)(GPIO_BASE + GPIO_MODE + (pad / 5) * 0x10);
    unsigned shift = (pad % 5) * 3;

    *mux = (*mux & ~(7u << shift)) | (mode << shift);
    *(volatile uint32_t *)(bank + GPIO_DIR + (strobe ? 4 : 8)) = bit;
    if (!strobe)
        *(volatile uint32_t *)(bank + GPIO_PULLSEL + 4) = bit;
    *(volatile uint32_t *)(bank + GPIO_PULLEN + (strobe ? 8 : 4)) = bit;
}

int lk_splash_keys_init(void)
{
    uint32_t clock;
    if (mt6592_pwrap_read(KPD_CLOCK, &clock) ||
        ((clock & 1) && mt6592_pwrap_write(KPD_CLOCK, clock & ~1u)))
        return 0;

    *(volatile uint16_t *)(KPD_BASE + 0x24) = 0;
    keypad_pad(MT6592_J36_KPD_STROBE0_GPIO, MT6592_J36_KPD_MUX_MODE, 1);
    keypad_pad(MT6592_J36_KPD_STROBE1_GPIO, MT6592_J36_KPD_MUX_MODE, 1);
    keypad_pad(MT6592_J36_KPD_STROBE3_GPIO, MT6592_J36_KPD_STROBE3_MUX_MODE, 1);
    keypad_pad(MT6592_J36_KPD_SENSE0_GPIO, MT6592_J36_KPD_MUX_MODE, 0);
    keypad_pad(MT6592_J36_KPD_SENSE1_GPIO, MT6592_J36_KPD_MUX_MODE, 0);
    keypad_pad(MT6592_J36_KPD_SENSE2_GPIO, MT6592_J36_KPD_MUX_MODE, 0);
    keypad_pad(MT6592_J36_KPD_SENSE3_GPIO, MT6592_J36_KPD_SENSE3_MUX_MODE, 0);
    keypad_pad(MT6592_J36_KPD_SENSE4_GPIO, MT6592_J36_KPD_SENSE4_MUX_MODE, 0);
    *(volatile uint16_t *)(KPD_BASE + 0x18) = 0x400;
    *(volatile uint16_t *)(KPD_BASE + 0x20) &= ~1u;
    *(volatile uint16_t *)(KPD_BASE + 0x24) = 1;
    return 1;
}

/* The volume switches are independent row-3 KPD bits, not AUXADC keys.
 * Reject another matrix key as well: a gamepad matrix ghost must never turn
 * a START/trigger combination into a boot-ROM request. Only read here; the
 * established initializer above owns pinmux and the keypad clock. */
int lk_boot_volume_sample(void)
{
    unsigned low = (unsigned)(uint16_t)~*(volatile uint16_t *)(KPD_BASE + 0x04);
    unsigned high = (unsigned)(uint16_t)~*(volatile uint16_t *)(KPD_BASE + 0x08);
    unsigned up = 1u << (MT6592_J36_KEY_VOL_UP_MATRIX - 16u);
    unsigned down = 1u << (MT6592_J36_KEY_VOL_DOWN_MATRIX - 16u);
    unsigned other = (low & 0x1e0fu) || (high & (0xf800u & ~(up | down)));

    return ((high & up) ? 1 : 0) | ((high & down) ? 2 : 0) | (other ? 4 : 0);
}

extern int lk_reboot_to_brom(void);
int lk_boot_brom_request(void)
{
    return lk_reboot_to_brom();
}

int lk_park_key_down(void)
{
    // Active-low matrix rows 0, 1 and 3. The D-pad is wired to GPIOs.
    unsigned low = ~*(volatile uint16_t *)(KPD_BASE + 0x04);
    unsigned high = ~*(volatile uint16_t *)(KPD_BASE + 0x08);
    if ((low & 0x1e0f) || (high & 0xf800)) return 1;
    static const unsigned pads[] = { MT6592_J36_KEY_DPAD_UP_GPIO, MT6592_J36_KEY_DPAD_DOWN_GPIO,
        MT6592_J36_KEY_DPAD_LEFT_GPIO, MT6592_J36_KEY_DPAD_RIGHT_GPIO };
    for (unsigned i = 0; i < sizeof pads / sizeof pads[0]; ++i) {
        unsigned pin = pads[i];
        if (!(*(volatile uint32_t *)(GPIO_BASE + 0x0500 + pin/16*0x10) & (1u << (pin%16)))) return 1;
    }
    return 0;
}

/* One conversion in flight. At 60 Hz each vertical axis is sampled at 30 Hz.
 * The other channel stays stopped for a whole frame, well past the board's
 * 25 us mux settling time. No ADC transaction waits inside the display IRQ. */
static volatile uint32_t *const adc = (volatile uint32_t *)0x11001000u;
static unsigned splash_adc_read(unsigned reg) { return adc[reg]; }
static void splash_adc_write(unsigned reg, unsigned value) { adc[reg]=value; }
#include "../../device/j36-ultra/linux/j36_splash_axes.h"

void lk_splash_axis_init(void)
{
    *(volatile uint32_t *)0x10003010u = 0x0ff00000u;
    splash_axes_start(*(volatile uint32_t *)0x10008048u);
}
int lk_splash_axis(void)
{
    return splash_axis_sample(*(volatile uint32_t *)0x10008048u,325);
}

unsigned lk_splash_face_button(void)
{
    unsigned pressed = ~*(volatile uint16_t *)(KPD_BASE + 0x04);
    if (pressed & (1u << MT6592_J36_KEY_A_MATRIX)) return 1;
    if (pressed & (1u << MT6592_J36_KEY_B_MATRIX)) return 2;
    if (pressed & (1u << MT6592_J36_KEY_X_MATRIX)) return 3;
    if (pressed & (1u << MT6592_J36_KEY_Y_MATRIX)) return 4;
    return 0;
}
#else
void lk_splash_axis_init(void) {}
int lk_splash_axis(void) { return 0; }
int lk_splash_keys_init(void) { return 0; }
int lk_park_key_down(void) { return 0; }
unsigned lk_splash_face_button(void) { return 0; }
int lk_boot_volume_sample(void) { return -1; }
int lk_boot_brom_request(void) { return -1; }
#endif
