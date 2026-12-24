.text
.globl _ram64_program
_ram64_program:
    movz w0, #0x6f48
    movk w0, #0x616c, lsl #16
    movz w2, #0x6d20
    movk w2, #0x6e75, lsl #16
    movz w1, #8
    svc #0x64
    movz w0, #0x6f64
    movk w0, #0x000a, lsl #16
    movz w2, #0x0000
    movz w1, #3
    svc #0x64
    ret
