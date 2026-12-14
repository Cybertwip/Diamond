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
#endif
mailbox_entry:
#if BOARD == 2 && defined(USB_DEVICE)
    mov r7, r2                 /* aboot's live device tree, before clearing r2 */
#endif
    mov r0, #0
    mov r1, #0
    mov r2, #0
#if BOARD == 2 && defined(USB_DEVICE)
    b pixi_cold
#else
    b stream_entry
#endif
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
#if BOARD == 2 && defined(USB_DEVICE)
    mvn r7, #0                 /* monitor transport never owns the PMIC */
pixi_cold:
#endif
    cpsid if
    mov r4, r0
    mov r5, r1
    mov r6, r2
#if BOARD == 1 && defined(USB_DEVICE)
    /* Only the physical J36 cold entry owns the LK display and PMIC.
     * Restore LK's instruction-only cache setting. Keep DMA and data uncached. */
    cmp r4, #0
    bne 2f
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
#if BOARD == 2 && defined(USB_DEVICE)
    cmn r7, #1
    beq 3f
    ldr r1, =0x80008000
    cmp r0, r1
    bne 3f
    mov r0, r7
    bl pixi_park
3:
#endif
    mov r0,sp
    mov r1,r4
    mov r2,r5
    mov r3,r6
    bl boot
1:  wfe
    b 1b
