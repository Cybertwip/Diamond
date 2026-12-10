// SPDX-License-Identifier: GPL-2.0-only
/*
 * Alcatel 9006W PM8916 telemetry and captured-cell charging policy.
 *
 * Register meanings are from this board's GPL qpnp-linear-charger and
 * qpnp-power-on drivers. ADC wiring/scaling is verified against captured DT.
 * Charging requires the captured TCP032B2 profile, a matching measured ID,
 * calibrated thermistor/voltage samples, intact hardware protection, and an
 * actual USB gadget current budget. Missing readings and faults disable the
 * charger. There is no state-of-charge estimate or Android charger HAL.
 */
#include <linux/bitops.h>
#include <linux/device.h>
#include <linux/devm-helpers.h>
#include <linux/iio/consumer.h>
#include <linux/math64.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/of.h>
#include <linux/platform_device.h>
#include <linux/pm.h>
#include <linux/power/diamond-pixi7-charger.h>
#include <linux/power_supply.h>
#include <linux/regmap.h>
#include <linux/slab.h>
#include <linux/spinlock.h>
#include <linux/timekeeping.h>
#include <linux/workqueue.h>

#include "pm8916-charge-policy.h"

#define PM8916_CHGR_RT_STS	0x1010
#define PM8916_BAT_PRESENT	0x1208
#define PM8916_BAT_TEMP		0x1209
#define PM8916_USB_RT_STS		0x1310
#define PM8916_PON_REV2		0x0801
#define PM8916_PON_REASON		0x0808
#define PM8916_POFF_REASON	0x080c
#define PM8916_WARM_REASON	0x080a
#define PM8916_PS_HOLD_CTL	0x085a
#define PM8916_PS_HOLD_CTL2	0x085b

struct diamond_power {
	struct device *dev;
	struct regmap *regmap;
	struct iio_channel *vbat;
	struct iio_channel *batt_id;
	struct iio_channel *batt_therm;
	struct power_supply *battery;
	struct power_supply *usb;
	struct delayed_work poll;
	struct mutex policy_lock;
	struct diamond_charge_io charge_io;
	unsigned int usb_budget_ma;
	unsigned int usb_generation;
	unsigned int sampled_generation;
	unsigned int programmed_ibat_ma;
	unsigned int target_mv;
	unsigned int voltage_hold_mv;
	unsigned int elapsed_seconds;
	u64 started_at_seconds;
	bool session_started;
	bool io_fault;
	bool stopping;
	bool temperature_valid;
	int temperature_decic;
	int therm_mv;
	int control_enabled; /* -1 unknown; this is not measured battery current */
	int policy_reason;
	int last_error;
	u32 id_pullup_ohms;
	u32 id_reference_uv;
	u8 pon_reason;
	u8 poff_reason[2];
	u8 warm_reason[2];
};

/* vbus_draw runs in USB IRQ context. It only updates the budget and queues
 * work; all sleeping SPMI/IIO operations stay in the policy worker. The
 * lock also prevents a callback from keeping a pointer after driver removal.
 */
static DEFINE_SPINLOCK(diamond_usb_lock);
static struct diamond_power *diamond_usb_power;
static unsigned int diamond_usb_budget_ma;
static unsigned int diamond_usb_generation;

int diamond_pixi7_usb_current(unsigned int ma)
{
	struct diamond_power *power;
	unsigned long flags;

	spin_lock_irqsave(&diamond_usb_lock, flags);
	/* Preserve real callbacks while ADC dependencies defer probe. No
	 * callback means no budget; reset/suspend/disconnect replace it.
	 */
	diamond_usb_budget_ma = min(ma, 500U);
	diamond_usb_generation++;
	power = diamond_usb_power;
	if (power) {
		power->usb_budget_ma = diamond_usb_budget_ma;
		power->usb_generation = diamond_usb_generation;
		if (!power->stopping)
			mod_delayed_work(system_wq, &power->poll, 0);
	}
	spin_unlock_irqrestore(&diamond_usb_lock, flags);
	return 0;
}
EXPORT_SYMBOL_GPL(diamond_pixi7_usb_current);

