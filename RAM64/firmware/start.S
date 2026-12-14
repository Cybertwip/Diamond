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
    mov r0, #0
    mov r1, #0
    mov r2, #0
    b stream_entry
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
    cpsid if
    mov r4, r0
    mov r5, r1
    mov r6, r2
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
    bl boot
1:  wfe
    b 1b
