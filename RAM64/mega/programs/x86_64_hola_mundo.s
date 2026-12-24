.text
.globl _ram64_program
_ram64_program:
    movl $0x616c6f48, %eax
    movl $0x6e756d20, %edx
    movl $8, %ecx
    syscall
    movl $0x000a6f64, %eax
    movl $0x00000000, %edx
    movl $3, %ecx
    syscall
    ret