static int diamond_charge_read(void *context, unsigned int reg, unsigned int *value)
{
	struct diamond_power *power = context;

	return regmap_read(power->regmap, reg, value);
}

static int diamond_charge_update(void *context, unsigned int reg, unsigned int mask,
				 unsigned int value)
{
	struct diamond_power *power = context;

	return regmap_update_bits(power->regmap, reg, mask, value);
}

static int diamond_charge_may_enable(void *context)
{
	struct diamond_power *power = context;
	unsigned long flags;
	bool allowed;

	spin_lock_irqsave(&diamond_usb_lock, flags);
	allowed = diamond_usb_power == power && !power->stopping &&
		power->usb_generation == power->sampled_generation;
	spin_unlock_irqrestore(&diamond_usb_lock, flags);
	return allowed;
}

static int diamond_disable_charging(struct diamond_power *power)
{
	int ret = diamond_charge_disable(&power->charge_io);

	power->control_enabled = ret ? -1 : 0;
	if (ret) {
		power->last_error = ret;
		power->io_fault = true;
		power->policy_reason = DIAMOND_CHARGE_IO_FAULT;
	}
	return ret;
}

static int diamond_read(struct diamond_power *power, unsigned int reg,
			unsigned int *value)
{
	return regmap_read(power->regmap, reg, value);
}

static int diamond_temperature(struct diamond_power *power, int *mv, int *decic);

static enum power_supply_property diamond_battery_props[] = {
	POWER_SUPPLY_PROP_PRESENT,
	POWER_SUPPLY_PROP_STATUS,
	POWER_SUPPLY_PROP_HEALTH,
	POWER_SUPPLY_PROP_VOLTAGE_NOW,
	POWER_SUPPLY_PROP_CHARGE_TYPE,
	POWER_SUPPLY_PROP_TEMP,
};

static int diamond_battery_get(struct power_supply *psy,
			       enum power_supply_property property,
			       union power_supply_propval *value)
{
	struct diamond_power *power = power_supply_get_drvdata(psy);
	unsigned int present, charger, usb, temp;
	int ret, mv;

	if (property == POWER_SUPPLY_PROP_VOLTAGE_NOW) {
		/* qcom-spmi-vadc SCALE_DEFAULT absolute output is microvolts. */
		ret = iio_read_channel_processed(power->vbat, &value->intval);
		return ret < 0 ? ret : 0;
	}
	if (property == POWER_SUPPLY_PROP_TEMP)
		return diamond_temperature(power, &mv, &value->intval);
	if (property == POWER_SUPPLY_PROP_HEALTH) {
		ret = diamond_read(power, PM8916_BAT_TEMP, &temp);
		if (ret)
			return ret;
		/* Report the PMIC's existing thermal comparator state only. */
		value->intval = (temp & BIT(6)) ? POWER_SUPPLY_HEALTH_OVERHEAT :
			!(temp & GENMASK(7, 6)) ? POWER_SUPPLY_HEALTH_COLD :
			POWER_SUPPLY_HEALTH_GOOD;
		return 0;
	}
	ret = diamond_read(power, PM8916_BAT_PRESENT, &present);
	if (ret)
		return ret;
	if (property == POWER_SUPPLY_PROP_PRESENT) {
		value->intval = !!(present & BIT(7));
		return 0;
	}
	ret = diamond_read(power, PM8916_CHGR_RT_STS, &charger);
	if (ret)
		return ret;
	if (property == POWER_SUPPLY_PROP_CHARGE_TYPE) {
		value->intval = (present & BIT(7)) && (charger & BIT(5)) ?
			POWER_SUPPLY_CHARGE_TYPE_FAST : POWER_SUPPLY_CHARGE_TYPE_NONE;
		return 0;
	}
	if (property != POWER_SUPPLY_PROP_STATUS)
		return -EINVAL;
	ret = diamond_read(power, PM8916_USB_RT_STS, &usb);
	if (ret)
		return ret;
	if (!(present & BIT(7)))
		value->intval = POWER_SUPPLY_STATUS_UNKNOWN;
	else if ((usb & BIT(1)) && (charger & BIT(5)))
		value->intval = POWER_SUPPLY_STATUS_CHARGING;
	else if (usb & BIT(1))
		value->intval = POWER_SUPPLY_STATUS_NOT_CHARGING;
	else
		value->intval = POWER_SUPPLY_STATUS_DISCHARGING;
	return 0;
}

