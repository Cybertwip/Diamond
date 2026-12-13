/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
/* QEMU Versatile/PB RAM layout only. No TV firmware addresses. */
ENTRY(_start)
MEMORY { ram (rwx) : ORIGIN = 0x10000, LENGTH = 64M - 0x10000 }
PHDRS { code PT_LOAD FLAGS(5); data PT_LOAD FLAGS(6); }
SECTIONS {
    .text : { KEEP(*(.start)) *(.text*) *(.rodata*) } >ram :code
    .data : { *(.data*) } >ram :data
    .bss (NOLOAD) : {
        . = ALIGN(8);
        __zero = .;
        *(.bss*) *(COMMON)
        . = ALIGN(8);
        __end = .;
    } >ram :data
    __stack = ORIGIN(ram) + LENGTH(ram);
    ASSERT(__end < __stack - 65536, "TV RAM budget exceeded")
}
