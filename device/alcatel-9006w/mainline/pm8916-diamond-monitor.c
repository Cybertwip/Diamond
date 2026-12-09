// SPDX-License-Identifier: GPL-2.0-only
/*
 * Alcatel 9006W PM8916 read-only power telemetry.
 *
 * Register meanings are from this board's GPL qpnp-linear-charger and
 * qpnp-power-on drivers. ADC wiring/scaling is verified against captured DT.
 * This driver never writes a PMIC register and never estimates state of charge
 * from terminal voltage. The separate VADC driver performs ADC conversions.
 * The LBC/BMS policy drivers remain disabled until the fitted cell and its
 * thermal/charging policy have been established.
 */
#include <linux/bitops.h>
#include <linux/device.h>
#include <linux/devm-helpers.h>
#include <linux/iio/consumer.h>
#include <linux/math64.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/platform_device.h>
#include <linux/power_supply.h>
#include <linux/regmap.h>
#include <linux/slab.h>
#include <linux/workqueue.h>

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
	struct regmap *regmap;
	struct iio_channel *vbat;
	struct iio_channel *batt_id;
	struct power_supply *battery;
	struct power_supply *usb;
	struct delayed_work poll;
	u32 id_pullup_ohms;
	u32 id_reference_uv;
	u8 pon_reason;
	u8 poff_reason[2];
	u8 warm_reason[2];
};

static int diamond_read(struct diamond_power *power, unsigned int reg,
			unsigned int *value)
{
	return regmap_read(power->regmap, reg, value);
}

static enum power_supply_property diamond_battery_props[] = {
	POWER_SUPPLY_PROP_PRESENT,
	POWER_SUPPLY_PROP_STATUS,
	POWER_SUPPLY_PROP_HEALTH,
	POWER_SUPPLY_PROP_VOLTAGE_NOW,
	POWER_SUPPLY_PROP_CHARGE_TYPE,
};

static int diamond_battery_get(struct power_supply *psy,
			       enum power_supply_property property,
			       union power_supply_propval *value)
{
	struct diamond_power *power = power_supply_get_drvdata(psy);
	unsigned int present, charger, usb, temp;
	int ret;

	if (property == POWER_SUPPLY_PROP_VOLTAGE_NOW) {
		/* qcom-spmi-vadc SCALE_DEFAULT absolute output is microvolts. */
		ret = iio_read_channel_processed(power->vbat, &value->intval);
		return ret < 0 ? ret : 0;
	}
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
	&dev_attr_boot_reasons.attr,
	&dev_attr_ps_hold_control.attr,
	NULL,
};
ATTRIBUTE_GROUPS(diamond_power);

static void diamond_power_poll(struct work_struct *work)
{
	struct diamond_power *power = container_of(to_delayed_work(work),
						 struct diamond_power, poll);

	power_supply_changed(power->battery);
	power_supply_changed(power->usb);
	schedule_delayed_work(&power->poll, 5 * HZ);
}

static int diamond_power_probe(struct platform_device *pdev)
{
	struct power_supply_config cfg = {};
	struct device *dev = &pdev->dev;
	struct diamond_power *power;
	int ret;

	if (!of_machine_is_compatible("alcatel,9006w"))
		return -ENODEV;
	power = devm_kzalloc(dev, sizeof(*power), GFP_KERNEL);
	if (!power)
		return -ENOMEM;
	power->regmap = dev_get_regmap(dev->parent, NULL);
	if (!power->regmap)
		return -ENODEV;
	power->vbat = devm_iio_channel_get(dev, "vbat");
	if (IS_ERR(power->vbat))
		return dev_err_probe(dev, PTR_ERR(power->vbat), "VBAT ADC unavailable\n");
	power->batt_id = devm_iio_channel_get(dev, "battery-id");
	if (IS_ERR(power->batt_id))
		return dev_err_probe(dev, PTR_ERR(power->batt_id), "battery ID ADC unavailable\n");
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
	platform_set_drvdata(pdev, power);
	cfg.drv_data = power;
	power->usb = devm_power_supply_register(dev, &diamond_usb_desc, &cfg);
	if (IS_ERR(power->usb))
		return PTR_ERR(power->usb);
	power->battery = devm_power_supply_register(dev, &diamond_battery_desc, &cfg);
	if (IS_ERR(power->battery))
		return PTR_ERR(power->battery);
	ret = devm_delayed_work_autocancel(dev, &power->poll, diamond_power_poll);
	if (ret)
		return ret;
	schedule_delayed_work(&power->poll, 5 * HZ);
	dev_info(dev, "read-only voltage/status monitor; no charging policy or capacity estimate\n");
	dev_info(dev, "boot reasons: pon=%02x poff=%02x%02x warm=%02x%02x\n",
		power->pon_reason, power->poff_reason[1], power->poff_reason[0],
		power->warm_reason[1], power->warm_reason[0]);
	return 0;
}

static const struct of_device_id diamond_power_match[] = {
	{ .compatible = "alcatel,9006w-pm8916-power-monitor" },
	{ }
};
MODULE_DEVICE_TABLE(of, diamond_power_match);

static struct platform_driver diamond_power_driver = {
	.probe = diamond_power_probe,
	.driver = {
		.name = "diamond-pm8916-monitor",
		.of_match_table = diamond_power_match,
		.dev_groups = diamond_power_groups,
	},
};
module_platform_driver(diamond_power_driver);
MODULE_DESCRIPTION("Alcatel 9006W read-only PM8916 battery and power telemetry");
MODULE_LICENSE("GPL");
