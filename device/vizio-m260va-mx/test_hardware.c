/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#include "hardware.h"

#include <assert.h>
#include <stdio.h>
#include <string.h>

/* Use byte offsets from the board trace independently of hardware.c. */
static uint32_t pdwnc[0x400 / 4];

static enum tv_button sample(struct tv_buttons *s, uint32_t now, unsigned a, unsigned b) {
    pdwnc[0x374 / 4] = a;
    pdwnc[0x384 / 4] = b;
    return tv_buttons_poll(s, pdwnc, now);
}

static void test_keys(void) {
    static const struct {
        unsigned adc0, adc4;
        enum tv_button button;
        enum key key;
    } cases[] = {
        {  9, 63, TV_BUTTON_POWER, POWER_KEY },
        { 24, 63, TV_BUTTON_MENU, SELECT },
        { 39, 63, TV_BUTTON_INPUT, INPUT_KEY },
        { 63, 51, TV_BUTTON_CH_UP, LEFT },
        { 63, 37, TV_BUTTON_CH_DOWN, RIGHT },
        { 63, 22, TV_BUTTON_VOL_UP, RIGHT },
        { 63,  8, TV_BUTTON_VOL_DOWN, LEFT },
        {  0,  0, TV_BUTTON_NONE, NONE }, /* Reset ADC */
        { 24, 51, TV_BUTTON_NONE, NONE }, /* Chord */
        { 17, 63, TV_BUTTON_NONE, NONE }, /* Between bands */
        { 63, 45, TV_BUTTON_NONE, NONE },
    };
    pdwnc[0x304 / 4] = 0x11;
    for (unsigned i = 0; i < sizeof(cases) / sizeof(*cases); ++i) {
        struct tv_buttons s = {0};
        unsigned a = cases[i].adc0, b = cases[i].adc4;
        assert(sample(&s, 0, a, b) == TV_BUTTON_NONE);
        assert(sample(&s, 30000, a, b) == TV_BUTTON_NONE); /* Held at boot */
        assert(sample(&s, 40000, 63, 63) == TV_BUTTON_NONE);
        assert(sample(&s, 70000, 63, 63) == TV_BUTTON_NONE);
        assert(sample(&s, 80000, a, b) == TV_BUTTON_NONE);
        assert(sample(&s, 109999, a, b) == TV_BUTTON_NONE);
        enum tv_button key = sample(&s, 110000, a, b);
        assert(key == cases[i].button && tv_button_key(key) == cases[i].key);
        assert(sample(&s, 2000000, a, b) == TV_BUTTON_NONE);
        assert(sample(&s, 2001000, 63, 63) == TV_BUTTON_NONE);
        assert(sample(&s, 2002000, a, b) == TV_BUTTON_NONE);
        assert(sample(&s, 2040000, a, b) == TV_BUTTON_NONE); /* Bounce */
    }
    struct tv_buttons s = {0};
    pdwnc[0x304 / 4] = 1;
    assert(sample(&s, 0, 63, 63) == TV_BUTTON_NONE);
    assert(sample(&s, 40000, 63, 63) == TV_BUTTON_NONE);
    assert(!s.armed);
    pdwnc[0x304 / 4] = 0x11;
    assert(sample(&s, UINT32_MAX - 90000, 63, 63) == TV_BUTTON_NONE);
    assert(sample(&s, UINT32_MAX - 50000, 63, 63) == TV_BUTTON_NONE);
    assert(sample(&s, UINT32_MAX - 10000, 19, 63) == TV_BUTTON_NONE);
    assert(sample(&s, 20000, 29, 63) == TV_BUTTON_MENU); /* Timer wrap */
    assert(sample(&s, 30000, 0, 0) == TV_BUTTON_NONE);
    assert(sample(&s, 70000, 0, 0) == TV_BUTTON_NONE);
    assert(sample(&s, 80000, 24, 63) == TV_BUTTON_NONE);
    assert(sample(&s, 120000, 24, 63) == TV_BUTTON_NONE);
    assert(sample(&s, 130000, 63, 63) == TV_BUTTON_NONE);
    assert(sample(&s, 160000, 63, 63) == TV_BUTTON_NONE);
    assert(sample(&s, 170000, 24, 63) == TV_BUTTON_NONE);
    assert(sample(&s, 200000, 24, 63) == TV_BUTTON_MENU);
}