static enum power_supply_property diamond_usb_props[] = {
	POWER_SUPPLY_PROP_ONLINE,
};

static int diamond_usb_get(struct power_supply *psy,
			   enum power_supply_property property,
			   union power_supply_propval *value)
{
	struct diamond_power *power = power_supply_get_drvdata(psy);
	unsigned int usb;
	int ret;

	if (property != POWER_SUPPLY_PROP_ONLINE)
		return -EINVAL;
	ret = diamond_read(power, PM8916_USB_RT_STS, &usb);
	if (!ret)
		value->intval = !!(usb & BIT(1));
	return ret;
}

static const struct power_supply_desc diamond_battery_desc = {
	.name = "pm8916-battery",
	.type = POWER_SUPPLY_TYPE_BATTERY,
	.properties = diamond_battery_props,
	.num_properties = ARRAY_SIZE(diamond_battery_props),
	.get_property = diamond_battery_get,
};

static const struct power_supply_desc diamond_usb_desc = {
	.name = "pm8916-usb",
	.type = POWER_SUPPLY_TYPE_USB,
	.properties = diamond_usb_props,
	.num_properties = ARRAY_SIZE(diamond_usb_props),
	.get_property = diamond_usb_get,
};

static int diamond_battery_id_uv(struct diamond_power *power, int *uv)
{
	int mv, ret;

	/* VADC ratiometric graph uses 1800 mV, unlike its absolute uV graph. */
	ret = iio_read_channel_processed(power->batt_id, &mv);
	if (ret < 0)
		return ret;
	if (mv < 0 || mv >= power->id_reference_uv / 1000)
		return -ENODATA;
	*uv = mv * 1000;
	return 0;
}

static int diamond_battery_id_value(struct diamond_power *power, int *ohms)
{
	int uv, ret = diamond_battery_id_uv(power, &uv);

	if (ret)
		return ret;
	if (!uv)
		return -ENODATA;
	*ohms = div_u64((u64)power->id_pullup_ohms * uv,
		       power->id_reference_uv - uv);
	return 0;
}

static int diamond_temperature(struct diamond_power *power, int *mv, int *decic)
{
	int ret = iio_read_channel_processed(power->batt_therm, mv);

	if (ret < 0)
		return ret;
	return diamond_batt_temperature(*mv, decic);
}

static int diamond_sample(struct diamond_power *power, struct diamond_charge_sample *sample)
{
	unsigned int present, usb, charger, temp;
	unsigned long flags;
	int ret;

	spin_lock_irqsave(&diamond_usb_lock, flags);
	sample->usb_budget_ma = power->usb_budget_ma;
	power->sampled_generation = power->usb_generation;
	spin_unlock_irqrestore(&diamond_usb_lock, flags);
	ret = diamond_read(power, PM8916_BAT_PRESENT, &present);
	if (ret)
		return ret;
	ret = diamond_read(power, PM8916_USB_RT_STS, &usb);
	if (ret)
		return ret;
	ret = diamond_read(power, PM8916_CHGR_RT_STS, &charger);
	if (ret)
		return ret;
	ret = diamond_read(power, PM8916_BAT_TEMP, &temp);
	if (ret)
		return ret;
	sample->battery_present = !!(present & BIT(7));
	sample->usb_present = !!(usb & BIT(1));
	sample->hardware_temperature_ok = (temp & GENMASK(7, 6)) == BIT(7);
	sample->usb_overtemperature = !!(usb & BIT(4));
	sample->charger_failed = !!(charger & BIT(6));
	ret = iio_read_channel_processed(power->vbat, &sample->battery_uv);
	if (ret < 0)
		return ret;
	ret = diamond_battery_id_value(power, &sample->id_ohms);
	if (ret)
		return ret;
	ret = diamond_temperature(power, &power->therm_mv, &sample->temperature_decic);
	if (ret)
		return ret;
	sample->valid = 1;
	return 0;
}

