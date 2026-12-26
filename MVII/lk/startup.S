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
    /* A Cortex-A7 in AMP mode does not allocate data in L1, even with
     * SCTLR.C set. Join coherency before the first cache maintenance and
     * keep it through zImage. Linux normally sets ACTLR.SMP only *after*
     * decompression. This does not release or power any secondary CPU. */
    mrc p15, 0, r0, c1, c0, 1
    tst r0, #(1 << 6)
    bne 7f
    dsb sy
    orr r0, r0, #(1 << 6)
    mcr p15, 0, r0, c1, c0, 1
    isb
7:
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
    /* Storage transfers always run with just the instruction cache on. */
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
    /* No stack access here. Preserve r6 and r12 across set/way maintenance. */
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

/* Short-descriptor identity map used only between a completed MSDC read
 * and the next transfer. Keep the active IRQ stack and LK code in the same
 * section. Never cache the display controller's live scanout or MMIO. */
.pushsection .bss.verify_table,"aw",%nobits
.balign 16384
verify_table:
    .space 16384
.popsection

.pushsection .text.verify_cache,"ax",%progbits
.macro map_sections first, count, attributes
    ldr r1, =verify_table + (\first * 4)
    ldr r2, =(\first << 20) | \attributes
    mov r3, #\count
1:  str r2, [r1], #4
    add r2, r2, #0x100000
    subs r3, r3, #1
    bne 1b
.endm

.global lk_verify_cache_enter
.type lk_verify_cache_enter,%function
lk_verify_cache_enter:
    push {r4, lr}
    mrs r12, cpsr
    cpsid i
    mrc p15, 0, r1, c1, c0, 0   /* SCTLR */
    mrc p15, 0, r2, c2, c0, 2   /* TTBCR */
    /* Leave unexpected translation regimes alone. */
    tst r1, #5
    bne .Luncached
    tst r1, #(1 << 19)          /* WXN would prevent LK from executing */
    bne .Luncached
    tst r2, #0x80000000
    bne .Luncached
    mrc p15, 0, r3, c2, c0, 0   /* TTBR0 */
    mrc p15, 0, r4, c3, c0, 0   /* DACR */
    stmia r0, {r1-r4}
    mov r4, r1

    /* Privileged only, domain 0. Unused entries stay faulting in BSS. */
    map_sections 0x100, 0x50, 0x0412  /* peripherals, strongly ordered, XN */
    map_sections 0x800, 10,   0x141e  /* kernel at 0x80008000, WBWA, XN */
    map_sections 0x81e, 1,    0x140e  /* LK, vectors, stacks and state, WBWA */
    map_sections 0x827, 2,    0x1412  /* panel, normal non-cacheable, XN */
    map_sections 0x840, 9,    0x141e  /* ramdisk at 0x84000000, WBWA, XN */
    dsb sy
    mov r0, #0
    mcr p15, 0, r0, c2, c0, 2
    isb
    ldr r1, =verify_table
    mcr p15, 0, r1, c2, c0, 0
    mov r1, #1
    mcr p15, 0, r1, c3, c0, 0
    mcr p15, 0, r0, c8, c7, 0
    dsb sy
    isb
    bic r4, r4, #(3 << 28)      /* standard TEX and AP interpretation */
    orr r4, r4, #5              /* M | C */
    mcr p15, 0, r4, c1, c0, 0
    isb
    mov r0, #1
    b .Lentered
.Luncached:
    mov r0, #0
.Lentered:
    tst r12, #0x80
    bne 1f
    cpsie i
1:  pop {r4, pc}

.global lk_verify_cache_leave
.type lk_verify_cache_leave,%function
lk_verify_cache_leave:
    mrs r12, cpsr
    cpsid i
    push {r4-r12, lr}
    mov r6, r0
    ldr r12, [r6]
    dsb sy
    bl clean_caches
    /* No data accesses between the final clean and disabling translation. */
    mcr p15, 0, r12, c1, c0, 0
    isb
    ldmia r6, {r0-r3}
    mcr p15, 0, r1, c2, c0, 2
    isb
    mcr p15, 0, r2, c2, c0, 0
    mcr p15, 0, r3, c3, c0, 0
    mov r0, #0
    mcr p15, 0, r0, c8, c7, 0
    dsb sy
    isb
    pop {r4-r12, lr}
    tst r12, #0x80
    bne 1f
    cpsie i
1:  bx lr
.ltorg
.popsection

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
