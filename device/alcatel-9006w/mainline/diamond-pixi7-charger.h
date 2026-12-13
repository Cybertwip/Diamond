/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef _LINUX_POWER_DIAMOND_PIXI7_CHARGER_H
#define _LINUX_POWER_DIAMOND_PIXI7_CHARGER_H

#include <linux/errno.h>
#include <linux/kconfig.h>

/* USB gadget budget from powered attach, configuration, reset, suspend,
 * disconnect or unbind.
 * IRQ-safe: the provider queues policy work and never accesses SPMI here.
 */
#if IS_ENABLED(CONFIG_BATTERY_DIAMOND_PM8916_MONITOR)
int diamond_pixi7_usb_current(unsigned int ma);
#else
static inline int diamond_pixi7_usb_current(unsigned int ma)
{
    return -EOPNOTSUPP;
}
#endif
#endif