static void diamond_charging_step(struct diamond_power *power)
{
	struct diamond_charge_sample sample = {};
	struct diamond_charge_target target;
	u64 now = ktime_get_boottime_seconds();
	int ret;

	power->temperature_valid = false;
	if (READ_ONCE(power->stopping)) {
		power->policy_reason = DIAMOND_CHARGE_SUSPENDED;
		diamond_disable_charging(power);
		return;
	}
	if (power->io_fault) {
		power->policy_reason = DIAMOND_CHARGE_IO_FAULT;
		diamond_disable_charging(power);
		return;
	}
	ret = diamond_sample(power, &sample);
	power->last_error = ret;
	if (ret) {
		power->policy_reason = DIAMOND_CHARGE_BAD_SENSOR;
		diamond_disable_charging(power);
		return;
	}
	power->temperature_valid = true;
	power->temperature_decic = sample.temperature_decic;
	if (!sample.usb_present) {
		power->session_started = false;
		power->elapsed_seconds = 0;
		power->voltage_hold_mv = 0;
	}
	if (power->session_started)
		power->elapsed_seconds = min_t(u64, now - power->started_at_seconds, UINT_MAX);
	sample.elapsed_seconds = power->elapsed_seconds;
	target = diamond_charge_decide(&sample);
	/* Once the conservative voltage target is reached, avoid repeated
	 * enable/disable cycling. A real unplug clears the hold; leaving a
	 * cool/warm zone can permit the higher captured normal-temperature cap.
	 */
	if (target.reason == DIAMOND_CHARGE_VOLTAGE && target.voltage_mv)
		power->voltage_hold_mv = target.voltage_mv;
	if (target.reason == DIAMOND_CHARGE_ALLOWED && power->voltage_hold_mv) {
		if (target.voltage_mv <= power->voltage_hold_mv)
			target.reason = DIAMOND_CHARGE_VOLTAGE;
		else
			power->voltage_hold_mv = 0;
	}
	power->policy_reason = target.reason;
	if (target.reason != DIAMOND_CHARGE_ALLOWED) {
		diamond_disable_charging(power);
		return;
	}
	if (!diamond_charge_may_enable(power)) {
		power->policy_reason = DIAMOND_CHARGE_USB_BUDGET;
		diamond_disable_charging(power);
		return;
	}
	if (power->control_enabled == 1 && power->programmed_ibat_ma == target.ibat_ma &&
	    power->target_mv == target.voltage_mv) {
		/* Do not reset the hardware timer on every poll. Keep verifying its
		 * enable and all protection registers while charging is active.
		 */
		ret = diamond_charge_verify_enabled(&power->charge_io,
						   target.ibat_ma, target.voltage_mv);
	} else {
		ret = diamond_charge_enable(&power->charge_io, target.ibat_ma, target.voltage_mv);
	}
	if (ret) {
		power->last_error = ret;
		power->io_fault = ret != -EAGAIN;
		power->policy_reason = power->io_fault ? DIAMOND_CHARGE_IO_FAULT : DIAMOND_CHARGE_USB_BUDGET;
		diamond_disable_charging(power);
		return;
	}
	if (!diamond_charge_may_enable(power)) {
		power->policy_reason = DIAMOND_CHARGE_USB_BUDGET;
		diamond_disable_charging(power);
		return;
	}
	power->control_enabled = 1;
	power->programmed_ibat_ma = target.ibat_ma;
	power->target_mv = target.voltage_mv;
	if (!power->session_started) {
		power->session_started = true;
		power->started_at_seconds = now;
	}
}

