ENTRY(_start)
SECTIONS {
    . = 0x40400000;
    .text : { *(.entry) *(.text*) *(.rodata*) }
    . = ALIGN(4096);
    .data : { *(.data*) *(.bss*) }
    ASSERT(. < 0x40408000, "monitor overlaps stack")
    /DISCARD/ : { *(.ARM.exidx*) *(.ARM.extab*) }
}
