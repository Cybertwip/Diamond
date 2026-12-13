/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#pragma once

#include "native.h"

/* M260VA / M260VA-MX, TPV V2.19. Only use already configured peripherals
 * handed over by the board. All register pointers are word-addressed. */
enum {
    TV_PDWNC = 0x20028000,
    TV_CKGEN = 0x2000d400,
};

enum tv_button {
    TV_BUTTON_NONE, TV_BUTTON_POWER, TV_BUTTON_MENU, TV_BUTTON_INPUT,
    TV_BUTTON_CH_UP, TV_BUTTON_CH_DOWN, TV_BUTTON_VOL_UP, TV_BUTTON_VOL_DOWN,
    TV_BUTTON_INVALID
};

struct tv_buttons {
    enum tv_button candidate;
    uint32_t changed_us;
    uint8_t observed, armed;
};

/* A zero-initialized scanner must see a stable release before any press.
 * The read-only poller assumes the ADC is sampling both key ladders. */
enum tv_button tv_buttons_poll(struct tv_buttons *state, const volatile uint32_t *pdwnc,
                              uint32_t now_us);
enum key tv_button_key(enum tv_button button);

enum tv_source {
    TV_SOURCE_UNKNOWN, TV_RF, TV_COMPOSITE, TV_COMPONENT, TV_HDMI1, TV_HDMI2, TV_RGB, TV_PHOTO
};
enum tv_presence { TV_UNKNOWN, TV_ABSENT, TV_PRESENT };

enum tv_source tv_source_next(enum tv_source current);
const char *tv_source_name(enum tv_source source);
/* Power sense only. Clock, video lock and audio require the HDMI receiver. */
enum tv_presence tv_hdmi_power(const volatile uint32_t *pdwnc, enum tv_source port);
enum tv_source tv_hdmi_selected(const volatile uint32_t *ckgen);
/* Board must own the mux GPIOs exclusively, with its receiver quiesced.
 * Changes only the external selector. Reacquire the receiver after success. */
int tv_hdmi_select(volatile uint32_t *ckgen, enum tv_source port);

enum tv_tuner_model { TV_TUNER_UNKNOWN, TV_TCL_DA58CT, TV_LG_TDVWH810F };
enum tv_modulation { TV_ATSC_8VSB, TV_QAM64, TV_QAM256, TV_NTSC_M };
struct tv_tuner {
    enum tv_tuner_model model; /* Actual populated module, supplied by the board */
    void *context;
    /* Dedicated tuner I2C bus, 7-bit address, no subaddress. Zero on success. */
    int (*write)(void *context, uint8_t address, const uint8_t *bytes, unsigned length);
    int (*read)(void *context, uint8_t address, uint8_t *bytes, unsigned length);
};

/* Digital channel center or NTSC picture carrier, in kHz. Success means
 * the PLL command was delivered. Poll lock separately after settling. */
int tv_tuner_set(const struct tv_tuner *tuner, enum tv_modulation mode, uint32_t khz);
enum tv_presence tv_tuner_pll_lock(const struct tv_tuner *tuner);