static ssize_t battery_id_microvolts_show(struct device *dev,
					struct device_attribute *attr, char *buf)
{
	struct diamond_power *power = dev_get_drvdata(dev);
	int uv, ret = diamond_battery_id_uv(power, &uv);

	return ret ? ret : sysfs_emit(buf, "%d\n", uv);
}
static DEVICE_ATTR_RO(battery_id_microvolts);

static ssize_t battery_id_ohms_show(struct device *dev,
				  struct device_attribute *attr, char *buf)
{
	struct diamond_power *power = dev_get_drvdata(dev);
	u64 ohms;
	int uv, ret = diamond_battery_id_uv(power, &uv);

	if (ret)
		return ret;
	if (!uv)
		return -ENODATA;
	ohms = div_u64((u64)power->id_pullup_ohms * uv,
		       power->id_reference_uv - uv);
	return sysfs_emit(buf, "%llu\n", ohms);
}
static DEVICE_ATTR_RO(battery_id_ohms);

static ssize_t battery_therm_millivolts_show(struct device *dev,
					  struct device_attribute *attr, char *buf)
{
	struct diamond_power *power = dev_get_drvdata(dev);
	int mv, decic, ret = diamond_temperature(power, &mv, &decic);

	return ret ? ret : sysfs_emit(buf, "%d\n", mv);
}
static DEVICE_ATTR_RO(battery_therm_millivolts);

static ssize_t charging_policy_show(struct device *dev,
				   struct device_attribute *attr, char *buf)
{
	struct diamond_power *power = dev_get_drvdata(dev);
	unsigned long flags;
	unsigned int budget, generation;
	char temperature[16];
	ssize_t count;

	mutex_lock(&power->policy_lock);
	spin_lock_irqsave(&diamond_usb_lock, flags);
	budget = power->usb_budget_ma;
	generation = power->usb_generation;
	spin_unlock_irqrestore(&diamond_usb_lock, flags);
	if (power->temperature_valid)
		scnprintf(temperature, sizeof(temperature), "%d", power->temperature_decic);
	else
		strscpy(temperature, "unknown", sizeof(temperature));
	count = sysfs_emit(buf, "version=1 state=%s profile=tcp032b2_3240mah control_enabled=%d "
		"host_usb_budget_ma=%u programmed_ibat_ma=%u target_mv=%u "
		"temperature_decicelsius=%s timer_elapsed_seconds=%u timer_limit_seconds=%u last_error=%d "
		"usb_budget_generation=%u net_battery_current_measured=0\n",
		diamond_charge_reason_name(power->policy_reason), power->control_enabled,
		budget, power->programmed_ibat_ma, power->target_mv, temperature,
		power->elapsed_seconds, DIAMOND_CHG_TIMER_SECONDS, power->last_error, generation);
	mutex_unlock(&power->policy_lock);
	return count;
}
static DEVICE_ATTR_RO(charging_policy);

static ssize_t charger_registers_show(struct device *dev,
				     struct device_attribute *attr, char *buf)
{
	struct diamond_power *power = dev_get_drvdata(dev);
	static const unsigned int registers[] = {
		DIAMOND_CHG_CTRL, DIAMOND_CHG_VDD_MAX, DIAMOND_CHG_VDD_SAFE,
		DIAMOND_CHG_IBAT_MAX, DIAMOND_CHG_IBAT_SAFE, DIAMOND_CHG_VIN_MIN,
		DIAMOND_CHG_TIMER_EN, DIAMOND_CHG_TIMER, DIAMOND_BAT_BPD,
		DIAMOND_BAT_VREF, DIAMOND_BAT_BTC, DIAMOND_BAT_OVERRIDE,
		PM8916_CHGR_RT_STS, PM8916_BAT_PRESENT, PM8916_BAT_TEMP, PM8916_USB_RT_STS,
	};
	unsigned int i, value;
	ssize_t count = 0;
	int ret;

