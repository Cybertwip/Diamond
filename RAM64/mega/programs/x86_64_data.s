.text
.globl _ram64_program
_ram64_program:
    movl $7, %eax
    addl $5, %eax
    xorl %ecx, %ecx
    movq %rax, (%rcx)
    movq (%rcx), %rdx
    retq
