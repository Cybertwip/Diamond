/* SPDX-License-Identifier: GPL-2.0-only */
/* Runs the exact production sequence with PMIC I/O failures; no hardware I/O. */
#include <assert.h>
#include <stdio.h>
#include <string.h>
#define DIAMOND_PON_HOST_TEST
#include "pm8916-poweroff-sequence.h"

struct pmic {
	unsigned int revision, control, enable;
	int calls, fail_at, settles, writes;
	int corrupt_type, corrupt_enable;
	char trace[32];
	int length;
};

static int step(struct pmic *p, char kind)
{
	p->trace[p->length++] = kind;
	p->calls++;
	return p->fail_at == p->calls ? -EIO : 0;
}

static int read_reg(void *context, unsigned int reg, unsigned int *value)
{
	struct pmic *p = context;
	if (step(p, 'r'))
		return -EIO;
	if (reg == DIAMOND_PON_REV2)
		*value = p->revision;
	else if (reg == DIAMOND_PON_PS_HOLD_CTL)
		*value = p->control;
	else {
		assert(reg == DIAMOND_PON_PS_HOLD_CTL2);
		*value = p->enable;
	}
	if (p->calls == 5 && p->corrupt_type)
		*value = (*value & ~15U) | 7;
	if (p->calls == 6 && p->corrupt_enable)
		*value &= ~DIAMOND_PON_ENABLE;
	return 0;
}

static int update_reg(void *context, unsigned int reg, unsigned int mask,
		      unsigned int value)
{
	struct pmic *p = context;
	unsigned int *target;
	if (step(p, 'w'))
		return -EIO;
	p->writes++;
	if (reg == DIAMOND_PON_PS_HOLD_CTL)
		target = &p->control;
	else {
		assert(p->revision && reg == DIAMOND_PON_PS_HOLD_CTL2);
		target = &p->enable;
	}
	assert(mask == DIAMOND_PON_ENABLE || mask == DIAMOND_PON_TYPE_MASK);
	*target = (*target & ~mask) | (value & mask);
	return 0;
}

static void settle(void *context)
{
	struct pmic *p = context;
	p->trace[p->length++] = 's';
	p->settles++;
}

static void run(unsigned int revision)
{
	struct pmic p = { .revision = revision, .control = 0xa7, .enable = 0xc3 };
	struct diamond_pon_io io = { &p, read_reg, update_reg, settle };
	assert(diamond_pon_prepare_poweroff(&io) == 0);
	assert(strcmp(p.trace, "rwswwrr") == 0);
	assert(p.control == 0xa4);
	assert(p.enable == 0xc3);
	assert(p.writes == 3 && p.settles == 1);
	for (int i = 1; i <= 6; i++) {
		p = (struct pmic){ .revision = revision, .control = 0xa7,
			.enable = 0xc3, .fail_at = i };
		assert(diamond_pon_prepare_poweroff(&io) == -EIO);
		/* An I/O error must stop the sequence, not continue towards PS_HOLD. */
		assert(p.calls == i);
	}
	p = (struct pmic){ .revision = revision, .control = 0xa7,
		.enable = 0xc3, .corrupt_type = 1 };
	assert(diamond_pon_prepare_poweroff(&io) == -EIO);
	p = (struct pmic){ .revision = revision, .control = 0xa7,
		.enable = 0xc3, .corrupt_enable = 1 };
	assert(diamond_pon_prepare_poweroff(&io) == -EIO);
}

static void ready_tests(unsigned int revision)
{
	struct pmic p = { .revision = revision, .control = 0xa4, .enable = 0xc3 };
	struct diamond_pon_io io = { &p, read_reg, update_reg, settle };
	assert(diamond_pon_poweroff_ready(&io) == 1);
	assert(p.writes == 0 && p.settles == 0);
	p = (struct pmic){ .revision = revision, .control = 0xa7, .enable = 0xc3 };
	assert(diamond_pon_poweroff_ready(&io) == 0);
	p = (struct pmic){ .revision = revision, .control = 4, .enable = 0 };
	assert(diamond_pon_poweroff_ready(&io) == 0);
	for (int i = 1; i <= (revision ? 3 : 2); i++) {
		p = (struct pmic){ .revision = revision, .control = 0xa4,
			.enable = 0xc3, .fail_at = i };
		assert(diamond_pon_poweroff_ready(&io) == -EIO);
		assert(p.writes == 0);
	}
}

int main(void)
{
	ready_tests(0);
	ready_tests(3);
	run(0);
	run(1);
	run(2);
	puts("PM8916 power-off: revision layouts, exact order, all I/O failures and false readbacks passed");
	return 0;
}
