/* SPDX-License-Identifier: GPL-2.0-only */
#define DIAMOND_CHARGE_HOST_TEST
#include "pm8916-charge-policy.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

struct fake_pmic {
    unsigned int regs[0x1700];
    unsigned int calls;
    unsigned int fail_at;
    unsigned int fail_after_write;
    unsigned int enable_writes;
    unsigned int permit_calls;
    unsigned int reject_permit;
    unsigned int corrupt_read_at;
    unsigned int corrupted_reads;
};

static int fake_read(void *context, unsigned int reg, unsigned int *value)
{
    struct fake_pmic *fake = context;
    assert(reg < 0x1700);
    fake->calls++;
    if (fake->calls == fake->fail_at)
        return -EIO;
    *value = fake->regs[reg];
    if (fake->calls == fake->corrupt_read_at) {
        *value ^= 0xff;
        fake->corrupted_reads++;
    }
    return 0;
}

static int fake_update(void *context, unsigned int reg, unsigned int mask, unsigned int value)
{
    struct fake_pmic *fake = context;
    assert(reg < 0x1700);
    assert((value & ~mask) == 0);
    fake->calls++;
    if (fake->calls == fake->fail_at && !fake->fail_after_write)
        return -EIO;
    fake->regs[reg] = (fake->regs[reg] & ~mask) | value;
    if (reg == DIAMOND_CHG_CTRL && value == DIAMOND_CHG_ENABLE) {
        fake->enable_writes++;
        assert((fake->regs[DIAMOND_CHG_TIMER_EN] & 0x80) != 0);
        assert((fake->regs[DIAMOND_CHG_TIMER] & 0x7f) == 57);
        assert((fake->regs[DIAMOND_BAT_BTC] & 0x83) == 0x82);
        assert((fake->regs[DIAMOND_BAT_OVERRIDE] & 0x3f) == 0);
        assert(fake->regs[DIAMOND_CHG_IBAT_MAX] <= 4);
        assert(fake->regs[DIAMOND_CHG_VDD_MAX] <= 8);
    }
    if (fake->calls == fake->fail_at)
        return -EIO;
    return 0;
}

static int fake_permit(void *context)
{
    struct fake_pmic *fake = context;
    fake->permit_calls++;
    return fake->permit_calls != fake->reject_permit;
}

static struct diamond_charge_io io_for(struct fake_pmic *fake)
{
    struct diamond_charge_io io = { fake, fake_read, fake_update, fake_permit };
    return io;
}

static void initial(struct fake_pmic *fake)
{
    memset(fake, 0, sizeof(*fake));
    /* The bootloader may leave charging enabled. Configuration must first
     * disable it and may never restore that state following a fault.
     */
    fake->regs[DIAMOND_CHG_CTRL] = 0xa0;
}

static void assert_disabled(const struct fake_pmic *fake)
{
    assert((fake->regs[DIAMOND_CHG_CTRL] & DIAMOND_CHG_MASK) == DIAMOND_CHG_FORCE_BAT);
    assert((fake->regs[DIAMOND_CHG_CTRL] & 0x20) == 0x20);
}

static void temperature_tests(void)
{
    unsigned int i;
    int mv, temperature, previous = 1000;
    for (i = 0; i < sizeof(diamond_batt_therm) / sizeof(diamond_batt_therm[0]); i++) {
        assert(diamond_batt_temperature(diamond_batt_therm[i].mv, &temperature) == 0);
        assert(temperature == diamond_batt_therm[i].decic);
    }
    assert(diamond_batt_temperature(866, &temperature) == 0 && temperature == 250);
    assert(diamond_batt_temperature(1097, &temperature) == 0 && temperature == 100);
    assert(diamond_batt_temperature(631, &temperature) == 0 && temperature == 450);
    assert(diamond_batt_temperature(548, &temperature) == 0 && temperature == 550);
    for (mv = 203; mv <= 1642; mv++) {
        assert(diamond_batt_temperature(mv, &temperature) == 0);
        assert(temperature <= previous);
        previous = temperature;
    }
    for (mv = -1; mv <= 2000000; mv += 10000)
        assert(diamond_batt_temperature(mv, &temperature) != 0);
    assert(diamond_batt_temperature(0, &temperature) != 0);
    assert(diamond_batt_temperature(1800, &temperature) != 0);
    assert(diamond_batt_temperature(866000, &temperature) != 0);
}

