//go:build cgo && arm64

package lan

/*
#include <arm_neon.h>
#include <stdint.h>

static void project_q8(float *out, const float *x, const uint8_t *packed,
                       const float *scale, int rows, int width) {
    for (int row=0; row<rows; ++row) {
        float32x4_t acc[8] = {0};
        const uint8_t *w = packed + row * width;
        for (int col=0; col<width; col+=32) {
            float32x4_t s = vdupq_n_f32(scale[(row*width+col)/64]);
            #pragma clang loop unroll(full)
            for (int j=0; j<4; ++j) {
                int i = col+8*j;
                int16x8_t q = vreinterpretq_s16_u16(vsubl_u8(vld1_u8(w+i), vdup_n_u8(127)));
                float32x4_t lo = vcvtq_f32_s32(vmovl_s16(vget_low_s16(q)));
                float32x4_t hi = vcvtq_f32_s32(vmovl_high_s16(q));
                acc[2*j] = vfmaq_f32(acc[2*j], vmulq_f32(lo,s), vld1q_f32(x+i));
                acc[2*j+1] = vfmaq_f32(acc[2*j+1], vmulq_f32(hi,s), vld1q_f32(x+i+4));
            }
        }
        float32x4_t lo = vaddq_f32(vaddq_f32(acc[0],acc[2]),vaddq_f32(acc[4],acc[6]));
        float32x4_t hi = vaddq_f32(vaddq_f32(acc[1],acc[3]),vaddq_f32(acc[5],acc[7]));
        out[row] = vaddvq_f32(vaddq_f32(lo,hi));
    }
}
*/
import "C"

func projectRows(out, x []float32, packed []byte, scales []float32) {
	C.project_q8((*C.float)(&out[0]), (*C.float)(&x[0]), (*C.uint8_t)(&packed[0]), (*C.float)(&scales[0]), C.int(len(out)), C.int(len(x)))
}