	mutex_lock(&power->policy_lock);
	for (i = 0; i < ARRAY_SIZE(registers); i++) {
		ret = diamond_read(power, registers[i], &value);
		if (ret) {
			count = ret;
			goto out;
		}
		count += sysfs_emit_at(buf, count, "%04x=%02x%c", registers[i], value,
				      i + 1 == ARRAY_SIZE(registers) ? '\n' : ' ');
	}
out:
	mutex_unlock(&power->policy_lock);
	return count;
}
static DEVICE_ATTR_RO(charger_registers);

static ssize_t boot_reasons_show(struct device *dev,
				struct device_attribute *attr, char *buf)
{
	struct diamond_power *power = dev_get_drvdata(dev);

	return sysfs_emit(buf, "pon=0x%02x poff=0x%02x%02x warm=0x%02x%02x\n",
		power->pon_reason, power->poff_reason[1], power->poff_reason[0],
		power->warm_reason[1], power->warm_reason[0]);
}
static DEVICE_ATTR_RO(boot_reasons);

static ssize_t ps_hold_control_show(struct device *dev,
				    struct device_attribute *attr, char *buf)
{
	struct diamond_power *power = dev_get_drvdata(dev);
	unsigned int revision, control, enable;
	int ret;

	ret = diamond_read(power, PM8916_PON_REV2, &revision);
	if (ret)
		return ret;
	ret = diamond_read(power, PM8916_PS_HOLD_CTL, &control);
	if (ret)
		return ret;
	ret = diamond_read(power, revision ? PM8916_PS_HOLD_CTL2 :
			   PM8916_PS_HOLD_CTL, &enable);
	if (ret)
		return ret;
	return sysfs_emit(buf, "type=%u enabled=%u revision=%u\n",
		control & 15, !!(enable & BIT(7)), revision);
}
static DEVICE_ATTR_RO(ps_hold_control);

static struct attribute *diamond_power_attrs[] = {
	&dev_attr_battery_id_microvolts.attr,
	&dev_attr_battery_id_ohms.attr,
	&dev_attr_battery_therm_millivolts.attr,
	&dev_attr_charging_policy.attr,
	&dev_attr_charger_registers.attr,
	&dev_attr_boot_reasons.attr,
	&dev_attr_ps_hold_control.attr,
	NULL,
};
ATTRIBUTE_GROUPS(diamond_power);

static void diamond_power_poll(struct work_struct *work)
{
	struct diamond_power *power = container_of(to_delayed_work(work),
						 struct diamond_power, poll);
	int previous;

	mutex_lock(&power->policy_lock);
	previous = power->policy_reason;
	diamond_charging_step(power);
	if (previous != power->policy_reason)
		dev_info(power->dev, "charging policy: %s (control=%d, error=%d)\n",
			diamond_charge_reason_name(power->policy_reason),
			power->control_enabled, power->last_error);
	mutex_unlock(&power->policy_lock);

	power_supply_changed(power->battery);
	power_supply_changed(power->usb);
	if (!READ_ONCE(power->stopping))
		schedule_delayed_work(&power->poll, HZ);
}

static int diamond_verify_pmic(struct diamond_power *power)
{
	static const unsigned int bases[] = { 0x1000, 0x1200, 0x1300, 0x1600 };
	unsigned int i, type, subtype;
	int ret;

	for (i = 0; i < ARRAY_SIZE(bases); i++) {
		ret = diamond_read(power, bases[i] + 4, &type);
		if (ret)
			return ret;
		ret = diamond_read(power, bases[i] + 5, &subtype);
		if (ret)
			return ret;
		if (type != 2 || subtype != 0x15 + i)
			return -ENODEV;
	}
	return 0;
}

