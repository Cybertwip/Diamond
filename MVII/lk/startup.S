.syntax unified
.arm
.section .text.start,"ax",%progbits
.global _start
.type _start,%function
_start:
    mov r6, r4 /* preloader boot arguments, preserved by clean_caches */
    cpsid if
#if MVII_LK_DISPLAY_TEST
    /* Match MVIILoaderLK's preloader entry and cache-disable sequence. */
    cps #0x17
    ldr sp, =__abort_stack_top
    cps #0x13
    ldr sp, =__stack_top
    mrc p15, 0, r0, c1, c0, 0
    bic r0, r0, #1
    bic r0, r0, #4
    bic r0, r0, #0x800
    bic r0, r0, #0x1000
    bic r0, r0, #0x2000
    mcr p15, 0, r0, c1, c0, 0
    isb
    mov r0, #0
    mcr p15, 0, r0, c7, c5, 0
    dsb
    isb
#else
    cps #0x13
    /* Also accept an inherited identity mapping of the transition code.
     * The original LK entry disables the MMU before using physical DRAM. */
    mrc p15, 0, r0, c1, c0, 0
    tst r0, #1
    beq 6f
    adr r1, 6f
    mcr p15, 0, r1, c7, c8, 0  /* ATS1CPR */
    isb
    mrc p15, 0, r2, c7, c4, 0  /* PAR */
    tst r2, #1
    bne fatal
    /* Compare physical and virtual page numbers. */
    lsr r1, r1, #12
    lsr r2, r2, #12
    cmp r1, r2
    bne fatal
6:
    /* Clean/invalidate inherited data caches by set/way before disabling. */
    bl clean_caches
    mrc p15, 0, r0, c1, c0, 0
    bic r0, r0, #1
    bic r0, r0, #4
    bic r0, r0, #0x800
    bic r0, r0, #0x1000
    bic r0, r0, #0x2000
    mcr p15, 0, r0, c1, c0, 0
    isb
    mov r0, #0
    mcr p15, 0, r0, c7, c5, 0
    mcr p15, 0, r0, c7, c5, 6
    mcr p15, 0, r0, c8, c7, 0
    dsb
    isb
    /* Use instruction cache for SHA-1, splash rendering and eMMC polling.
     * Data and DMA stay uncached with the MMU off. */
    mrc p15, 0, r0, c1, c0, 0
    orr r0, r0, #0x1000
    mcr p15, 0, r0, c1, c0, 0
    isb
    cps #0x17
    ldr sp, =__abort_stack_top
    cps #0x13
    ldr sp, =__stack_top
#endif
#if defined(MVII_J36_LK_JD9365) && !MVII_LK_DISPLAY_TEST
    cps #0x12
    ldr sp, =splash_irq_stack_top
    cps #0x13
#endif
    ldr r0, =vectors
    mcr p15, 0, r0, c12, c0, 0
    isb
    ldr r0, =__bss_start
    ldr r1, =__bss_end
    mov r2, #0
1:  cmp r0, r1
    strlo r2, [r0], #4
    blo 1b
    mov r0, r6
    bl lk_main
fatal:
    wfi
    b fatal

/* ARMv7 CLIDR/CCSIDR set-way clean and invalidate. */
clean_caches:
    /* Startup-only routine: no stack access until physical mapping is active. */
    mrc p15, 1, r0, c0, c0, 1
    mov r10, #0
2:  add r2, r10, r10, lsr #1
    mov r1, r0, lsr r2
    and r1, r1, #7
    cmp r1, #2
    blo 5f
    mcr p15, 2, r10, c0, c0, 0
    isb
    mrc p15, 1, r1, c0, c0, 0
    and r2, r1, #7
    add r2, r2, #4
    ubfx r4, r1, #3, #10
    clz r5, r4
    ubfx r7, r1, #13, #15
3:  mov r9, r4
4:  orr r11, r10, r9, lsl r5
    orr r11, r11, r7, lsl r2
    mcr p15, 0, r11, c7, c14, 2
    subs r9, r9, #1
    bpl 4b
    subs r7, r7, #1
    bpl 3b
5:  add r10, r10, #2
    cmp r10, #14
    blo 2b
    mov r0, #0
    mcr p15, 2, r0, c0, c0, 0
    dsb
    isb
    bx lr

.align 5
vectors:
    b fatal
    b undefined_instruction
    b unexpected_exception
    b prefetch_abort
    b data_abort
    b unexpected_exception
#if defined(MVII_J36_LK_JD9365) && !MVII_LK_DISPLAY_TEST
    b splash_irq_entry
#else
    b unexpected_exception
#endif
    b unexpected_exception
#if defined(MVII_J36_LK_JD9365) && !MVII_LK_DISPLAY_TEST
    /* Fixed physical entry points used only while zImage is identity-mapped.
     * Branches keep this ABI independent of the loader's internal link layout. */
    .pushsection .text.kernel_splash,"ax",%progbits
    .word 0x4a365301
    .word vectors
    b lk_kernel_splash_start
    b lk_splash_clock_poll
    b lk_kernel_splash_stop
    .popsection
splash_irq_entry:
    push {r0-r3, r12, lr}
    bl lk_splash_irq
    pop {r0-r3, r12, lr}
    subs pc, lr, #4
    .pushsection .bss.splash_irq_stack,"aw",%nobits
    .balign 8
    .space 8192
splash_irq_stack_top:
    .popsection
#endif
data_abort:
    push {r0-r12}
    sub r1, lr, #8              /* Save the fault PC before loading recovery LR. */
    ldr r0, =mt6592_stage1_abort_resume
    ldr lr, [r0]
    cmp lr, #0
    beq unhandled_data_abort
    mov r1, #0
    str r1, [r0]
    ldr r0, =mt6592_stage1_abort_flag
    mov r1, #1
    str r1, [r0]
    pop {r0-r12}
    subs pc, lr, #0

undefined_instruction:
    sub r1, lr, #4
    mov r0, #1
    b report_exception
prefetch_abort:
    sub r1, lr, #4
    mov r0, #3
    b report_exception
unhandled_data_abort:
    mov r0, #4
    b report_exception
unexpected_exception:
    mov r1, lr
    mov r0, #0
report_exception:
    cpsid if
    cps #0x13
    ldr sp, =__abort_stack_top
    b lk_fatal_exception

/* Read one inherited boot argument word, recovering from a synchronous
 * data abort using the same vector as the guarded display register reads.
 * r0 = physical address, r1 = output pointer, return 1 on success. */
.global lk_read_bootarg_word
.type lk_read_bootarg_word,%function
lk_read_bootarg_word:
    ldr r2, =mt6592_stage1_abort_resume
    adr r3, 1f
    str r3, [r2]
    dsb sy
    ldr r3, [r0]
    dsb sy
    mov r0, #0
    str r0, [r2]
    str r3, [r1]
    mov r0, #1
    bx lr
1:
    mov r0, #0
    bx lr

.global linux_enter
.type linux_enter,%function
linux_enter:
    cpsid if
    mrc p15, 0, r12, c1, c0, 0
    bic r12, r12, #0x1000
    mcr p15, 0, r12, c1, c0, 0
    isb
    mov r12, #0
    mcr p15, 0, r12, c7, c5, 0
    mov r3, r0
    mov r2, r1
    mov r0, #0
    mvn r1, #0
    dsb
    isb
    bx r3

/* Panic-abort firmware cannot unwind across frames. */
.global __aeabi_unwind_cpp_pr0
.type __aeabi_unwind_cpp_pr0,%function
__aeabi_unwind_cpp_pr0:
    b fatal
