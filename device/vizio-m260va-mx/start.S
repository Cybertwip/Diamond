/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
.syntax unified
.cpu arm926ej-s
.arm
.section .start, "ax"
.global _start
_start:
    ldr sp, =__stack
    ldr r0, =__zero
    ldr r1, =__end
    mov r2, #0
1:  cmp r0, r1
    strlo r2, [r0], #4
    blo 1b
    bl board_init
    bl dashboard
2:  b 2b

#ifndef TV_RAM_BOOT
.section .rodata
.global font
font:
    .incbin "ascii.a8"
#endif
.section .note.GNU-stack,"",%progbits
