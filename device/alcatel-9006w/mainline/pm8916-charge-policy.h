/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef DIAMOND_PM8916_CHARGE_POLICY_H
#define DIAMOND_PM8916_CHARGE_POLICY_H

#ifdef DIAMOND_CHARGE_HOST_TEST
#include <errno.h>
#include <stddef.h>
#else
#include <linux/errno.h>
#include <linux/types.h>
#endif

/* Register definitions and encodings: captured board GPL qpnp-linear-charger.c.
 * This is the TCP032B2 100k/4.20V policy only. It has no generic-cell fallback.
 */
#define DIAMOND_CHG_CTRL       0x1049
#define DIAMOND_CHG_ENABLE     0x80
#define DIAMOND_CHG_MASK       0x81
#define DIAMOND_CHG_FORCE_BAT  0x01
#define DIAMOND_CHG_VDD_MAX    0x1040
#define DIAMOND_CHG_VDD_SAFE   0x1041
#define DIAMOND_CHG_IBAT_MAX   0x1044
#define DIAMOND_CHG_IBAT_SAFE  0x1045
#define DIAMOND_CHG_VIN_MIN    0x1047
#define DIAMOND_CHG_TIMER_EN   0x1060
#define DIAMOND_CHG_TIMER      0x1061
#define DIAMOND_BAT_BPD        0x1248
#define DIAMOND_BAT_BTC        0x1249
#define DIAMOND_BAT_VREF       0x124a
#define DIAMOND_BAT_OVERRIDE   0x12e5
#define DIAMOND_CHG_BOOT_DONE  0x1642
#define DIAMOND_CHG_TIMER_SECONDS (232U * 60U)

/* Stock scale-function=1, ratiometric VADC channel 0x30. Table copied from
 * qpnp-adc-common.c adcmap_btm_threshold at kernel commit
 * 9f357467cef16b34bae36692f20cc6d51d555a67.
 * Copyright (c) 2012-2014, The Linux Foundation. GPL-2.0-only.
 * x is deci-Celsius, y is calibrated millivolts (not raw ADC codes).
 */
static const struct diamond_batt_therm_point {
    int decic;
    int mv;
} diamond_batt_therm[] = {
    { -300, 1642 },
    { -200, 1544 },
    { -100, 1414 },
    { 0, 1260 },
    { 10, 1244 },
    { 20, 1228 },
    { 30, 1212 },
    { 40, 1195 },
    { 50, 1179 },
    { 60, 1162 },
    { 70, 1146 },
    { 80, 1129 },
    { 90, 1113 },
    { 100, 1097 },
    { 110, 1080 },
    { 120, 1064 },
    { 130, 1048 },
    { 140, 1032 },
    { 150, 1016 },
    { 160, 1000 },
    { 170, 985 },
    { 180, 969 },
    { 190, 954 },
    { 200, 939 },
    { 210, 924 },
    { 220, 909 },
    { 230, 894 },
    { 240, 880 },
    { 250, 866 },
    { 260, 852 },
    { 270, 838 },
    { 280, 824 },
    { 290, 811 },
    { 300, 798 },
    { 310, 785 },
    { 320, 773 },
    { 330, 760 },
    { 340, 748 },
    { 350, 736 },
    { 360, 725 },
    { 370, 713 },
    { 380, 702 },
    { 390, 691 },
    { 400, 681 },
    { 410, 670 },
    { 420, 660 },
    { 430, 650 },
    { 440, 640 },
    { 450, 631 },
    { 460, 622 },
    { 470, 613 },
    { 480, 604 },
    { 490, 595 },
    { 500, 587 },
    { 510, 579 },
    { 520, 571 },
    { 530, 563 },
    { 540, 556 },
    { 550, 548 },
    { 560, 541 },
    { 570, 534 },
    { 580, 527 },
    { 590, 521 },
    { 600, 514 },
    { 610, 508 },
    { 620, 502 },
    { 630, 496 },
    { 640, 490 },
    { 650, 485 },
    { 660, 281 },
    { 670, 274 },
    { 680, 267 },
    { 690, 260 },
    { 700, 254 },
    { 710, 247 },
    { 720, 241 },
    { 730, 235 },
    { 740, 229 },
    { 750, 224 },
    { 760, 218 },
    { 770, 213 },
    { 780, 208 },
    { 790, 203 },
};

