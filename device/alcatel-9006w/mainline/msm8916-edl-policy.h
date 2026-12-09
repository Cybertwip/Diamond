/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef DIAMOND_MSM8916_EDL_POLICY_H
#define DIAMOND_MSM8916_EDL_POLICY_H

#ifdef DIAMOND_EDL_HOST_TEST
#include <errno.h>
#else
#include <linux/errno.h>
#endif

/* Captured 9006W restart resource 1; also upstream TCSR + 0x6100.
 * The OEM scm_set_dload_mode fallback writes its argument through SCM IO.
 * This is deliberately not a general physical-address write interface.
 */
#define DIAMOND_MSM8916_EDL_TCSR 0x0193d100ULL
#define DIAMOND_EDL_BOOT_SVC 1
#define DIAMOND_EDL_BOOT_CMD 0x10
#define DIAMOND_EDL_IO_SVC 5
#define DIAMOND_EDL_IO_WRITE_CMD 2

enum diamond_edl_method {
	DIAMOND_EDL_UNAVAILABLE,
	DIAMOND_EDL_BOOT_CALL,
	DIAMOND_EDL_TCSR_IO_WRITE,
};

struct diamond_edl_io {
	void *context;
	int (*available)(void *context, unsigned int service, unsigned int command);
	int (*boot)(void *context, unsigned int first, unsigned int second);
	int (*write)(void *context, unsigned long long address, unsigned int value);
};

static inline enum diamond_edl_method
diamond_edl_select(const struct diamond_edl_io *io, int captured_board,
		   unsigned long long address)
{
	if (!captured_board)
		return DIAMOND_EDL_UNAVAILABLE;
	/* Preserve the supported OEM BOOT call before considering its fallback. */
	if (io->available(io->context, DIAMOND_EDL_BOOT_SVC,
			  DIAMOND_EDL_BOOT_CMD) > 0)
		return DIAMOND_EDL_BOOT_CALL;
	if (address != DIAMOND_MSM8916_EDL_TCSR)
		return DIAMOND_EDL_UNAVAILABLE;
	if (io->available(io->context, DIAMOND_EDL_IO_SVC,
			  DIAMOND_EDL_IO_WRITE_CMD) > 0)
		return DIAMOND_EDL_TCSR_IO_WRITE;
	return DIAMOND_EDL_UNAVAILABLE;
}

static inline int diamond_edl_arm(const struct diamond_edl_io *io,
				 enum diamond_edl_method method,
				 unsigned long long address)
{
	switch (method) {
	case DIAMOND_EDL_BOOT_CALL:
		return io->boot(io->context, 1, 0);
	case DIAMOND_EDL_TCSR_IO_WRITE:
		if (address != DIAMOND_MSM8916_EDL_TCSR)
			return -EINVAL;
		/* Exact OEM emergency value, distinct from crash-dump mode 0x10.
		 * A failed secure call is returned; callers must not reset then.
		 */
		return io->write(io->context, address, 1);
	default:
		return -EOPNOTSUPP;
	}
}
#endif
