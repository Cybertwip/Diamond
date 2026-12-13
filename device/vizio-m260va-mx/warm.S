/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
.syntax unified
.cpu arm926ej-s
.arm
.section .start, "ax"
.global _start
_start:
    b enter
    .asciz "Diamond MT5387 warm v1"
    .balign 4
enter:
    ldr r2, =0x314d5744
    cmp r0, r2
    bne reject
    mrc p15, 0, r2, c1, c0, 0
    tst r2, #5
    bne reject
    mrs r2, cpsr
    and r2, r2, #0x1f
    cmp r2, #0x13
    bne reject
    mov r2, sp
    ldr sp, =__stack
    push {r2, lr}
    ldr r2, =__zero
    ldr r3, =__end
    mov ip, #0
1:  cmp r2, r3
    strlo ip, [r2], #4
    blo 1b
    bl warm_main
    pop {r2, lr}
    mov sp, r2
    bx lr
reject:
    mvn r0, #0
    bx lr

.section .rodata, "a"
.balign 8
.global embedded_ctw, embedded_end
embedded_ctw:
    .incbin "DIAMOND.CTW"
embedded_end:
.section .note.GNU-stack,"",%progbits