static struct diamond_charge_sample valid_sample(void)
{
    struct diamond_charge_sample sample = {
        .valid = 1, .battery_present = 1, .usb_present = 1,
        .hardware_temperature_ok = 1, .battery_uv = 3800000,
        .id_ohms = 100000, .temperature_decic = 250, .usb_budget_ma = 500
    };
    return sample;
}

static void decision_tests(void)
{
    struct diamond_charge_sample sample;
    struct diamond_charge_target target;
    unsigned int budget;
    int temperature;
    for (budget = 0; budget <= 1000; budget++) {
        for (temperature = -300; temperature <= 790; temperature++) {
            sample = valid_sample();
            sample.usb_budget_ma = budget;
            sample.temperature_decic = temperature;
            target = diamond_charge_decide(&sample);
            if (target.reason == DIAMOND_CHARGE_ALLOWED) {
                assert(temperature > 0 && temperature < 550);
                assert(target.ibat_ma >= 90 && target.ibat_ma <= 450);
                assert(target.ibat_ma <= budget && target.ibat_ma % 90 == 0);
                if (temperature < 100 || temperature >= 450) {
                    assert(target.ibat_ma <= 360);
                    assert(target.voltage_mv == 4100);
                } else {
                    assert(target.voltage_mv == 4200);
                }
            } else {
                assert(budget < 90 || temperature <= 0 || temperature >= 550);
            }
        }
    }
    sample = valid_sample();
    sample.valid = 0;
    assert(diamond_charge_decide(&sample).reason == DIAMOND_CHARGE_BAD_SENSOR);
    sample = valid_sample(); sample.battery_present = 0;
    assert(diamond_charge_decide(&sample).reason == DIAMOND_CHARGE_NO_BATTERY);
    for (temperature = 0; temperature < 250000; temperature += 1000) {
        sample = valid_sample(); sample.id_ohms = temperature;
        target = diamond_charge_decide(&sample);
        assert((target.reason == DIAMOND_CHARGE_ALLOWED) == (temperature >= 95000 && temperature <= 105000));
    }
    sample = valid_sample(); sample.usb_present = 0;
    assert(diamond_charge_decide(&sample).reason == DIAMOND_CHARGE_NO_USB);
    sample = valid_sample(); sample.hardware_temperature_ok = 0;
    assert(diamond_charge_decide(&sample).reason == DIAMOND_CHARGE_PMIC_THERMAL);
    sample = valid_sample(); sample.usb_overtemperature = 1;
    assert(diamond_charge_decide(&sample).reason == DIAMOND_CHARGE_PMIC_THERMAL);
    sample = valid_sample(); sample.charger_failed = 1;
    assert(diamond_charge_decide(&sample).reason == DIAMOND_CHARGE_PMIC_FAULT);
    sample = valid_sample(); sample.elapsed_seconds = 232 * 60;
    assert(diamond_charge_decide(&sample).reason == DIAMOND_CHARGE_TIMER);
    sample.elapsed_seconds--;
    assert(diamond_charge_decide(&sample).reason == DIAMOND_CHARGE_ALLOWED);
    sample = valid_sample(); sample.battery_uv = 4200000;
    assert(diamond_charge_decide(&sample).reason == DIAMOND_CHARGE_VOLTAGE);
    /* The 3.45 V fuel-gauge empty point is not a charging interlock. */
    sample = valid_sample(); sample.battery_uv = 3449999;
    assert(diamond_charge_decide(&sample).reason == DIAMOND_CHARGE_ALLOWED);
    sample.battery_uv = 3450000;
    assert(diamond_charge_decide(&sample).reason == DIAMOND_CHARGE_ALLOWED);
    sample = valid_sample(); sample.temperature_decic = 450; sample.battery_uv = 4100000;
    assert(diamond_charge_decide(&sample).reason == DIAMOND_CHARGE_VOLTAGE);
}

/* Reproduce the reported sample, then exercise the unchanged eligibility
 * guards at the same voltage. These are host decisions, not a PMIC test. */
