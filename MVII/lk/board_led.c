#include <stdint.h>
#include "../../device/j36-ultra/mvii-board/mt6592_disp_hw.h"
#include "../../device/j36-ultra/mvii-board/mt6592_board_j36.h"

static const uint32_t led_pins[] = {
    MT6592_J36_LED_RED_GPIO,
    MT6592_J36_LED_GREEN_GPIO,
    MT6592_J36_LED_BLUE_GPIO,
};

void lk_led_init(void)
{
    /* Preload the inactive output level before taking ownership of the pads. */
    for (unsigned i = 0; i < 3; ++i)
        mtk_gpio_write(led_pins[i], MT6592_J36_LED_ACTIVE_LOW);
    for (unsigned i = 0; i < 3; ++i) {
        uint32_t pin = led_pins[i];
        uint32_t pullen = MTK_GPIO_BASE + 0x0100u +
                         (pin / MTK_GPIO_PIN_PER_REG) * MTK_GPIO_STRIDE;
        mtk_write32(pullen + MTK_GPIO_RST, 1u << (pin % MTK_GPIO_PIN_PER_REG));
        mtk_gpio_dir_output(pin);
        mtk_gpio_set_mode(pin, 0u);
    }
}

void lk_led_set(uint32_t color)
{
    /* Break before make: never leave multiple active-low channels lit. */
    for (unsigned i = 0; i < 3; ++i)
        mtk_gpio_write(led_pins[i], MT6592_J36_LED_ACTIVE_LOW);
    __asm__ volatile("dsb sy" ::: "memory");
    if (color < 3u)
        mtk_gpio_write(led_pins[color], !MT6592_J36_LED_ACTIVE_LOW);
    __asm__ volatile("dsb sy" ::: "memory");
}
