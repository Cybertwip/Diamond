/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#pragma once

#include_next <jni.h>

#if defined(__arm__) && defined(__ARM_PCS_VFP)
/* Only Java -> native entry points use Android's base PCS. Include the
 * host JDK first so calls back through JNIEnv retain the armhf ABI. */
#undef JNICALL
#define JNICALL __attribute__((pcs("aapcs")))
#endif