static int diamond_power_probe(struct platform_device *pdev)
{
	struct power_supply_config cfg = {};
	struct device *dev = &pdev->dev;
	struct diamond_power *power;
	const char *profile;
	unsigned long flags;
	int ret;

	if (!of_machine_is_compatible("alcatel,9006w"))
		return -ENODEV;
	power = devm_kzalloc(dev, sizeof(*power), GFP_KERNEL);
	if (!power)
		return -ENOMEM;
	power->dev = dev;
	mutex_init(&power->policy_lock);
	power->charge_io.context = power;
	power->charge_io.read = diamond_charge_read;
	power->charge_io.update = diamond_charge_update;
	power->charge_io.may_enable = diamond_charge_may_enable;
	power->control_enabled = -1;
	power->policy_reason = DIAMOND_CHARGE_USB_BUDGET;
	power->regmap = dev_get_regmap(dev->parent, NULL);
	if (!power->regmap)
		return -ENODEV;
	ret = diamond_verify_pmic(power);
	if (ret)
		return dev_err_probe(dev, ret, "captured LBC peripherals not identified\n");
	/* Fail closed before any ADC dependency can defer or fail probing. */
	ret = diamond_disable_charging(power);
	if (ret)
		return dev_err_probe(dev, ret, "charger disable could not be confirmed\n");
	ret = of_property_read_string(dev->of_node, "alcatel,charging-profile", &profile);
	if (ret || strcmp(profile, "tcp032b2_3240mah"))
		return dev_err_probe(dev, -EINVAL, "captured charging profile is absent\n");
	power->vbat = devm_iio_channel_get(dev, "vbat");
	if (IS_ERR(power->vbat))
		return dev_err_probe(dev, PTR_ERR(power->vbat), "VBAT ADC unavailable\n");
	power->batt_id = devm_iio_channel_get(dev, "battery-id");
	if (IS_ERR(power->batt_id))
		return dev_err_probe(dev, PTR_ERR(power->batt_id), "battery ID ADC unavailable\n");
	power->batt_therm = devm_iio_channel_get(dev, "battery-therm");
	if (IS_ERR(power->batt_therm))
		return dev_err_probe(dev, PTR_ERR(power->batt_therm), "battery thermistor ADC unavailable\n");
	ret = of_property_read_u32(dev->of_node, "alcatel,battery-id-pullup-ohms",
				   &power->id_pullup_ohms);
	if (ret || power->id_pullup_ohms != 100000)
		return -EINVAL;
	ret = of_property_read_u32(dev->of_node, "alcatel,battery-id-reference-microvolt",
				   &power->id_reference_uv);
	if (ret || power->id_reference_uv != 1800000)
		return -EINVAL;
	ret = regmap_bulk_read(power->regmap, PM8916_PON_REASON, &power->pon_reason, 1);
	if (ret)
		return ret;
	ret = regmap_bulk_read(power->regmap, PM8916_POFF_REASON, power->poff_reason, 2);
	if (ret)
		return ret;
	ret = regmap_bulk_read(power->regmap, PM8916_WARM_REASON, power->warm_reason, 2);
	if (ret)
		return ret;
	ret = diamond_charge_configure(&power->charge_io);
	if (ret) {
		power->last_error = ret;
		power->io_fault = true;
		power->policy_reason = DIAMOND_CHARGE_IO_FAULT;
		diamond_disable_charging(power);
		dev_err(dev, "charger protections could not be verified: %d; charging disabled\n", ret);
	} else {
		power->programmed_ibat_ma = 90;
		power->target_mv = 4200;
	}
	platform_set_drvdata(pdev, power);
	cfg.drv_data = power;
	cfg.of_node = dev->of_node;
	power->usb = devm_power_supply_register(dev, &diamond_usb_desc, &cfg);
	if (IS_ERR(power->usb))
		return PTR_ERR(power->usb);
	power->battery = devm_power_supply_register(dev, &diamond_battery_desc, &cfg);
	if (IS_ERR(power->battery))
		return PTR_ERR(power->battery);
	ret = devm_delayed_work_autocancel(dev, &power->poll, diamond_power_poll);
	if (ret)
		return ret;
	spin_lock_irqsave(&diamond_usb_lock, flags);
	if (diamond_usb_power) {
		spin_unlock_irqrestore(&diamond_usb_lock, flags);
		return -EBUSY;
	}
	power->usb_budget_ma = diamond_usb_budget_ma;
	power->usb_generation = diamond_usb_generation;
	diamond_usb_power = power;
	spin_unlock_irqrestore(&diamond_usb_lock, flags);
	schedule_delayed_work(&power->poll, 0);
	dev_info(dev, "TCP032B2 charging policy: measured ID/temperature + USB budget; 232min timer; no capacity estimate\n");
	dev_info(dev, "boot reasons: pon=%02x poff=%02x%02x warm=%02x%02x\n",
		power->pon_reason, power->poff_reason[1], power->poff_reason[0],
		power->warm_reason[1], power->warm_reason[0]);
	return 0;
}

