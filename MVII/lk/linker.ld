OUTPUT_ARCH(arm)
ENTRY(_start)
MEMORY { ram (rwx) : ORIGIN = 0x81e00000, LENGTH = 512K }
SECTIONS {
    .text : ALIGN(16) {
        KEEP(*(.text.start))
        . = ORIGIN(ram) + 0x800;
        KEEP(*(.text.kernel_splash))
        *(.text .text.*) *(.rodata .rodata.*)
    } > ram
    .data : ALIGN(16) { *(.data .data.*) } > ram
    .bss (NOLOAD) : ALIGN(16) {
        __bss_start = .;
        *(.bss .bss.*) *(COMMON)
        . = ALIGN(4);
        __bss_end = .;
    } > ram
    __stack_top = ORIGIN(ram) + LENGTH(ram) - 0x1000;
    __abort_stack_top = ORIGIN(ram) + LENGTH(ram);
    ASSERT(__bss_end <= __stack_top - 0x10000, "LK code/data overlaps stack")
    /DISCARD/ : { *(.comment) *(.note*) *(.ARM.exidx*) *(.ARM.extab*) }
}
