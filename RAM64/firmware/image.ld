ENTRY(_start)
SECTIONS {
    . = BASE;
    .text : { KEEP(*(.entry)) KEEP(*(.text.uart_*)) *(.text*) *(.rodata*) }
    __pool_bytes = POOL_BYTES;
    __size = . - BASE;
    .data : { *(.data*) *(.got*) *(.bss*) *(COMMON) }
    ASSERT(SIZEOF(.data) == 0, "no absolute writable state in relocatable images")
    ASSERT(__size < 0x8000, "kernel overlaps stack")
    __uart_read = DEFINED(uart_read) ? uart_read - BASE : 0;
    __uart_write = DEFINED(uart_write) ? uart_write - BASE : 0;
    /DISCARD/ : { *(.comment*) *(.note*) *(.ARM.exidx*) *(.ARM.extab*) }
}
