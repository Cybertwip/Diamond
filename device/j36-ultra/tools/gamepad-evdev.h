/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#ifndef DIAMOND_GAMEPAD_EVDEV_H
#define DIAMOND_GAMEPAD_EVDEV_H

/* Keep the J36's button order, trigger range and stick calibration identical
 * for the USB gadget and local games that consume managed GIP reports. */
#include <linux/input.h>
#include <stdbool.h>
#include <sys/ioctl.h>
#include "gamepad-reports.h"

static bool pad_held(const uint8_t *keys,unsigned code) { return keys[code/8]&(1u<<(code%8)); }
static const unsigned pad_button_codes[] = {
    BTN_START, BTN_SELECT, BTN_SOUTH, BTN_EAST, BTN_NORTH, BTN_WEST,
    BTN_DPAD_UP, BTN_DPAD_DOWN, BTN_DPAD_LEFT, BTN_DPAD_RIGHT,
    BTN_TL, BTN_TR, BTN_THUMBL, BTN_THUMBR
};
static const unsigned pad_axis_codes[] = {ABS_X, ABS_Y, ABS_RX, ABS_RY};

static int16_t pad_normalize(int value, const struct input_absinfo *axis) {
    int64_t min = axis->minimum, max = axis->maximum, mid = (min + max) / 2;
    if (value <= min) return INT16_MIN;
    if (value >= max) return INT16_MAX;
    return value < mid ? (int16_t)((value-mid)*32768/(mid-min))
                       : (int16_t)((value-mid)*32767/(max-mid));
}

static int pad_sample(int fd, struct pad_state *s, struct input_absinfo ranges[4]) {
    uint8_t keys[(KEY_CNT+7)/8]={0};
    if (ioctl(fd,EVIOCGKEY(sizeof keys),keys)<0) return -1;
    s->buttons=0;
    for (unsigned i=0; i<sizeof pad_button_codes/sizeof *pad_button_codes; i++)
        if (pad_held(keys,pad_button_codes[i])) s->buttons |= 1u<<(i+2);
    s->triggers[0]=pad_held(keys,BTN_TL2)?1023:0;
    s->triggers[1]=pad_held(keys,BTN_TR2)?1023:0;
    for (unsigned i=0; i<4; i++) {
        if (ioctl(fd,EVIOCGABS(pad_axis_codes[i]),&ranges[i])<0 || ranges[i].maximum <= ranges[i].minimum)
            return -1;
        s->axes[i]=pad_normalize(ranges[i].value,&ranges[i]);
    }
    return 0;
}

static void pad_apply_event(struct pad_state *s, const struct input_event *e,
                        const struct input_absinfo ranges[4]) {
    if (e->type == EV_KEY) {
        for (unsigned i=0; i<sizeof pad_button_codes/sizeof *pad_button_codes; i++) {
            if (e->code != pad_button_codes[i]) continue;
            uint16_t mask=1u<<(i+2);
            if (e->value) s->buttons |= mask;
            else s->buttons &= ~mask;
        }
        if (e->code==BTN_TL2 || e->code==BTN_TR2) s->triggers[e->code==BTN_TR2]=e->value?1023:0;
    } else if (e->type==EV_ABS) {
        for (unsigned i=0; i<4; i++)
            if (e->code==pad_axis_codes[i]) s->axes[i]=pad_normalize(e->value,&ranges[i]);
    }
}

#endif