static inline int diamond_batt_temperature(int mv, int *decic)
{
    unsigned int i;
    const unsigned int count = sizeof(diamond_batt_therm) / sizeof(diamond_batt_therm[0]);

    /* No endpoint clamping: an open/short/unsupported reading is unknown. */
    if (mv > diamond_batt_therm[0].mv || mv < diamond_batt_therm[count - 1].mv)
        return -ENODATA;
    for (i = 1; i < count; i++) {
        const struct diamond_batt_therm_point *a = &diamond_batt_therm[i - 1];
        const struct diamond_batt_therm_point *b = &diamond_batt_therm[i];
        if (mv >= b->mv) {
            *decic = a->decic + (a->mv - mv) * (b->decic - a->decic) / (a->mv - b->mv);
            return 0;
        }
    }
    return -ENODATA;
}

enum diamond_charge_reason {
    DIAMOND_CHARGE_ALLOWED,
    DIAMOND_CHARGE_NO_USB,
    DIAMOND_CHARGE_NO_BATTERY,
    DIAMOND_CHARGE_BAD_ID,
    DIAMOND_CHARGE_BAD_SENSOR,
    DIAMOND_CHARGE_TEMPERATURE,
    DIAMOND_CHARGE_PMIC_THERMAL,
    DIAMOND_CHARGE_USB_BUDGET,
    DIAMOND_CHARGE_VOLTAGE,
    DIAMOND_CHARGE_TIMER,
    DIAMOND_CHARGE_PMIC_FAULT,
    DIAMOND_CHARGE_IO_FAULT,
    DIAMOND_CHARGE_SUSPENDED,
};

static inline const char *diamond_charge_reason_name(int reason)
{
    static const char * const names[] = {
        "eligible", "usb-absent", "battery-absent", "battery-id-mismatch",
        "sensor-unavailable", "temperature-outside-range", "pmic-thermal-block",
        "usb-budget-unavailable-or-suspended", "voltage-target-reached",
        "safety-timeout", "pmic-charge-fault", "register-io-fault", "system-suspended"
    };
    if (reason < 0 || (unsigned int)reason >= sizeof(names) / sizeof(names[0]))
        return "unknown";
    return names[reason];
}

struct diamond_charge_sample {
    int valid;
    int battery_present;
    int usb_present;
    int hardware_temperature_ok;
    int usb_overtemperature;
    int charger_failed;
    int battery_uv;
    int id_ohms;
    int temperature_decic;
    unsigned int usb_budget_ma;
    unsigned int elapsed_seconds;
};

struct diamond_charge_target {
    int reason;
    unsigned int ibat_ma;
    unsigned int voltage_mv;
};

static inline struct diamond_charge_target diamond_charge_decide(const struct diamond_charge_sample *s)
{
    struct diamond_charge_target target = { DIAMOND_CHARGE_ALLOWED, 0, 0 };
    unsigned int maximum = 450;

    if (!s->valid || s->battery_uv <= 0)
        target.reason = DIAMOND_CHARGE_BAD_SENSOR;
    else if (!s->battery_present)
        target.reason = DIAMOND_CHARGE_NO_BATTERY;
    /* +/-5% is a deliberately narrow software eligibility window, not a new
     * OEM tolerance claim. Other captured 21k/75k/200k profiles never qualify.
     */
    else if (s->id_ohms < 95000 || s->id_ohms > 105000)
        target.reason = DIAMOND_CHARGE_BAD_ID;
    else if (!s->usb_present)
        target.reason = DIAMOND_CHARGE_NO_USB;
    else if (s->charger_failed)
        target.reason = DIAMOND_CHARGE_PMIC_FAULT;
    else if (!s->hardware_temperature_ok || s->usb_overtemperature)
        target.reason = DIAMOND_CHARGE_PMIC_THERMAL;
    else if (s->temperature_decic <= 0 || s->temperature_decic >= 550)
        target.reason = DIAMOND_CHARGE_TEMPERATURE;
    else if (s->usb_budget_ma < 90)
        target.reason = DIAMOND_CHARGE_USB_BUDGET;
    else if (s->elapsed_seconds >= DIAMOND_CHG_TIMER_SECONDS)
        target.reason = DIAMOND_CHARGE_TIMER;
    /* The stock qcom,v-cutoff-uv belongs to the voltage-mode BMS (empty
     * battery / discharge cutoff), not the linear charger's enable policy.
     * Do not turn it into a lower charging threshold. Leave the PMIC's
     * weak-battery handling intact; never override its comparators or
     * change its weak-battery threshold. All other eligibility and the
     * hardware protection readbacks below remain mandatory.
     */
    if (target.reason != DIAMOND_CHARGE_ALLOWED)
        return target;

    target.voltage_mv = 4200; /* fitted-cell maximum; below stock 4225mV safe cap */
    if (s->temperature_decic < 100 || s->temperature_decic >= 450) {
        maximum = 360;
        target.voltage_mv = 4100; /* exact stock cool/warm derating */
    }
    if (s->battery_uv >= (int)target.voltage_mv * 1000) {
        target.reason = DIAMOND_CHARGE_VOLTAGE;
        return target;
    }
    if (s->usb_budget_ma < maximum)
        maximum = s->usb_budget_ma;
    target.ibat_ma = maximum / 90 * 90;
    return target;
}

