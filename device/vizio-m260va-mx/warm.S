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
    /* The VA X935 loader calls its P935 load address with blx r0.
     * Only a Diamond caller supplies a pointer to a tv_warm in r1. */
    ldr r2, =_start
    cmp r0, r2
    beq check_state
    ldr r2, =0x314d5744
    cmp r0, r2
    bne reject
check_state:
    mrc p15, 0, r2, c1, c0, 0
    tst r2, #5
    bne reject
    mrs r3, cpsr
    and r2, r3, #0x1f
    cmp r2, #0x13
    bne reject
    ldr r2, =_start
    cmp r0, r2
    orreq r2, r3, #0xc0
    msreq cpsr_c, r2
    mov r2, sp
    ldr sp, =__stack
    push {r2, r3, r4, lr}
    ldr r2, =__zero
    ldr r3, =__end
    mov ip, #0
1:  cmp r2, r3
    strlo ip, [r2], #4
    blo 1b
    ldr r2, =_start
    cmp r0, r2
    bne warm
    bl stock_main
    b restore
warm:
    bl warm_main
restore:
    pop {r2, r3, r4, lr}
    mov sp, r2
    msr cpsr_c, r3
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
