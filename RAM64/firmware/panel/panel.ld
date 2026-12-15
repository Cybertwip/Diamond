ENTRY(panel)
SECTIONS {
    . = BASE;
    .text : { KEEP(*(.panel_entry)) *(.text*) *(.rodata*) }
    .data : { *(.data*) *(.got*) }
    .bss (NOLOAD) : { . = ALIGN(8); __bss = .; *(.bss*) *(COMMON) . = ALIGN(8); __end = .; }
    ASSERT(panel == BASE, "panel entry moved")
    ASSERT(. <= LIMIT, "panel overlaps worker banks")
    /DISCARD/ : { *(.comment*) *(.note*) *(.ARM.exidx*) *(.ARM.extab*) }
}
