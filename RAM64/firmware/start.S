/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
.syntax unified
.arm
.fpu vfpv3-d16
.section .entry,"ax"
.global _start
_start:
#if BOARD == 1 && DEFAULT_UART
    b uart_entry
#else
    b mailbox_entry
#endif
    b stream_entry
#if BOARD == 1
    b uart_entry
#else
    b mailbox_entry
#endif
    .org 36
    /* Standard ARM boot header, relative start/end. */
    .word 0x016f2818
    .word 0
    .word __size
    .ascii "RAM64v1"
    .byte BOARD
    .word __pool_bytes
#ifdef USB_DEVICE
    .ascii "CDC1"
#if BOARD == 1
    .ascii "PK01"             /* paired LK: enumerate before compute */
#endif
#ifdef RAM64_SMP
    .ascii "SMP2"             /* detect a stale single-core payload before flashing */
#endif
#if BOARD == 2 && defined(RAM64_PANEL)
    .ascii "PX01"
#endif
#endif
mailbox_entry:
    mov r0, #0
    mov r1, #0
    mov r2, #0
    mov r7, #1
    b common_entry
#if BOARD == 1
uart_entry:
    adr r3, _start
    ldr r0, =__uart_read
    ldr r1, =__uart_write
    add r0, r3, r0
    add r1, r3, r1
    mov r2, #0
#endif
stream_entry:
    mov r7, #0                 /* +4 with null callbacks is the monitor mailbox */
common_entry:
    cpsid if
    mov r4, r0
    mov r5, r1
    mov r6, r2
#if BOARD == 2 && defined(RAM64_PANEL)
    /* aboot can move the initrd. Carry the linked controls in the ARM
     * image and move them before any stack or mailbox store. The +4
     * monitor ABI and relocated code never touch physical board memory. */
    cmp r7, #0
    beq 2f
    adr r0, _start
    ldr r1, =0x80008000
    cmp r0, r1
    bne 2f
    ldr r0, =pixi_program
    ldr r1, =pixi_program_end
    ldr r2, =0x81000100
1:  ldr r3, [r0], #4
    str r3, [r2], #4
    cmp r0, r1
    blo 1b
    mov r0, #0
    dsb sy
    mcr p15, 0, r0, c7, c5, 0
    dsb sy
    isb
    /* aboot can leave instruction fetching uncached. Only enable I-cache.
     * Keep the framebuffer and USB DMA on the existing data path. */
    mrc p15, 0, r0, c1, c0, 0
    orr r0, r0, #0x1000
    mcr p15, 0, r0, c1, c0, 0
    isb
2:
#endif
#if BOARD == 1 && defined(USB_DEVICE)
    /* Only the physical J36 cold entry owns the LK display and PMIC.
     * Restore LK's instruction-only cache setting. Keep DMA and data uncached. */
    cmp r7, #0
    beq 2f
    adr r0, _start
    ldr r1, =0x80008000
    cmp r0, r1
    bne 2f
    add sp, r0, #0x10000
    mov r0, #0
    dsb sy
    mcr p15, 0, r0, c7, c5, 0
    dsb sy
    isb
    mrc p15, 0, r0, c1, c0, 0
    orr r0, r0, #0x1000
    mcr p15, 0, r0, c1, c0, 0
    isb
    mov r0, #1
    bl j36_step
2:
#endif
    mrc p15,0,r0,c1,c0,2
    orr r0,r0,#(15<<20)
    mcr p15,0,r0,c1,c0,2
    isb
    mov r0,#(1<<30)
    vmsr fpexc,r0
    mov r0,#0
    vmsr fpscr,r0
    adr r0, _start
    add sp,r0,#0x10000
    mov r0,sp
    mov r1,r4
    mov r2,r5
    mov r3,r6
    push {r7,r8}               /* physical entry flag and ABI stack alignment */
    bl boot
1:  wfe
    b 1b
