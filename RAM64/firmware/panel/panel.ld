ENTRY(panel)
PHDRS { code PT_LOAD FLAGS(5); data PT_LOAD FLAGS(6); }
SECTIONS {
    . = BASE;
    .text : { KEEP(*(.panel_entry)) *(.text*) *(.rodata*) } :code
    .data : { *(.data*) *(.got*) } :data
    .bss (NOLOAD) : { . = ALIGN(8); __bss = .; *(.bss*) *(COMMON) . = ALIGN(8); __end = .; }
    ASSERT(panel == BASE, "panel entry moved")
    ASSERT(. <= LIMIT, "panel overlaps worker banks")
    /DISCARD/ : { *(.comment*) *(.note*) *(.ARM.exidx*) *(.ARM.extab*) }
}
