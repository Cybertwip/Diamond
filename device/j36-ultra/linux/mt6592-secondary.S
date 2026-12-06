/* SPDX-License-Identifier: GPL-2.0-only */
#include <linux/linkage.h>
#include <asm/assembler.h>

	.text
	.arm
	.align	2
ENTRY(mt6592_secondary_startup)
	/* The ROM releases each CPU here with the MMU off. Enable broadcast
	 * maintenance before Linux uses page tables or per-CPU stacks. */
	mrc	p15, 0, r0, c1, c0, 1
	bic	r0, r0, #(1 << 15)	@ ACTLR.DDVM
	mcr	p15, 0, r0, c1, c0, 1
	isb
	mrc	p15, 0, r0, c1, c0, 1
	tst	r0, #(1 << 15)
	bne	3f
	mrc	p15, 0, r0, c0, c0, 5	@ MPIDR.Aff1
	tst	r0, #0xff00
	beq	2f

	/* MP1 must join the fabric from the released cluster. Its reset can
	 * restore ACINACTM after the boot CPU has programmed the power domain. */
	ldr	r1, =0x10200118		@ MP1_AXI_CONFIG
	ldr	r0, [r1]
	bic	r0, r0, #(1 << 4)
	str	r0, [r1]
	dsb	sy
	ldr	r0, [r1]
	tst	r0, #(1 << 4)
	bne	3f
	ldr	r1, =0x10394000		@ CCI-400 SI3 Snoop Control
	ldr	r0, [r1]
	orr	r0, r0, #3		@ accept snoops and DVM messages
	str	r0, [r1]
	dsb	sy
	ldr	r2, =0x1039000c		@ CCI-400 Status
	mov	r3, #0x100000
1:	ldr	r0, [r2]
	tst	r0, #1
	beq	4f
	subs	r3, r3, #1
	bne	1b
	b	3f
4:	ldr	r0, [r1]
	and	r0, r0, #3
	cmp	r0, #3
	bne	3f
2:	dsb	sy
	isb
	b	secondary_startup_arm

	/* Let the primary's CPU-up timeout report a failed coherency handshake.
	 * A CPU that hasn't joined the fabric must never run Linux tasks. */
3:	wfe
	b	3b
ENDPROC(mt6592_secondary_startup)
