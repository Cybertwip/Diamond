/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#ifndef J36_BROM_H
#define J36_BROM_H

/* MT6592 BOOT_MISC register sequence already used by this board's resident
 * flash loader and preloader-to-BROM recovery. These are offsets within the
 * measured 0x10002000 block, not a preloader/partition write. */
#define J36_BOOT_MISC_BASE      0x10002000u
#define J36_BOOT_MISC_SIZE      0x100u
#define J36_USBDL               0x30u
#define J36_MISC_LOCK           0x50u
#define J36_RESET_CTL           0x58u
#define J36_MISC_LOCK_KEY       0xad98u
#define J36_BROM_REQUEST        0x444cfffdu
#define J36_BROM_READY_ABI      "mt6592-boot-misc-v1\n"

struct j36_brom_io {
	void *context;
	unsigned int (*read)(void *context, unsigned int offset);
	void (*write)(void *context, unsigned int offset, unsigned int value);
	void (*sync_io)(void *context);
};

static inline int j36_brom_latched(unsigned int usbdl, unsigned int reset)
{
	/* The actual J36 preloader readback has also returned 0x440cfffd.
	 * Accept only this observed bit-22 difference, never an arbitrary magic. */
	return (usbdl == J36_BROM_REQUEST ||
		usbdl == (J36_BROM_REQUEST & ~0x00400000u)) && (reset & 1u);
}

/* Return 0 only after both latches have been read back. On failure restore
 * the previous volatile request and our RESET_CTL bit before returning.
 * -1 means rejected with successful rollback; -2 means rollback failed.
 * No watchdog reset is performed here, including on failure. */
static inline int j36_brom_arm(const struct j36_brom_io *io)
{
	unsigned int before_reset = io->read(io->context, J36_RESET_CTL);
	unsigned int before_usbdl = io->read(io->context, J36_USBDL);
	unsigned int reset;

	if (before_reset == ~0u || before_usbdl == ~0u)
		return -1;
	io->write(io->context, J36_MISC_LOCK, J36_MISC_LOCK_KEY);
	io->write(io->context, J36_RESET_CTL, before_reset | 1u);
	io->write(io->context, J36_MISC_LOCK, 0);
	io->write(io->context, J36_USBDL, J36_BROM_REQUEST);
	io->sync_io(io->context);
	if (j36_brom_latched(io->read(io->context, J36_USBDL),
			     io->read(io->context, J36_RESET_CTL)))
		return 0;

	reset = io->read(io->context, J36_RESET_CTL);
	io->write(io->context, J36_MISC_LOCK, J36_MISC_LOCK_KEY);
	io->write(io->context, J36_RESET_CTL, (reset & ~1u) | (before_reset & 1u));
	io->write(io->context, J36_MISC_LOCK, 0);
	io->write(io->context, J36_USBDL, before_usbdl);
	io->sync_io(io->context);
	if (io->read(io->context, J36_USBDL) != before_usbdl ||
	    ((io->read(io->context, J36_RESET_CTL) ^ before_reset) & 1u))
		return -2;
	return -1;
}

#endif