static void test_refresh(void) {
    struct tv_buttons keys = {0};
    uint32_t regs[0x400 / 4] = {0}, saved[0x400 / 4];
    uint32_t *a = &regs[0x374 / 4], *b = &regs[0x384 / 4];
    *a = 0x1ff;
    *b = 0x2ff;
    regs[0x304 / 4] = 1;
    memcpy(saved, regs, sizeof(regs));
    assert(tv_buttons_refresh(&keys, regs, 0) == TV_BUTTON_NONE);
    assert(!memcmp(regs, saved, sizeof(regs)) && !keys.converting);
    regs[0x304 / 4] = 0x19;
    regs[0x380 / 4] = 34;
    memcpy(saved, regs, sizeof(regs));
    assert(tv_buttons_poll(&keys, regs, 0) == TV_BUTTON_NONE);
    assert(!memcmp(regs, saved, sizeof(regs))); /* Default path never writes */
    assert(tv_buttons_refresh(&keys, regs, UINT32_MAX - 49) == TV_BUTTON_NONE);
    saved[0x374 / 4] = 0x1c0;
    saved[0x384 / 4] = 0x2c0;
    assert(!memcmp(regs, saved, sizeof(regs))); /* Upper bits and ADC 3 preserved */
    *a |= 63;
    *b |= 63;
    assert(tv_buttons_refresh(&keys, regs, 34) == TV_BUTTON_NONE && *a == 0x1ff);
    assert(tv_buttons_refresh(&keys, regs, 35) == TV_BUTTON_NONE && *a == 0x1c0);
    *a |= 63;
    *b |= 63;
    assert(tv_buttons_refresh(&keys, regs, 30035) == TV_BUTTON_NONE && keys.armed);
    *a |= 39;
    *b |= 63;
    assert(tv_buttons_refresh(&keys, regs, 40035) == TV_BUTTON_NONE);
    *a |= 39;
    *b |= 63;
    assert(tv_buttons_refresh(&keys, regs, 260035) == TV_BUTTON_INPUT); /* Slow redraw */
    *a |= 63;
    *b |= 63;
    assert(tv_buttons_refresh(&keys, regs, 270035) == TV_BUTTON_NONE);
    *a |= 63;
    *b |= 63;
    assert(tv_buttons_refresh(&keys, regs, 300035) == TV_BUTTON_NONE && keys.armed);
    *a |= 24;
    assert(tv_buttons_refresh(&keys, regs, 310035) == TV_BUTTON_NONE && *a == 0x1d8);
    assert(tv_buttons_refresh(&keys, regs, 400035) == TV_BUTTON_NONE && !keys.armed);
    assert(!memcmp(regs, saved, sizeof(regs))); /* Stuck ADC 4 timed out */
    *a |= 24;
    *b |= 63;
    assert(tv_buttons_refresh(&keys, regs, 410035) == TV_BUTTON_NONE);
    *a |= 24;
    *b |= 63;
    assert(tv_buttons_refresh(&keys, regs, 440035) == TV_BUTTON_NONE);
    *a |= 63;
    *b |= 63;
    assert(tv_buttons_refresh(&keys, regs, 450035) == TV_BUTTON_NONE);
    *a |= 63;
    *b |= 63;
    assert(tv_buttons_refresh(&keys, regs, 480035) == TV_BUTTON_NONE && keys.armed);
    *a |= 24;
    *b |= 63;
    assert(tv_buttons_refresh(&keys, regs, 490035) == TV_BUTTON_NONE);
    *a |= 24;
    *b |= 63;
    assert(tv_buttons_refresh(&keys, regs, 990035) == TV_BUTTON_NONE && !keys.armed);
    assert(tv_buttons_refresh(&keys, NULL, 1000035) == TV_BUTTON_NONE && !keys.converting);
}

