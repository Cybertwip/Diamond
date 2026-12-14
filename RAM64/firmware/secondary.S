/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#include "smp.h"
.syntax unified
.arm
.fpu vfpv3-d16
.text
.global secondary_entry
secondary_entry:
    cpsid if
    mrc p15, 0, r0, c0, c0, 5
    and r1, r0, #255
#if BOARD == 1 && !defined(SMP_QEMU)
    ubfx r2, r0, #8, #8
    cmp r1, #3
    bhi halt
    add r1, r1, r2, lsl #2
    cmp r2, #1
    bhi halt
    bne fabric_ready
    /* As in device/j36-ultra/linux/mt6592-secondary.S, MP1 reset can
     * undo CPU0's CCI configuration. Rejoin before accessing DRAM. */
    ldr r3, =0x10200118
    ldr r0, [r3]
    bic r0, r0, #16
    str r0, [r3]
    dsb sy
    ldr r0, [r3]
    tst r0, #16
    bne halt
    ldr r3, =0x10394000
    ldr r0, [r3]
    orr r0, r0, #3
    str r0, [r3]
    dsb sy
    ldr r3, =0x1039000c
    mov r2, #0x100000
1:  ldr r0, [r3]
    tst r0, #1
    beq fabric_ready
    subs r2, r2, #1
    bne 1b
    b halt
fabric_ready:
    dsb sy
    isb
#endif
    cmp r1, #0
    beq halt
    cmp r1, #SMP_LIMIT
    bhs halt
    mrc p15, 0, r0, c1, c0, 0
    tst r0, #5
    bne halt
    mrc p15, 0, r0, c1, c0, 2
    orr r0, r0, #(15<<20)
    mcr p15, 0, r0, c1, c0, 2
    isb
    mov r0, #(1<<30)
    vmsr fpexc, r0
    mov r0, #0
    vmsr fpscr, r0
    ldr sp, =(SMP_BASE+0x4000)
    add sp, sp, r1, lsl #14
    mov r0, r1
    bl secondary_run
halt:
    wfe
    b halt

#ifdef SMP_QEMU
.arch_extension virt
.global qemu_on
qemu_on:
    mov r2, r1
    mov r1, r0
    ldr r0, =0x84000003
    mov r3, #0
    hvc #0
    bx lr
#elif BOARD == 2
.arch_extension sec
.global pixi_smc
pixi_smc:
    push {r4-r11,lr}
    mov r4, #0
    mov r5, #0
    mov r6, #0
    mov r7, #0
    smc #0
    pop {r4-r11,pc}
#endif
