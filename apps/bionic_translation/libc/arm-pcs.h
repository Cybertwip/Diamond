#pragma once

/* Android armeabi-v7a passes floating-point values in core registers even
 * on a VFP CPU. The host ARMhf ABI uses VFP registers. */
#if defined(__arm__) && defined(__ARM_PCS_VFP)
#define BIONIC_PCS __attribute__((pcs("aapcs")))
#else
#define BIONIC_PCS
#endif