struct diamond_charge_io {
    void *context;
    int (*read)(void *context, unsigned int reg, unsigned int *value);
    int (*update)(void *context, unsigned int reg, unsigned int mask, unsigned int value);
    int (*may_enable)(void *context);
};

static inline int diamond_charge_set(const struct diamond_charge_io *io,
                                     unsigned int reg, unsigned int mask, unsigned int value)
{
    unsigned int actual;
    int ret = io->update(io->context, reg, mask, value);
    if (ret)
        return ret;
    ret = io->read(io->context, reg, &actual);
    if (ret)
        return ret;
    return (actual & mask) == value ? 0 : -EIO;
}

static inline int diamond_charge_disable(const struct diamond_charge_io *io)
{
    return diamond_charge_set(io, DIAMOND_CHG_CTRL, DIAMOND_CHG_MASK, DIAMOND_CHG_FORCE_BAT);
}

static inline int diamond_charge_verify(const struct diamond_charge_io *io)
{
    static const struct {
        unsigned int reg, mask, value;
    } guards[] = {
        { DIAMOND_CHG_VDD_SAFE, 0x1f, 9 }, /* stock 4225mV */
        { DIAMOND_CHG_IBAT_SAFE, 0x0f, 15 }, /* stock 1440mA hardware ceiling */
        { DIAMOND_CHG_VIN_MIN, 0x1f, 0 }, /* stock4225 quantizes to4200mV */
        { DIAMOND_CHG_TIMER_EN, 0x80, 0x80 },
        { DIAMOND_CHG_TIMER, 0x7f, 57 }, /* (232/4)-1 */
        { DIAMOND_BAT_BPD, 0x03, 0x01 }, /* captured bpd_id */
        { DIAMOND_BAT_VREF, 0xc0, 0xc0 },
        { DIAMOND_BAT_BTC, 0x83, 0x82 }, /* enabled,25%hot,80%cold */
        { DIAMOND_BAT_OVERRIDE, 0x3f, 0 }, /* reject comparator override */
    };
    unsigned int i, actual;
    int ret;

    for (i = 0; i < sizeof(guards) / sizeof(guards[0]); i++) {
        ret = io->read(io->context, guards[i].reg, &actual);
        if (ret)
            return ret;
        if ((actual & guards[i].mask) != guards[i].value)
            return -EIO;
    }
    return 0;
}

static inline int diamond_charge_verify_target(const struct diamond_charge_io *io,
                                               unsigned int ibat_ma, unsigned int voltage_mv)
{
    unsigned int actual;
    int ret;

    if (ibat_ma < 90 || ibat_ma > 450 || ibat_ma % 90 ||
        (voltage_mv != 4100 && voltage_mv != 4200))
        return -EINVAL;
    ret = diamond_charge_verify(io);
    if (ret)
        return ret;
    ret = io->read(io->context, DIAMOND_CHG_VDD_MAX, &actual);
    if (ret)
        return ret;
    if ((actual & 0x1f) != (voltage_mv - 4000) / 25)
        return -EIO;
    ret = io->read(io->context, DIAMOND_CHG_IBAT_MAX, &actual);
    if (ret)
        return ret;
    return (actual & 0x0f) == ibat_ma / 90 - 1 ? 0 : -EIO;
}