static int diamond_power_stop(struct diamond_power *power, bool detach)
{
	unsigned long flags;
	int ret;

	spin_lock_irqsave(&diamond_usb_lock, flags);
	WRITE_ONCE(power->stopping, true);
	diamond_usb_budget_ma = 0;
	diamond_usb_generation++;
	power->usb_budget_ma = 0;
	power->usb_generation = diamond_usb_generation;
	if (detach && diamond_usb_power == power)
		diamond_usb_power = NULL;
	spin_unlock_irqrestore(&diamond_usb_lock, flags);
	cancel_delayed_work_sync(&power->poll);
	mutex_lock(&power->policy_lock);
	power->policy_reason = DIAMOND_CHARGE_SUSPENDED;
	ret = diamond_disable_charging(power);
	mutex_unlock(&power->policy_lock);
	return ret;
}

static int diamond_power_resume(struct device *dev)
{
	struct diamond_power *power = dev_get_drvdata(dev);
	unsigned long flags;

	spin_lock_irqsave(&diamond_usb_lock, flags);
	WRITE_ONCE(power->stopping, false);
	spin_unlock_irqrestore(&diamond_usb_lock, flags);
	mod_delayed_work(system_wq, &power->poll, 0);
	return 0;
}

static int diamond_power_suspend(struct device *dev)
{
	struct diamond_power *power = dev_get_drvdata(dev);
	int ret = diamond_power_stop(power, false);

	/* Do not enter suspend with unconfirmed charging control and no poller. */
	if (ret)
		diamond_power_resume(dev);
	return ret;
}

static DEFINE_SIMPLE_DEV_PM_OPS(diamond_power_pm, diamond_power_suspend, diamond_power_resume);

static void diamond_power_remove(struct platform_device *pdev)
{
	struct diamond_power *power = platform_get_drvdata(pdev);

	if (diamond_power_stop(power, true))
		dev_err(power->dev, "charger disable unconfirmed during removal; hardware protections retained\n");
}

static void diamond_power_shutdown(struct platform_device *pdev)
{
	diamond_power_remove(pdev);
}

static const struct of_device_id diamond_power_match[] = {
	{ .compatible = "alcatel,9006w-pm8916-power-monitor" },
	{ }
};
MODULE_DEVICE_TABLE(of, diamond_power_match);

static struct platform_driver diamond_power_driver = {
	.probe = diamond_power_probe,
	.remove = diamond_power_remove,
	.shutdown = diamond_power_shutdown,
	.driver = {
		.name = "diamond-pm8916-monitor",
		.of_match_table = diamond_power_match,
		.dev_groups = diamond_power_groups,
		.pm = pm_sleep_ptr(&diamond_power_pm),
	},
};
module_platform_driver(diamond_power_driver);
MODULE_DESCRIPTION("Alcatel 9006W captured-cell PM8916 charging and power telemetry");
MODULE_LICENSE("GPL");
