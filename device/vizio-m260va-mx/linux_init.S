/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
/* Minimal ARM EABI process in the temporary Linux initramfs. */
.syntax unified
.cpu arm926ej-s
.arm
.global _start
_start:
    mov r7, #20                 /* getpid */
    svc #0
    cmp r0, #1
    bne idle
    /* initramfs PID 1 must mount devtmpfs itself. The shared Linux driver
       supplies the swap header on its own volatile disk. */
    ldr r0, =devfs
    ldr r1, =dev
    mov r2, r0
    mov r3, #0
    mov r4, #0
    mov r7, #21                /* mount */
    svc #0
    cmp r0, #0
    bne identify
    ldr r0, =ram64
    ldr r1, =0x8064            /* SWAP_FLAG_PREFER | 100 */
    mov r7, #87                /* swapon */
    svc #0
    cmp r0, #0
    bne identify
    mov r0, #1
    ldr r1, =enabled
    mov r2, #end_enabled - enabled
    mov r7, #4
    svc #0
identify:
    sub sp, sp, #512
    mov r0, sp
    mov r7, #122                /* uname */
    svc #0
    cmp r0, #0
    bne idle
    mov r0, #1
    adr r1, ready
    mov r2, #end_ready - ready
    mov r7, #4                  /* write */
    svc #0
    add r1, sp, #130            /* utsname.release */
    mov r2, #0
next:
    ldrb r3, [r1, r2]
    cmp r3, #0
    beq print
    add r2, r2, #1
    cmp r2, #64
    blo next
print:
    mov r3, #10
    strb r3, [r1, r2]
    add r2, r2, #1
    mov r0, #1
    svc #0
#ifdef TV_RAM_BOOT
    ldr r0, =0xfee1dead
    ldr r1, =672274793
    ldr r2, =0x01234567         /* RESTART exits the QEMU -no-reboot test */
    mov r3, #0
    mov r7, #88
    svc #0
#endif
idle:
    mov r7, #29                 /* pause */
    svc #0
    b idle
ready: .ascii "Diamond Linux PID 1 ready, kernel "
end_ready:
devfs: .asciz "devtmpfs"
dev: .asciz "/dev"
ram64: .asciz "/dev/diamond-ram64"
enabled: .ascii "Hyper64: RAM64 swap online\n"
end_enabled:
.section .note.GNU-stack,"",%progbits