static void discharged_battery_tests(void)
{
    struct diamond_charge_sample sample = valid_sample();
    struct diamond_charge_target target;
    struct fake_pmic fake;
    struct diamond_charge_io io = io_for(&fake);
    sample.battery_uv = 3171513;
    sample.temperature_decic = 210;
    target = diamond_charge_decide(&sample);
    assert(target.reason == DIAMOND_CHARGE_ALLOWED);
    assert(target.ibat_ma == 450 && target.voltage_mv == 4200);
    initial(&fake);
    assert(diamond_charge_configure(&io) == 0);
    assert(diamond_charge_enable(&io, target.ibat_ma, target.voltage_mv) == 0);
    assert(diamond_charge_verify_enabled(&io, target.ibat_ma, target.voltage_mv) == 0);
    assert(diamond_charge_disable(&io) == 0);
    assert_disabled(&fake);

    sample.usb_budget_ma = 100;
    target = diamond_charge_decide(&sample);
    assert(target.reason == DIAMOND_CHARGE_ALLOWED && target.ibat_ma == 90);
    sample.usb_budget_ma = 2;
    assert(diamond_charge_decide(&sample).reason == DIAMOND_CHARGE_USB_BUDGET);
    sample.usb_budget_ma = 500;
    sample.temperature_decic = 50;
    target = diamond_charge_decide(&sample);
    assert(target.reason == DIAMOND_CHARGE_ALLOWED && target.ibat_ma == 360 && target.voltage_mv == 4100);
    sample.temperature_decic = 550;
    assert(diamond_charge_decide(&sample).reason == DIAMOND_CHARGE_TEMPERATURE);
    sample.temperature_decic = 210;
    sample.hardware_temperature_ok = 0;
    assert(diamond_charge_decide(&sample).reason == DIAMOND_CHARGE_PMIC_THERMAL);
    sample.hardware_temperature_ok = 1;
    sample.usb_overtemperature = 1;
    assert(diamond_charge_decide(&sample).reason == DIAMOND_CHARGE_PMIC_THERMAL);
    sample.usb_overtemperature = 0;
    sample.charger_failed = 1;
    assert(diamond_charge_decide(&sample).reason == DIAMOND_CHARGE_PMIC_FAULT);
    sample.charger_failed = 0;
    sample.elapsed_seconds = DIAMOND_CHG_TIMER_SECONDS;
    assert(diamond_charge_decide(&sample).reason == DIAMOND_CHARGE_TIMER);
    sample.elapsed_seconds = 0;
    sample.id_ohms = 75000;
    assert(diamond_charge_decide(&sample).reason == DIAMOND_CHARGE_BAD_ID);
    sample.id_ohms = 100000;
    sample.battery_present = 0;
    assert(diamond_charge_decide(&sample).reason == DIAMOND_CHARGE_NO_BATTERY);
    sample.battery_present = 1;
    sample.usb_present = 0;
    assert(diamond_charge_decide(&sample).reason == DIAMOND_CHARGE_NO_USB);
    sample.usb_present = 1;
    sample.valid = 0;
    assert(diamond_charge_decide(&sample).reason == DIAMOND_CHARGE_BAD_SENSOR);
    sample.valid = 1;
    sample.battery_uv = 0;
    assert(diamond_charge_decide(&sample).reason == DIAMOND_CHARGE_BAD_SENSOR);
    sample.battery_uv = -1;
    assert(diamond_charge_decide(&sample).reason == DIAMOND_CHARGE_BAD_SENSOR);
    puts("reported 3171513 uV regression and retained charging guards passed");
}