static void test_av(void) {
    struct tv_av_status av = tv_av_read(NULL, NULL);
    assert(av.ambient_adc < 0 && av.headphones == TV_UNKNOWN);
    uint32_t ckgen[0x130 / 4] = {0};
    uint32_t panel[0x400 / 4] = {0};
    ckgen[0x118 / 4] = (1u << 17) | (1u << 15);
    ckgen[0x108 / 4] = 1u << 15;
    ckgen[0x124 / 4] = 1u << 17;
    panel[0x80 / 4] = panel[0x84 / 4] = 8;
    panel[0x304 / 4] = 8;
    panel[0x380 / 4] = 0x80 | 35;
    av = tv_av_read(ckgen, panel);
    assert(av.lvds_power == TV_PRESENT && av.backlight == TV_PRESENT);
    assert(av.headphones == TV_ABSENT && av.amp_gate == TV_PRESENT && av.ambient_adc == 35);
    ckgen[0x108 / 4] = 1u << 17;
    ckgen[0x124 / 4] = 0;
    panel[0x84 / 4] = panel[0x304 / 4] = 0;
    av = tv_av_read(ckgen, panel);
    assert(av.lvds_power == TV_ABSENT && av.backlight == TV_ABSENT);
    assert(av.headphones == TV_PRESENT && av.amp_gate == TV_ABSENT && av.ambient_adc == -1);
    panel[0xb4 / 4] = 1u << 14;
    ckgen[2] = 0x80000001;
    ckgen[0x118 / 4] = 1u << 15;
    av = tv_av_read(ckgen, panel);
    assert(av.amp_gate == TV_UNKNOWN && av.headphones == TV_UNKNOWN);
    assert(av.lvds_power == TV_UNKNOWN && av.backlight == TV_UNKNOWN);
}

static void test_inputs(void) {
    const enum tv_source rotation[] = {
        TV_RF, TV_COMPOSITE, TV_COMPONENT, TV_HDMI1, TV_HDMI2, TV_RGB, TV_PHOTO, TV_RF
    };
    enum tv_source source = TV_SOURCE_UNKNOWN;
    for (unsigned i = 0; i < sizeof(rotation) / sizeof(*rotation); ++i) {
        source = tv_source_next(source);
        assert(source == rotation[i]);
    }
    assert(strcmp(tv_source_name(TV_HDMI2), "HDMI 2") == 0);
    assert(strcmp(tv_source_name((enum tv_source)-1), "Unknown") == 0);
    pdwnc[0xb4 / 4] = 0xc0000000;
    pdwnc[0x88 / 4] = 0x20;
    assert(tv_hdmi_power(pdwnc, TV_HDMI1) == TV_PRESENT);
    assert(tv_hdmi_power(pdwnc, TV_HDMI2) == TV_ABSENT);
    pdwnc[0x88 / 4] = 0x01;
    assert(tv_hdmi_power(pdwnc, TV_HDMI1) == TV_ABSENT);
    assert(tv_hdmi_power(pdwnc, TV_HDMI2) == TV_PRESENT);
    pdwnc[0x80 / 4] = 1;
    pdwnc[0xb4 / 4] = 0;
    assert(tv_hdmi_power(pdwnc, TV_HDMI2) == TV_UNKNOWN); /* Output */
    assert(tv_hdmi_power(pdwnc, TV_HDMI1) == TV_UNKNOWN); /* Wrong mux */
    assert(tv_hdmi_power(pdwnc, TV_RF) == TV_UNKNOWN);

    uint32_t ckgen[0x120 / 4] = {0}, saved[0x120 / 4];
    ckgen[0x100 / 4] = 0xa0000;
    ckgen[0x104 / 4] = 0x02000088;
    assert(tv_hdmi_selected(ckgen) == TV_SOURCE_UNKNOWN);
    assert(tv_hdmi_select(ckgen, TV_HDMI2) < 0);
    ckgen[0x110 / 4] = 0x24;
    ckgen[0x114 / 4] = 0x02000400;
    assert(tv_hdmi_selected(ckgen) == TV_HDMI1);
    memcpy(saved, ckgen, sizeof(saved));
    assert(tv_hdmi_select(ckgen, TV_RF) < 0);
    assert(tv_hdmi_select(ckgen, TV_HDMI2) == 0);
    assert(ckgen[0x100 / 4] == 0xa0020 && ckgen[0x104 / 4] == 0x88);
    assert(tv_hdmi_select(ckgen, TV_HDMI1) == 0);
    assert(!memcmp(saved, ckgen, sizeof(saved)));
    ckgen[1] = 0x01000000;
    assert(tv_hdmi_selected(ckgen) == TV_SOURCE_UNKNOWN);
    ckgen[1] = 0;
    ckgen[0x100 / 4] |= 0x20;
    assert(tv_hdmi_selected(ckgen) == TV_SOURCE_UNKNOWN);
}

