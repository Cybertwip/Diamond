ENTRY(_start)
SECTIONS {
    . = BASE;
    .text : { KEEP(*(.entry)) KEEP(*(.text.uart_*)) *(.text*) *(.rodata*) }
    __pool_bytes = POOL_BYTES;
    ASSERT(. - BASE < 0x8000, "resident kernel overlaps stack")
    /* Pixi's entry stub moves this tail before using the stack or
       initializing the mailbox. No payload may reach the RAM pool. */
    .pixi_controls : { KEEP(*(.pixi_controls)) }
    __size = . - BASE;
    .data : { *(.data*) *(.got*) *(.bss*) *(COMMON) }
    ASSERT(SIZEOF(.data) == 0, "no absolute writable state in relocatable images")
    ASSERT(__size <= 0x14000, "boot payload overlaps worker pool")
    __uart_read = DEFINED(uart_read) ? uart_read - BASE : 0;
    __uart_write = DEFINED(uart_write) ? uart_write - BASE : 0;
    /DISCARD/ : { *(.comment*) *(.note*) *(.ARM.exidx*) *(.ARM.extab*) }
}
