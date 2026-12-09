/* SPDX-License-Identifier: GPL-2.0-only */
#define DIAMOND_EDL_HOST_TEST
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "msm8916-edl-policy.h"

struct fixture {
	int boot_available, io_available, boot_result, write_result;
	unsigned int queries, boots, writes, first, second, value;
	unsigned long long address;
};

static int available(void *context, unsigned int svc, unsigned int cmd)
{
	struct fixture *f = context;
	f->queries++;
	if (svc == 1 && cmd == 0x10)
		return f->boot_available;
	assert(svc == 5 && cmd == 2);
	return f->io_available;
}

static int boot(void *context, unsigned int first, unsigned int second)
{
	struct fixture *f = context;
	f->boots++;
	f->first = first;
	f->second = second;
	return f->boot_result;
}

static int write_scm(void *context, unsigned long long address, unsigned int value)
{
	struct fixture *f = context;
	f->writes++;
	f->address = address;
	f->value = value;
	return f->write_result;
}

int main(void)
{
	struct fixture f = { 0 };
	struct diamond_edl_io io = { &f, available, boot, write_scm };
	enum diamond_edl_method method;

	/* Readiness never arms a mode and never queries unrelated boards. */
	f.boot_available = f.io_available = 1;
	assert(diamond_edl_select(&io, 0, DIAMOND_MSM8916_EDL_TCSR) == DIAMOND_EDL_UNAVAILABLE);
	assert(f.queries == 0 && f.boots == 0 && f.writes == 0);
	method = diamond_edl_select(&io, 1, DIAMOND_MSM8916_EDL_TCSR);
	assert(method == DIAMOND_EDL_BOOT_CALL && f.queries == 1);
	assert(f.boots == 0 && f.writes == 0);
	assert(diamond_edl_arm(&io, method, DIAMOND_MSM8916_EDL_TCSR) == 0);
	assert(f.boots == 1 && f.first == 1 && f.second == 0 && f.writes == 0);
	/* A failing supported BOOT request never silently changes backend. */
	f.boot_result = -EACCES;
	assert(diamond_edl_arm(&io, method, DIAMOND_MSM8916_EDL_TCSR) == -EACCES);
	assert(f.writes == 0);

	memset(&f, 0, sizeof(f));
	f.io_available = 1;
	method = diamond_edl_select(&io, 1, DIAMOND_MSM8916_EDL_TCSR);
	assert(method == DIAMOND_EDL_TCSR_IO_WRITE && f.queries == 2);
	assert(f.writes == 0 && f.boots == 0);
	assert(diamond_edl_arm(&io, method, DIAMOND_MSM8916_EDL_TCSR) == 0);
	assert(f.address == 0x0193d100 && f.value == 1 && f.writes == 1 && f.boots == 0);
	f.write_result = -EIO;
	assert(diamond_edl_arm(&io, method, DIAMOND_MSM8916_EDL_TCSR) == -EIO);
	assert(f.writes == 2 && f.boots == 0);
	assert(diamond_edl_arm(&io, method, 0x0193d104) == -EINVAL && f.writes == 2);
	assert(diamond_edl_arm(&io, DIAMOND_EDL_UNAVAILABLE, DIAMOND_MSM8916_EDL_TCSR) == -EOPNOTSUPP);
	assert(f.writes == 2 && f.boots == 0);

	/* Missing/mismatched capture address cannot authorize the fallback. */
	f.queries = 0;
	assert(diamond_edl_select(&io, 1, 0) == DIAMOND_EDL_UNAVAILABLE);
	assert(f.queries == 1);
	f.queries = 0;
	assert(diamond_edl_select(&io, 1, 0x0193d104) == DIAMOND_EDL_UNAVAILABLE);
	assert(f.queries == 1);
	for (int result = -1; result <= 0; result++) {
		f.io_available = result;
		assert(diamond_edl_select(&io, 1, DIAMOND_MSM8916_EDL_TCSR) == DIAMOND_EDL_UNAVAILABLE);
	}
	puts("EDL: supported-path precedence, capture gating, no readiness writes, exact OEM arguments and all call failures passed");
	return 0;
}
