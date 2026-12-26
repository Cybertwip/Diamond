.section .text.start, "ax", %progbits
.arm
.global _start
.type _start, %function

.extern mt6592_stage1_abort_flag
.extern mt6592_stage1_abort_resume

_start:
    cpsid if
    ldr r0, =__stack_top
    bic r0, r0, #7
    cps #0x17
    mov sp, r0
    sub r0, r0, #0x400
    cps #0x13
    mov sp, r0
    mrc p15, 0, r0, c1, c0, 0
    bic r0, r0, #0x00000001
    bic r0, r0, #0x00000004
    bic r0, r0, #0x00000800
    bic r0, r0, #0x00001000
    mcr p15, 0, r0, c1, c0, 0
    isb
    mov r0, #0
    mcr p15, 0, r0, c7, c5, 0
    dsb
    isb
    ldr r0, =mt6592_stage1_exception_vectors
    mcr p15, 0, r0, c12, c0, 0
    isb
    ldr sp, =__stack_top
    bl mvii_arm_flash_stage_main

.Lflash_stage_halt:
    wfi
    b .Lflash_stage_halt

.size _start, . - _start

.align 5
.global mt6592_stage1_exception_vectors
.type mt6592_stage1_exception_vectors, %function
mt6592_stage1_exception_vectors:
    b .Lflash_stage_unhandled_exception
    b .Lflash_stage_unhandled_exception
    b .Lflash_stage_unhandled_exception
    b .Lflash_stage_unhandled_exception
    b .Lflash_stage_data_abort
    b .Lflash_stage_unhandled_exception
    b .Lflash_stage_unhandled_exception
    b .Lflash_stage_unhandled_exception

.Lflash_stage_data_abort:
    stmdb sp!, {r0-r12}
    ldr r0, =mt6592_stage1_abort_flag
    mov r1, #1
    str r1, [r0]
    ldr r0, =mt6592_stage1_abort_resume
    ldr lr, [r0]
    cmp lr, #0
    beq .Lflash_stage_unhandled_exception
    mov r2, #0
    str r2, [r0]
    ldmia sp!, {r0-r12}
    subs pc, lr, #0

.Lflash_stage_unhandled_exception:
    wfi
    b .Lflash_stage_unhandled_exception

/* After the ROM detaches, the loader uses CPU transfers exclusively. Keep
 * the frame, CRC tables and LZ4 history in cache. No DMA or DRAM is used.
 * TTBCR.N=3 covers the low 512 MiB with a 2 KiB short-descriptor table.
 * TTBR1 walks are disabled. All unmapped entries stay zero in BSS. */
.pushsection .bss.feed_table,"aw",%nobits
.balign 2048
feed_table:
    .space 2048
.popsection

.global feed_usb_enable_cache
.type feed_usb_enable_cache, %function
feed_usb_enable_cache:
    mrc p15, 0, r0, c1, c0, 0
    orr r0, r0, #0x1000           /* instruction cache, invalidated at entry */
    mcr p15, 0, r0, c1, c0, 0
    isb
    tst r0, #5
    bxne lr
    tst r0, #(1 << 19)            /* WXN */
    bxne lr
    mrc p15, 0, r1, c2, c0, 2
    tst r1, #0x80000000           /* leave long-descriptor regimes alone */
    bxne lr

    dsb sy
    mrc p15, 0, r1, c1, c0, 1
    orr r1, r1, #(1 << 6)         /* Cortex-A7 ACTLR.SMP for L1 allocation */
    mcr p15, 0, r1, c1, c0, 1
    isb
    /* Discard any ROM-era lines for the loader's own physical SRAM. */
    ldr r1, =__image_base
    ldr r2, =__stack_top
1:  mcr p15, 0, r1, c7, c6, 1
    add r1, r1, #32
    cmp r1, r2
    blo 1b
    dsb sy

    ldr r1, =feed_table
    ldr r2, =0x0010140e           /* SRAM, privileged, normal WBWA */
    str r2, [r1, #4]
    ldr r2, =0x10000412           /* peripherals, strongly ordered, XN */
    mov r3, #0x100
2:  str r2, [r1, r3, lsl #2]
    add r2, r2, #0x100000
    add r3, r3, #1
    cmp r3, #0x120
    blo 2b
    dsb sy
    mov r2, #0x23
    mcr p15, 0, r2, c2, c0, 2
    isb
    mcr p15, 0, r1, c2, c0, 0
    mov r2, #1
    mcr p15, 0, r2, c3, c0, 0     /* domain zero, client */
    mov r2, #0
    mcr p15, 0, r2, c8, c7, 0
    dsb sy
    isb
    bic r0, r0, #(3 << 28)
    orr r0, r0, #5
    mcr p15, 0, r0, c1, c0, 0
    isb
    bx lr
.size feed_usb_enable_cache, . - feed_usb_enable_cache
