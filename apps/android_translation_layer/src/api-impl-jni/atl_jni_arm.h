/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#pragma once

#if defined(__arm__)
/* This is a forced include, so match the feature switches used by the
 * translation units that need memfd_create, asprintf and related APIs. */
#ifndef _GNU_SOURCE
#define _GNU_SOURCE
#endif

/* Parse the JDK's JNIEnv table with the host ABI first. ART's ARM JNI
 * trampolines pass float arguments in core registers or on the stack and
 * expect results in r0/r1. Only Java -> native methods use that convention. */
#include <jni.h>
#undef JNICALL
#define JNICALL __attribute__((pcs("aapcs")))
#endif
