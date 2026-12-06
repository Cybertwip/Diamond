// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Fused, center-sampled YUV420 downscaling and scanout conversion for the
// handheld's native widths. Other sizes, transfer ranges and matrices use swscale.
#if defined(__ARM_NEON)
#include <arm_neon.h>

static uint8x8_t sample_luma_or_chroma(const uint8_t *p, int step) {
    switch (step) {
    case 1: return vld1_u8(p);
    case 2: return vld2_u8(p).val[1];
    case 3: return vld3_u8(p).val[1];
    default: return vld4_u8(p).val[2];
    }
}

// Shrink large 4:2:0 planes before uploading to the handheld GPU. At a
// 3:1 reduction this sends one ninth as many bytes over the texture path.
static bool reduce_yuv(const AVFrame *src, AVFrame *dst) {
    int step=src->width/dst->width;
    if (step<1 || step>4 || src->width!=dst->width*step || src->height!=dst->height*step)
        return false;
    for (int plane=0;plane<3;plane++) {
        int width=plane ? dst->width/2 : dst->width;
        int height=plane ? dst->height/2 : dst->height;
        for (int row=0;row<height;row++) {
            const uint8_t *in=src->data[plane]+(row*step+step/2)*src->linesize[plane];
            uint8_t *out=dst->data[plane]+row*dst->linesize[plane];
            int x=0;
            for (;x+8<=width;x+=8) vst1_u8(out+x,sample_luma_or_chroma(in+x*step,step));
            for (;x<width;x++) out[x]=in[x*step+step/2];
        }
    }
    return true;
}

static int16x8_t centered(uint8x8_t v, int16_t offset) {
    return vsubq_s16(vreinterpretq_s16_u16(vmovl_u8(v)),vdupq_n_s16(offset));
}

static bool scale_scanout(const AVFrame *src, AVFrame *dst) {
    if (src->format!=AV_PIX_FMT_YUV420P || src->color_range==AVCOL_RANGE_JPEG ||
        dst->width%16 || !(av_get_cpu_flags()&AV_CPU_FLAG_NEON)) return false;
    int step=src->width/dst->width;
    if (step<1 || step>4 || src->width!=dst->width*step || src->height!=dst->height*step)
        return false;
    bool hd=src->colorspace==AVCOL_SPC_BT709;
    if (!hd && src->colorspace!=AVCOL_SPC_UNSPECIFIED && src->colorspace!=AVCOL_SPC_SMPTE170M &&
        src->colorspace!=AVCOL_SPC_BT470BG) return false;
    for (int row=0;row<dst->height;row++) {
        int sy=row*step+step/2;
        const uint8_t *y=src->data[0]+sy*src->linesize[0];
        const uint8_t *u=src->data[1]+(sy/2)*src->linesize[1];
        const uint8_t *v=src->data[2]+(sy/2)*src->linesize[2];
        uint8_t *out=dst->data[0]+row*dst->linesize[0];
        for (int x=0;x<dst->width;x+=16) {
            uint8x8_t cb=sample_luma_or_chroma(u+x*step/2,step);
            uint8x8_t cr=sample_luma_or_chroma(v+x*step/2,step);
            uint8x8x2_t uu=vzip_u8(cb,cb), vv=vzip_u8(cr,cr);
            for (int half=0;half<2;half++) {
                int16x8_t yy=vmulq_n_s16(centered(sample_luma_or_chroma(y+(x+half*8)*step,step),16),75);
                int16x8_t du=centered(uu.val[half],128),dv=centered(vv.val[half],128);
                uint8x8_t r=vqrshrun_n_s16(vqaddq_s16(yy,vmulq_n_s16(dv,hd?115:102)),6);
                uint8x8_t g=vqrshrun_n_s16(vsubq_s16(yy,vmlaq_n_s16(vmulq_n_s16(du,hd?14:25),dv,hd?34:52)),6);
                uint8x8_t b=vqrshrun_n_s16(vqaddq_s16(yy,vmulq_n_s16(du,hd?135:129)),6);
                uint8x8x4_t pixels={{b,g,r,vdup_n_u8(255)}};
                if (dst->format==AV_PIX_FMT_RGBA) {pixels.val[0]=r;pixels.val[2]=b;}
                vst4_u8(out+(x+half*8)*4,pixels);
            }
        }
    }
    return true;
}
#else
static bool reduce_yuv(const AVFrame *src, AVFrame *dst) {(void)src;(void)dst;return false;}
static bool scale_scanout(const AVFrame *src, AVFrame *dst) {(void)src;(void)dst;return false;}
#endif
