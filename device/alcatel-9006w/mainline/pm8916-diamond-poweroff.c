// SPDX-License-Identifier: GPL-2.0-only
/* Board-scoped PM8916 shutdown preparation, independent of SCM EDL support. */
#include <linux/delay.h>
#include <linux/device.h>
#include <linux/kobject.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/platform_device.h>
#include <linux/reboot.h>
#include <linux/regmap.h>
#include <linux/slab.h>
#include "pm8916-poweroff-sequence.h"

struct diamond_poweroff {
	struct device *dev;
	struct regmap *regmap;
	struct notifier_block prepare;
	struct kobject *ready_kobj;
	bool prepared;
};

static int diamond_pon_read(void *context, unsigned int reg, unsigned int *value)
{
	struct diamond_poweroff *poweroff = context;

	return regmap_read(poweroff->regmap, reg, value);
}

static int diamond_pon_update(void *context, unsigned int reg, unsigned int mask,
			      unsigned int value)
{
	struct diamond_poweroff *poweroff = context;

	return regmap_update_bits(poweroff->regmap, reg, mask, value);
}

static void diamond_pon_settle(void *context)
{
	usleep_range(500, 1000);
}

static int diamond_poweroff_prepare(struct notifier_block *nb,
				    unsigned long event, void *unused)
{
	struct diamond_poweroff *poweroff = container_of(nb, struct diamond_poweroff,
							prepare);
	struct diamond_pon_io io = {
		.context = poweroff,
		.read = diamond_pon_read,
		.update = diamond_pon_update,
		.settle = diamond_pon_settle,
	};
	int ret;

	WRITE_ONCE(poweroff->prepared, false);
	if (event != SYS_POWER_OFF)
		return NOTIFY_DONE;

	/* This blocking notifier runs after the stock PM8941 power-key
	 * notifier, but before device_shutdown(). Do not attempt SPMI I/O
	 * from SYS_OFF_MODE_POWER_OFF_PREPARE: Linux invokes that later,
	 * after drivers and their hardware suppliers have started shutting
	 * down. The final atomic guard below only consumes this result.
	 */
	dev_info(poweroff->dev, "checking PM8916 shutdown mode before device shutdown\n");
	ret = diamond_pon_poweroff_ready(&io);
	if (!ret)
		ret = diamond_pon_prepare_poweroff(&io);
	else if (ret > 0)
		ret = 0;
	if (ret) {
		dev_emerg(poweroff->dev, "PM8916 shutdown preparation/readback failed: %d; PS_HOLD will be blocked\n", ret);
		return NOTIFY_DONE;
	}
	WRITE_ONCE(poweroff->prepared, true);
	dev_info(poweroff->dev, "PM8916 PS_HOLD shutdown type=4 enable=1 verified; ready for power-off\n");
	return NOTIFY_DONE;
}

static int diamond_poweroff_guard(struct sys_off_data *data)
{
	struct diamond_poweroff *poweroff = data->cb_data;

	if (!READ_ONCE(poweroff->prepared)) {
		pr_emerg("Diamond: power-off stopped because PM8916 shutdown mode was not verified\n");
		return NOTIFY_STOP;
	}
	/* The next handler is the existing qcom,pshold controller. */
	pr_info("Diamond: verified PM8916 shutdown; handing off to PS_HOLD\n");
	return NOTIFY_DONE;
}

static ssize_t ready_show(struct kobject *kobj, struct kobj_attribute *attr, char *buf)
{
	return sysfs_emit(buf, "pm8916-verified-poweroff-v1\n");
}
static struct kobj_attribute ready_attr = __ATTR_RO(ready);

static void diamond_poweroff_remove_ready(void *data)
{
	struct diamond_poweroff *poweroff = data;

	sysfs_remove_file(poweroff->ready_kobj, &ready_attr.attr);
	kobject_put(poweroff->ready_kobj);
}

static int diamond_poweroff_probe(struct platform_device *pdev)
{
	struct device *dev = &pdev->dev;
	struct diamond_poweroff *poweroff;
	unsigned int revision;
	int ret;

	if (!of_machine_is_compatible("alcatel,9006w") ||
	    !of_machine_is_compatible("qcom,msm8916") ||
	    !of_device_is_compatible(dev->parent->of_node, "qcom,pm8916"))
		return -ENODEV;
	poweroff = devm_kzalloc(dev, sizeof(*poweroff), GFP_KERNEL);
	if (!poweroff)
		return -ENOMEM;
	poweroff->dev = dev;
	poweroff->regmap = dev_get_regmap(dev->parent, NULL);
	if (!poweroff->regmap)
		return -ENODEV;
	/* Confirm this PMIC is readable; do not change PON at probe. */
	ret = regmap_read(poweroff->regmap, DIAMOND_PON_REV2, &revision);
	if (ret)
		return dev_err_probe(dev, ret, "PM8916 PON is unreadable\n");
	poweroff->prepare.notifier_call = diamond_poweroff_prepare;
	/* pm8941-pwrkey uses priority zero to set the shutdown type. */
	poweroff->prepare.priority = -128;
	ret = devm_register_reboot_notifier(dev, &poweroff->prepare);
	if (ret)
		return ret;
	ret = devm_register_sys_off_handler(dev, SYS_OFF_MODE_POWER_OFF,
		SYS_OFF_PRIO_HIGH, diamond_poweroff_guard, poweroff);
	if (ret)
		return ret;
	poweroff->ready_kobj = kobject_create_and_add("diamond_poweroff", kernel_kobj);
	if (!poweroff->ready_kobj)
		return -ENOMEM;
	ret = sysfs_create_file(poweroff->ready_kobj, &ready_attr.attr);
	if (ret) {
		kobject_put(poweroff->ready_kobj);
		return ret;
	}
	ret = devm_add_action_or_reset(dev, diamond_poweroff_remove_ready, poweroff);
	if (!ret)
		dev_info(dev, "verified PM8916 shutdown preparation registered; PON revision=%u\n", revision);
	return ret;
}

static const struct of_device_id diamond_poweroff_match[] = {
	{ .compatible = "alcatel,9006w-pm8916-poweroff" },
	{ }
};
MODULE_DEVICE_TABLE(of, diamond_poweroff_match);

static struct platform_driver diamond_poweroff_driver = {
	.probe = diamond_poweroff_probe,
	.driver = {
		.name = "diamond-pm8916-poweroff",
		.of_match_table = diamond_poweroff_match,
	},
};
module_platform_driver(diamond_poweroff_driver);
MODULE_DESCRIPTION("Alcatel 9006W verified PM8916 power-off preparation");
MODULE_LICENSE("GPL");
