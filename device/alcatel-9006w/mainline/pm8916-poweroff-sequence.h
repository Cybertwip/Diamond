/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef DIAMOND_PM8916_POWEROFF_SEQUENCE_H
#define DIAMOND_PM8916_POWEROFF_SEQUENCE_H

#ifdef DIAMOND_PON_HOST_TEST
#include <errno.h>
#else
#include <linux/errno.h>
#endif

/* Exact PM8916 PON block/register definitions in the stock GPL driver. */
#define DIAMOND_PON_REV2 0x0801
#define DIAMOND_PON_PS_HOLD_CTL 0x085a
#define DIAMOND_PON_PS_HOLD_CTL2 0x085b
#define DIAMOND_PON_ENABLE 0x80
#define DIAMOND_PON_TYPE_MASK 0x0f
#define DIAMOND_PON_SHUTDOWN 4

struct diamond_pon_io {
	void *context;
	int (*read)(void *context, unsigned int reg, unsigned int *value);
	int (*update)(void *context, unsigned int reg, unsigned int mask,
		      unsigned int value);
	void (*settle)(void *context);
};

/* The upstream PM8941 reboot notifier already sets shutdown mode before
 * device_shutdown(). If it succeeded, do not clear PS_HOLD enable again.
 * A negative readback error is not permission to attempt a reset. */
static inline int diamond_pon_poweroff_ready(const struct diamond_pon_io *io)
{
	unsigned int revision, control, enable;
	int ret;

	ret = io->read(io->context, DIAMOND_PON_REV2, &revision);
	if (ret)
		return ret;
	ret = io->read(io->context, DIAMOND_PON_PS_HOLD_CTL, &control);
	if (ret)
		return ret;
	if (revision) {
		ret = io->read(io->context, DIAMOND_PON_PS_HOLD_CTL2, &enable);
		if (ret)
			return ret;
	} else {
		enable = control;
	}
	return (control & DIAMOND_PON_TYPE_MASK) == DIAMOND_PON_SHUTDOWN &&
	       !!(enable & DIAMOND_PON_ENABLE);
}

static inline int diamond_pon_prepare_reset(const struct diamond_pon_io *io, unsigned int type)
{
	unsigned int revision, enable_reg, control, enable;
	int ret;

	if (type != DIAMOND_PON_SHUTDOWN && type != 7)
		return -EINVAL;

	ret = io->read(io->context, DIAMOND_PON_REV2, &revision);
	if (ret)
		return ret;
	enable_reg = revision ? DIAMOND_PON_PS_HOLD_CTL2 : DIAMOND_PON_PS_HOLD_CTL;
	ret = io->update(io->context, enable_reg, DIAMOND_PON_ENABLE, 0);
	if (ret)
		return ret;
	/* OEM specifies ten sleep-clock cycles plus 50% tolerance: 500us. */
	io->settle(io->context);
	ret = io->update(io->context, DIAMOND_PON_PS_HOLD_CTL,
			 DIAMOND_PON_TYPE_MASK, type);
	if (ret)
		return ret;
	ret = io->update(io->context, enable_reg, DIAMOND_PON_ENABLE, DIAMOND_PON_ENABLE);
	if (ret)
		return ret;
	ret = io->read(io->context, DIAMOND_PON_PS_HOLD_CTL, &control);
	if (ret)
		return ret;
	ret = io->read(io->context, enable_reg, &enable);
	if (ret)
		return ret;
	if ((control & DIAMOND_PON_TYPE_MASK) != type ||
	    !(enable & DIAMOND_PON_ENABLE))
		return -EIO;
	return 0;
}
static inline int diamond_pon_prepare_poweroff(const struct diamond_pon_io *io)
{
	return diamond_pon_prepare_reset(io, DIAMOND_PON_SHUTDOWN);
}
#endif