static void register_tests(void)
{
    static const struct { unsigned int reg, bit; } critical[] = {
        { DIAMOND_CHG_VDD_SAFE, 1 }, { DIAMOND_CHG_IBAT_SAFE, 1 },
        { DIAMOND_CHG_VIN_MIN, 1 }, { DIAMOND_CHG_TIMER_EN, 0x80 },
        { DIAMOND_CHG_TIMER, 1 }, { DIAMOND_BAT_BPD, 1 },
        { DIAMOND_BAT_VREF, 0x80 }, { DIAMOND_BAT_BTC, 0x80 },
        { DIAMOND_BAT_OVERRIDE, 1 }, { DIAMOND_CHG_VDD_MAX, 1 },
        { DIAMOND_CHG_IBAT_MAX, 1 }, { DIAMOND_CHG_CTRL, 0x80 },
    };
    struct fake_pmic fake;
    struct diamond_charge_io io = io_for(&fake);
    unsigned int initial_calls, enable_calls, n, after;
    int ret;
    initial(&fake);
    assert(diamond_charge_configure(&io) == 0);
    initial_calls = fake.calls;
    assert_disabled(&fake);
    assert(fake.enable_writes == 0);
    for (after = 0; after <= 1; after++) {
        for (n = 1; n <= initial_calls; n++) {
            initial(&fake);
            fake.fail_at = n;
            fake.fail_after_write = after;
            ret = diamond_charge_configure(&io);
            assert(ret != 0);
            assert_disabled(&fake);
            assert(fake.enable_writes == 0);
        }
    }
    for (n = 1; n <= initial_calls; n++) {
        initial(&fake);
        fake.corrupt_read_at = n;
        ret = diamond_charge_configure(&io);
        assert((ret != 0) == (fake.corrupted_reads != 0));
        assert_disabled(&fake);
        assert(fake.enable_writes == 0);
    }
    initial(&fake);
    assert(diamond_charge_configure(&io) == 0);
    fake.calls = 0;
    assert(diamond_charge_enable(&io, 450, 4200) == 0);
    enable_calls = fake.calls;
    assert((fake.regs[DIAMOND_CHG_CTRL] & DIAMOND_CHG_MASK) == DIAMOND_CHG_ENABLE);
    assert(fake.regs[DIAMOND_CHG_IBAT_MAX] == 4);
    assert(fake.regs[DIAMOND_CHG_VDD_MAX] == 8);
    for (after = 0; after <= 1; after++) {
        for (n = 1; n <= enable_calls; n++) {
            initial(&fake);
            assert(diamond_charge_configure(&io) == 0);
            fake.calls = 0;
            fake.fail_at = n;
            fake.fail_after_write = after;
            ret = diamond_charge_enable(&io, 450, 4200);
            assert(ret != 0);
            assert_disabled(&fake);
        }
    }
    for (n = 1; n <= enable_calls; n++) {
        initial(&fake);
        assert(diamond_charge_configure(&io) == 0);
        fake.calls = 0;
        fake.corrupt_read_at = n;
        ret = diamond_charge_enable(&io, 450, 4200);
        assert((ret != 0) == (fake.corrupted_reads != 0));
        if (!ret)
            assert(diamond_charge_disable(&io) == 0);
        assert_disabled(&fake);
    }
    /* Simulate an operational/protection register changing after a good
     * enable. The same helper used by each active driver poll must detect
     * every change, including VDD_MAX and IBAT_MAX, before the driver can
     * retain an enabled state with stale cached targets.
     */
    for (n = 0; n < sizeof(critical) / sizeof(critical[0]); n++) {
        initial(&fake);
        assert(diamond_charge_configure(&io) == 0);
        assert(diamond_charge_enable(&io, 450, 4200) == 0);
        fake.regs[critical[n].reg] ^= critical[n].bit;
        assert(diamond_charge_verify_enabled(&io, 450, 4200) != 0);
        assert(diamond_charge_disable(&io) == 0);
        assert_disabled(&fake);
    }
    /* Budget can be withdrawn before the final write, or immediately after
     * it. Both paths must leave disabled control before returning.
     */
    for (n = 1; n <= 2; n++) {
        initial(&fake);
        assert(diamond_charge_configure(&io) == 0);
        fake.reject_permit = n;
        assert(diamond_charge_enable(&io, 450, 4200) == -EAGAIN);
        assert_disabled(&fake);
    }
    for (n = 0; n <= 1000; n++) {
        if (n >= 90 && n <= 450 && n % 90 == 0)
            continue;
        initial(&fake);
        assert(diamond_charge_configure(&io) == 0);
        assert(diamond_charge_enable(&io, n, 4200) == -EINVAL);
        assert_disabled(&fake);
        assert(fake.enable_writes == 0);
    }
    initial(&fake);
    fake.regs[DIAMOND_BAT_OVERRIDE] = 0x2a;
    assert(diamond_charge_configure(&io) != 0);
    assert_disabled(&fake);
    assert(fake.regs[DIAMOND_BAT_OVERRIDE] == 0x2a);
    initial(&fake);
    assert(diamond_charge_configure(&io) == 0);
    fake.regs[DIAMOND_CHG_TIMER_EN] = 0;
    assert(diamond_charge_enable(&io, 450, 4200) != 0);
    assert_disabled(&fake);
    initial(&fake);
    assert(diamond_charge_configure(&io) == 0);
    assert(diamond_charge_enable(&io, 360, 4100) == 0);
    assert(fake.regs[DIAMOND_CHG_IBAT_MAX] == 3);
    assert(fake.regs[DIAMOND_CHG_VDD_MAX] == 4);
    assert(diamond_charge_disable(&io) == 0);
    assert_disabled(&fake);
    printf("all %u configure and %u enable I/O failure positions, before/after writes, disabled safely\n", initial_calls, enable_calls);
    puts("readback corruption and all 12 live protection/target/control mutations rejected");
}

int main(void)
{
    temperature_tests();
    decision_tests();
    discharged_battery_tests();
    register_tests();
    puts("83 exact thermistor points, bounded interpolation, 1092091 temperature/current decisions passed");
    return 0;
}
