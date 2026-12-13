/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
/* AArch32 boot protocol, r0 = address of zImage, r1 = physical FDT.
 * The board must first stop DMA, clean its caches, release devices and
 * switch to an identity mapping with the MMU and D-cache off. */
.syntax unified
.cpu arm926ej-s
.arm
.text
.global tv_linux_jump
.type tv_linux_jump,%function
tv_linux_jump:
    mrc p15, 0, r3, c1, c0, 0
    tst r3, #5
    bne 1f
    mrs r3, cpsr
    and r2, r3, #31
    cmp r2, #0x13
    bne 1f
    orr r3, r3, #0xc0
    msr cpsr_c, r3
    mov r3, r0
    mov r2, r1
    mvn r1, #0
    mov r0, #0
    mcr p15, 0, r0, c7, c10, 4
    mcr p15, 0, r0, c7, c5, 0
    bx r3
1:  mvn r0, #0
    bx lr
.size tv_linux_jump, . - tv_linux_jump
.section .note.GNU-stack,"",%progbits
