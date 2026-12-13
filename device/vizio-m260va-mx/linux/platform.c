// SPDX-License-Identifier: GPL-2.0-only
#include <linux/init.h>
#include <asm/mach/arch.h>

static const char *const mt5387_boards[] __initconst = {
	"mediatek,mt5387",
	NULL,
};

DT_MACHINE_START(MT5387, "MediaTek MT5387 (ARM926EJ-S)")
	.dt_compat = mt5387_boards,
MACHINE_END
