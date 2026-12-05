/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#ifndef J36_BOOT_INTENT_H
#define J36_BOOT_INTENT_H

/* MT6592 RGU NONRST survives a watchdog reset. The stock J36 preloader
 * masks this register with 0xff87 and 0xfffb at 0x10098..0x100aa and
 * 0x10154..0x10166. Bits 15:8 survive both its HW and SW reset paths.
 * Bit 1, in particular, is also set by the preloader itself.
 */
#define J36_WDT_NONRST          0x24u
#define J36_RESTART_MASK        0xff00u
#define J36_RESTART_TAG         0x4d00u
#define J36_CHARGE_PARK_TAG     0x4300u

static inline int j36_park_pending(unsigned int value)
{
	return (value & J36_RESTART_MASK) == J36_CHARGE_PARK_TAG;
}

static inline int j36_restart_pending(unsigned int value)
{
	return (value & J36_RESTART_MASK) == J36_RESTART_TAG;
}

static inline unsigned int j36_clear_restart(unsigned int value)
{
	return (j36_restart_pending(value) || j36_park_pending(value)) ? value & ~J36_RESTART_MASK : value;
}

static inline unsigned int j36_mark_charge_park(unsigned int value)
{
	return (value & ~J36_RESTART_MASK) | J36_CHARGE_PARK_TAG;
}

static inline unsigned int j36_mark_restart(unsigned int value)
{
	return (value & ~J36_RESTART_MASK) | J36_RESTART_TAG;
}

#endif