static inline int diamond_charge_verify_enabled(const struct diamond_charge_io *io,
                                                unsigned int ibat_ma, unsigned int voltage_mv)
{
    unsigned int control;
    int ret = diamond_charge_verify_target(io, ibat_ma, voltage_mv);

    if (ret)
        return ret;
    ret = io->read(io->context, DIAMOND_CHG_CTRL, &control);
    if (ret)
        return ret;
    return (control & DIAMOND_CHG_MASK) == DIAMOND_CHG_ENABLE ? 0 : -EIO;
}

static inline int diamond_charge_configure(const struct diamond_charge_io *io)
{
    static const struct {
        unsigned int reg, mask, value;
    } settings[] = {
        { DIAMOND_BAT_BPD, 0x03, 0x01 },
        { DIAMOND_BAT_VREF, 0xc0, 0xc0 },
        { DIAMOND_BAT_BTC, 0x83, 0x82 },
        { DIAMOND_CHG_VDD_SAFE, 0x1f, 9 },
        { DIAMOND_CHG_VDD_MAX, 0x1f, 8 },
        { DIAMOND_CHG_IBAT_SAFE, 0x0f, 15 },
        { DIAMOND_CHG_IBAT_MAX, 0x0f, 0 },
        { DIAMOND_CHG_VIN_MIN, 0x1f, 0 },
        { DIAMOND_CHG_TIMER_EN, 0x80, 0 },
        { DIAMOND_CHG_TIMER, 0x7f, 57 },
        { DIAMOND_CHG_TIMER_EN, 0x80, 0x80 },
        { DIAMOND_CHG_BOOT_DONE, 0x80, 0x80 },
    };
    unsigned int i;
    int ret = diamond_charge_disable(io);

    if (ret)
        goto fail;
    for (i = 0; i < sizeof(settings) / sizeof(settings[0]); i++) {
        ret = diamond_charge_set(io, settings[i].reg, settings[i].mask, settings[i].value);
        if (ret)
            goto fail;
    }
    ret = diamond_charge_verify_target(io, 90, 4200);
    if (!ret)
        return 0;
fail:
    /* Never restore an old enabled state after a failed transaction. */
    diamond_charge_disable(io);
    return ret;
}

static inline int diamond_charge_enable(const struct diamond_charge_io *io,
                                        unsigned int ibat_ma, unsigned int voltage_mv)
{
    int ret;
    if (ibat_ma < 90 || ibat_ma > 450 || ibat_ma % 90 ||
        (voltage_mv != 4100 && voltage_mv != 4200)) {
        diamond_charge_disable(io);
        return -EINVAL;
    }
    ret = diamond_charge_disable(io);
    if (ret)
        goto fail;
    ret = diamond_charge_set(io, DIAMOND_CHG_VDD_MAX, 0x1f, (voltage_mv - 4000) / 25);
    if (ret)
        goto fail;
    ret = diamond_charge_set(io, DIAMOND_CHG_IBAT_MAX, 0x0f, ibat_ma / 90 - 1);
    if (ret)
        goto fail;
    ret = diamond_charge_verify_target(io, ibat_ma, voltage_mv);
    if (ret)
        goto fail;
    /* USB/reset/suspend may arrive while sleeping regmap operations run. */
    if (!io->may_enable || !io->may_enable(io->context)) {
        ret = -EAGAIN;
        goto fail;
    }
    ret = diamond_charge_set(io, DIAMOND_CHG_CTRL, DIAMOND_CHG_MASK, DIAMOND_CHG_ENABLE);
    if (!ret)
        ret = diamond_charge_verify_enabled(io, ibat_ma, voltage_mv);
    if (!ret && io->may_enable(io->context))
        return 0;
    if (!ret)
        ret = -EAGAIN;
fail:
    diamond_charge_disable(io);
    return ret;
}
#endif
