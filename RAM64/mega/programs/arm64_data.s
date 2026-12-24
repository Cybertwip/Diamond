.text
.globl _ram64_program
_ram64_program:
    mov x0, #7
    add x0, x0, #5
    mov x1, #0
    str x0, [x1]
    ldr x2, [x1]
    ret
