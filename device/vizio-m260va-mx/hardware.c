/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
/* Vizio M260VA V2.19 board I/O. See docs/vizio-hardware.md for the register
 * and key table references and the limits of a warm handoff. */
#include "hardware.h"

enum {
    PDWNC_GPIO_ENABLE = 0x080 / 4,
    PDWNC_GPIO_IN = 0x088 / 4,
    PDWNC_PINMUX = 0x0b4 / 4,
    PDWNC_ADC_ENABLE = 0x304 / 4,
    PDWNC_ADC0 = 0x374 / 4,
    PDWNC_ADC4 = 0x384 / 4,
    KEY_CHANNELS = (1u << 0) | (1u << 4),
    DEBOUNCE_US = 30000,
};

static enum tv_button read_ladders(const volatile uint32_t *pdwnc) {
    if (!pdwnc || (pdwnc[PDWNC_ADC_ENABLE] & KEY_CHANNELS) != KEY_CHANNELS)
        return TV_BUTTON_INVALID;
    unsigned a = pdwnc[PDWNC_ADC0] & 63;
    unsigned b = pdwnc[PDWNC_ADC4] & 63;
    /* Reject simultaneous presses on different ladders, conversion resets
     * and gaps between adjacent bands. None of them count as a release. */
    if (a > 44 && b > 56) return TV_BUTTON_NONE;
    if (b > 56) {
        if (a >= 4 && a <= 14) return TV_BUTTON_POWER;
        if (a >= 19 && a <= 29) return TV_BUTTON_MENU;
        if (a >= 34 && a <= 44) return TV_BUTTON_INPUT;
    } else if (a > 44) {
        if (b >= 3 && b <= 13) return TV_BUTTON_VOL_DOWN;
        if (b >= 17 && b <= 27) return TV_BUTTON_VOL_UP;
        if (b >= 32 && b <= 42) return TV_BUTTON_CH_DOWN;
        if (b >= 46 && b <= 56) return TV_BUTTON_CH_UP;
    }
    return TV_BUTTON_INVALID;
}

enum tv_button tv_buttons_poll(struct tv_buttons *state, const volatile uint32_t *pdwnc,
                               uint32_t now_us) {
    if (!state) return TV_BUTTON_NONE;
    enum tv_button button = read_ladders(pdwnc);
    if (!state->observed || state->candidate != button) {
        state->observed = 1;
        state->changed_us = now_us;
        state->candidate = button;
        return TV_BUTTON_NONE;
    }
    /* A held Menu must never count as two update confirmations. */
    if (now_us - state->changed_us < DEBOUNCE_US) return TV_BUTTON_NONE;
    if (button == TV_BUTTON_NONE) {
        state->armed = 1;
    } else if (button == TV_BUTTON_INVALID) {
        state->armed = 0;
    } else if (state->armed) {
        state->armed = 0;
        return button;
    }
    return TV_BUTTON_NONE;
}

enum key tv_button_key(enum tv_button button) {
    switch (button) {
    case TV_BUTTON_MENU: return SELECT;
    case TV_BUTTON_INPUT: return BACK;
    case TV_BUTTON_CH_UP: case TV_BUTTON_VOL_DOWN: return LEFT;
    case TV_BUTTON_CH_DOWN: case TV_BUTTON_VOL_UP: return RIGHT;
    default: return NONE; /* Power is a separate board event. */
    }
}

static const char *const inputs[] = {
    [TV_SOURCE_UNKNOWN] = "Unknown", [TV_RF] = "DTV/TV", [TV_COMPOSITE] = "AV",
    [TV_COMPONENT] = "Component", [TV_HDMI1] = "HDMI 1", [TV_HDMI2] = "HDMI 2",
    [TV_RGB] = "RGB", [TV_PHOTO] = "Photo"
};

enum tv_source tv_source_next(enum tv_source current) {
    return current >= TV_RF && current < TV_PHOTO ? (enum tv_source)(current + 1) : TV_RF;
}

const char *tv_source_name(enum tv_source source) {
    return inputs[(unsigned)source < sizeof(inputs) / sizeof(*inputs) ? source : TV_SOURCE_UNKNOWN];
}