static void test_receiver(void) {
    uint32_t rx[0x58 / 4] = {0};
    rx[0x4c / 4] = (1280u << 16) | 34;
    rx[0x50 / 4] = 0xf000 | 720;
    assert(tv_hdmi_read(NULL).clock == TV_UNKNOWN);
    rx[0x04 / 4] = UINT32_MAX;
    assert(tv_hdmi_read(rx).sync == TV_UNKNOWN);
    rx[0x04 / 4] = 0x20000;
    struct tv_hdmi_status status = tv_hdmi_read(rx);
    assert(status.clock == TV_PRESENT && status.sync == TV_ABSENT);
    assert(!status.pixels && !status.lines && status.interlaced == TV_UNKNOWN);
    rx[0x04 / 4] = 0x30000;
    status = tv_hdmi_read(rx);
    assert(status.sync == TV_PRESENT && status.interlaced == TV_ABSENT);
    assert(status.pixels == 1280 && status.lines == 720);
    rx[0x08 / 4] = 0x10;
    rx[0x4c / 4] = 960u << 16;
    rx[0x50 / 4] = 540;
    rx[0x54 / 4] = 0x400;
    status = tv_hdmi_read(rx);
    assert(status.pixels == 1920 && status.lines == 540 && status.interlaced == TV_PRESENT);
    rx[0x04 / 4] = 0x10000;
    status = tv_hdmi_read(rx);
    assert(status.clock == TV_ABSENT && !status.lines && !status.pixels);
}

struct bus {
    uint8_t data[5], status;
    int fail, writes;
};

static int tuner_write(void *ctx, uint8_t address, const uint8_t *bytes, unsigned n) {
    struct bus *bus = ctx;
    assert(address == 0x61 && n == 5);
    ++bus->writes;
    memcpy(bus->data, bytes, n);
    return bus->fail;
}

static int tuner_read(void *ctx, uint8_t address, uint8_t *bytes, unsigned n) {
    struct bus *bus = ctx;
    assert(address == 0x61 && n == 1);
    *bytes = bus->status;
    return bus->fail;
}

static void test_tuner(void) {
    struct bus bus = {0};
    struct tv_tuner tuner = { TV_TUNER_UNKNOWN, &bus, tuner_write, tuner_read };
    assert(tv_tuner_set(&tuner, TV_ATSC_8VSB, 473000) < 0);
    assert(tv_tuner_pll_lock(&tuner) == TV_UNKNOWN);
    tuner.model = TV_TCL_DA58CT;
    assert(tv_tuner_set(&tuner, TV_ATSC_8VSB, 52999) < 0);
    assert(tv_tuner_set(&tuner, TV_NTSC_M, UINT32_MAX) < 0);
    assert(tv_tuner_set(&tuner, TV_NTSC_M, 864250) < 0);
    assert(tv_tuner_set(&tuner, (enum tv_modulation)99, 57000) < 0);
    assert(!bus.writes);
    assert(tv_tuner_set(&tuner, TV_ATSC_8VSB, 473000) == 0);
    assert(!memcmp(bus.data, (uint8_t[]){0x20, 0x50, 0x93, 0x0c, 0xd1}, 5));
    assert(tv_tuner_set(&tuner, TV_NTSC_M, 91250) == 0);
    assert(!memcmp(bus.data, (uint8_t[]){0x08, 0x90, 0xb3, 0x01, 0xd1}, 5));
    assert(tv_tuner_set(&tuner, TV_QAM64, 720000) == 0 && bus.data[3] == 0x4c);
    tuner.model = TV_LG_TDVWH810F;
    assert(tv_tuner_set(&tuner, TV_QAM256, 473000) == 0);
    assert(!memcmp(bus.data, (uint8_t[]){0x20, 0x50, 0x9b, 0x08, 0xc3}, 5));
    assert(tv_tuner_set(&tuner, TV_NTSC_M, 91250) == 0);
    assert(!memcmp(bus.data, (uint8_t[]){0x08, 0x90, 0xa3, 0x01, 0xc3}, 5));
    assert(tv_tuner_set(&tuner, TV_ATSC_8VSB, 177000) == 0 && bus.data[3] == 2);
    bus.status = 0x80;
    assert(tv_tuner_pll_lock(&tuner) == TV_ABSENT);
    bus.status = 0x40;
    assert(tv_tuner_pll_lock(&tuner) == TV_PRESENT);
    bus.fail = 1;
    assert(tv_tuner_pll_lock(&tuner) == TV_UNKNOWN);
    assert(tv_tuner_set(&tuner, TV_ATSC_8VSB, 57000) < 0);
}

int main(void) {
    test_keys();
    test_refresh();
    test_av();
    test_inputs();
    test_receiver();
    test_tuner();
    puts("Vizio buttons, A/V controls, source cycle, HDMI GPIO, receiver and tuner PLL tests passed");
    return 0;
}
