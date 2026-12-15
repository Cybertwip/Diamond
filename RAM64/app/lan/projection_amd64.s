#include "textflag.h"

// 32 independent FP32 accumulators per vocabulary row, with one scale
// broadcast per pair of 32-weight groups. The caller validates both sizes.
TEXT ·projectAVX2(SB),NOSPLIT,$0-48
    MOVQ out+0(FP), AX
    MOVQ x+8(FP), BX
    MOVQ packed+16(FP), CX
    MOVQ scales+24(FP), DX
    MOVQ rows+32(FP), R8
    MOVQ width+40(FP), R9
    MOVL $0x42fe0000, R10
    VMOVD R10, X8
    VBROADCASTSS X8, Y8
row:
    VXORPS Y0, Y0, Y0
    VXORPS Y1, Y1, Y1
    VXORPS Y2, Y2, Y2
    VXORPS Y3, Y3, Y3
    XORQ SI, SI
block:
    VBROADCASTSS (DX), Y9
    ADDQ $4, DX
group:
    VPMOVZXBD 0(CX), Y4
    VPMOVZXBD 8(CX), Y5
    VPMOVZXBD 16(CX), Y6
    VPMOVZXBD 24(CX), Y7
    VCVTDQ2PS Y4, Y4
    VCVTDQ2PS Y5, Y5
    VCVTDQ2PS Y6, Y6
    VCVTDQ2PS Y7, Y7
    VSUBPS Y8, Y4, Y4
    VSUBPS Y8, Y5, Y5
    VSUBPS Y8, Y6, Y6
    VSUBPS Y8, Y7, Y7
    VMULPS Y9, Y4, Y4
    VMULPS Y9, Y5, Y5
    VMULPS Y9, Y6, Y6
    VMULPS Y9, Y7, Y7
    VFMADD231PS 0(BX)(SI*4), Y4, Y0
    VFMADD231PS 32(BX)(SI*4), Y5, Y1
    VFMADD231PS 64(BX)(SI*4), Y6, Y2
    VFMADD231PS 96(BX)(SI*4), Y7, Y3
    ADDQ $32, CX
    ADDQ $32, SI
    TESTQ $32, SI
    JNZ group
    CMPQ SI, R9
    JL block
    VADDPS Y1, Y0, Y0
    VADDPS Y3, Y2, Y2
    VADDPS Y2, Y0, Y0
    VEXTRACTF128 $1, Y0, X1
    VADDPS X1, X0, X0
    VHADDPS X0, X0, X0
    VHADDPS X0, X0, X0
    VMOVSS X0, (AX)
    ADDQ $4, AX
    DECQ R8
    JNZ row
    VZEROUPPER
    RET