enum tv_presence tv_hdmi_power(const volatile uint32_t *pdwnc, enum tv_source port) {
    if (!pdwnc || (port != TV_HDMI1 && port != TV_HDMI2)) return TV_UNKNOWN;
    /* V2.19 queries GPIO 205 and 200. Only read pads already configured
     * for those GPIO functions as inputs. Never drive HPD or change mux. */
    uint32_t pin = port == TV_HDMI1 ? 1u << 5 : 1u;
    unsigned shift = port == TV_HDMI1 ? 30 : 8;
    unsigned function = port == TV_HDMI1 ? 3 : 0;
    if (((pdwnc[PDWNC_PINMUX] >> shift) & 3u) != function ||
        (pdwnc[PDWNC_GPIO_ENABLE] & pin)) return TV_UNKNOWN;
    return pdwnc[PDWNC_GPIO_IN] & pin ? TV_PRESENT : TV_ABSENT;
}

enum {
    GPIO_OUT = 0x100 / 4, GPIO_ENABLE = 0x110 / 4,
    HDMI1_SELECT = 1u << (57 - 32), HDMI2_SELECT = 1u << 5,
};

enum tv_source tv_hdmi_selected(const volatile uint32_t *ckgen) {
    if (!ckgen || (ckgen[0] & (3u << 14)) || (ckgen[1] & (7u << 24)) ||
        !(ckgen[GPIO_ENABLE + 1] & HDMI1_SELECT) || !(ckgen[GPIO_ENABLE] & HDMI2_SELECT))
        return TV_SOURCE_UNKNOWN;
    int first = !!(ckgen[GPIO_OUT + 1] & HDMI1_SELECT);
    int second = !!(ckgen[GPIO_OUT] & HDMI2_SELECT);
    if (first == second) return TV_SOURCE_UNKNOWN;
    return first ? TV_HDMI1 : TV_HDMI2;
}

int tv_hdmi_select(volatile uint32_t *ckgen, enum tv_source port) {
    if (port != TV_HDMI1 && port != TV_HDMI2) return -1;
    enum tv_source old = tv_hdmi_selected(ckgen);
    if (old == TV_SOURCE_UNKNOWN) return -1;
    if (old == port) return 0;

    /* Deassert the old selection before asserting the new one. */
    if (port == TV_HDMI1) {
        ckgen[GPIO_OUT] &= ~HDMI2_SELECT;
        ckgen[GPIO_OUT + 1] |= HDMI1_SELECT;
    } else {
        ckgen[GPIO_OUT + 1] &= ~HDMI1_SELECT;
        ckgen[GPIO_OUT] |= HDMI2_SELECT;
    }
    return tv_hdmi_selected(ckgen) == port ? 0 : -1;
}

enum { TUNER_ADDRESS = 0x61, TUNER_IF_KHZ = 44000, PLL_LOCK = 1u << 6 };

static int known_tuner(const struct tv_tuner *tuner) {
    return tuner && (tuner->model == TV_TCL_DA58CT || tuner->model == TV_LG_TDVWH810F);
}

int tv_tuner_set(const struct tv_tuner *tuner, enum tv_modulation mode, uint32_t khz) {
    if (!known_tuner(tuner) || !tuner->write || (unsigned)mode > TV_NTSC_M || khz >= 866000)
        return -1;
    uint32_t center = khz + (mode == TV_NTSC_M ? 1750 : 0);
    unsigned mhz = center / 1000;
    if (mhz < 53 || mhz >= 866) return -1;
    /* High-side local oscillator, 62.5 kHz synthesizer step. */
    unsigned divider = ((center + TUNER_IF_KHZ) * 2) / 125;
    uint8_t data[5] = {(uint8_t)(divider >> 8), (uint8_t)divider, 0x93, 0, 0};
    if (tuner->model == TV_TCL_DA58CT) {
        if (khz > 91150 && khz < 91350) data[2] = 0xb3;
        data[3] = mhz < 149 ? 1 : mhz < 449 ? 2 : 12;
        if ((mhz >= 120 && mhz < 149) || (mhz >= 250 && mhz < 448) || mhz >= 720)
            data[3] |= 0x40;
        data[4] = 0xd1;
    } else {
        if (mode == TV_QAM64 || mode == TV_QAM256) data[2] = 0x9b;
        if (mode == TV_NTSC_M && mhz >= 90 && mhz <= 96) data[2] = 0xa3;
        data[3] = mhz < 166 ? 1 : mhz < 448 ? 2 : 8;
        data[4] = 0xc3;
    }
    return tuner->write(tuner->context, TUNER_ADDRESS, data, sizeof(data)) ? -1 : 0;
}

enum tv_presence tv_tuner_pll_lock(const struct tv_tuner *tuner) {
    uint8_t status;
    if (!known_tuner(tuner) || !tuner->read ||
        tuner->read(tuner->context, TUNER_ADDRESS, &status, 1)) return TV_UNKNOWN;
    return status & PLL_LOCK ? TV_PRESENT : TV_ABSENT;
}
