// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Entry for a C-only ARM executable linked to the stock GS702C Bionic.
// No host crt, C++ runtime, static constructors or destructors are involved.
#include <stdint.h>

typedef int Main(int, char **, char **);
extern Main main;
extern void __libc_init(void *, void (*)(void), Main *, const void *) __attribute__((noreturn));

__attribute__((used,noreturn)) static void start_bionic(void *stack) {
    static const intptr_t empty[] = { -1, 0 };
    static const intptr_t *const arrays[] = { empty, empty, empty };
    __libc_init(stack, 0, main, arrays);
}

__attribute__((naked,noreturn)) void _start(void) {
    __asm__("mov r0, sp\n"
            "b start_bionic");
}
