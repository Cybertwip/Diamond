/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#pragma once
#include "hardware.h"

/* The HDMI mux state alone cannot identify the active TV input. */
struct tv_inputs {
    enum tv_source active, hdmi_mux;
    enum tv_presence hdmi1, hdmi2, tuner_lock;
    enum tv_tuner_model tuner;
    struct tv_av_status av;
    struct tv_hdmi_status rx;
};

void board_inputs(struct tv_inputs *out);
int board_select(enum tv_source source);
int board_standby(void);
