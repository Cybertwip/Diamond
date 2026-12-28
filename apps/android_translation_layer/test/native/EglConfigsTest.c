// SPDX-License-Identifier: GPL-3.0-only
// Link the real EGLImpl JNI file using -ffunction-sections -Wl,--gc-sections.
// Supply a driver with high-bit handles and enough results to span three JNI writes.
#include <assert.h>
#include <EGL/egl.h>
#include <stdint.h>
#include <stdio.h>
#include "generated_headers/com_google_android_gles_jni_EGLImpl.h"

enum { CAPACITY = 130, TOTAL = 129 };
static jlong output[CAPACITY];
static jint count;
static jint attrs[] = {EGL_BLUE_SIZE, 8, EGL_NONE};
static int released;

static EGLConfig handle(int i)
{
	return (EGLConfig)(uintptr_t)(0x81000000u + i * 16);
}

EGLBoolean eglGetConfigs(EGLDisplay dpy, EGLConfig *configs, EGLint size, EGLint *num)
{
	assert((uintptr_t)dpy == 1);
	*num = !configs || size > TOTAL ? TOTAL : size;
	if (configs)
		for (int i = 0; i < *num; i++) configs[i] = handle(i);
	return EGL_TRUE;
}

EGLBoolean bionic_eglChooseConfig(EGLDisplay dpy, EGLint *list, EGLConfig *configs, EGLint size, EGLint *num)
{
	assert(list == attrs);
	return eglGetConfigs(dpy, configs, size, num);
}

static jsize length(JNIEnv *env, jarray array)
{
	assert(array == (jarray)output);
	return CAPACITY;
}

static void putLongs(JNIEnv *env, jlongArray array, jsize offset, jsize n, const jlong *batch)
{
	assert(array == (jlongArray)output && offset >= 0 && n <= CAPACITY - offset);
	for (int i = 0; i < n; i++) output[offset+i] = batch[i];
}

static void putCount(JNIEnv *env, jintArray array, jsize offset, jsize n, const jint *value)
{
	assert(array == (jintArray)&count && !offset && n == 1);
	count = value[0];
}

static jint *getAttrs(JNIEnv *env, jintArray array, jboolean *copy)
{
	assert(array == (jintArray)attrs);
	return attrs;
}

static void releaseAttrs(JNIEnv *env, jintArray array, jint *data, jint mode)
{
	assert(data == attrs && mode == JNI_ABORT);
	released++;
}

int main(void)
{
	const struct JNINativeInterface_ functions = {
		.GetArrayLength = length, .SetLongArrayRegion = putLongs, .SetIntArrayRegion = putCount,
		.GetIntArrayElements = getAttrs, .ReleaseIntArrayElements = releaseAttrs,
	};
	JNIEnv env = &functions;
	assert(Java_com_google_android_gles_1jni_EGLImpl_native_1eglConfigs(
		&env, NULL, 1, JNI_FALSE, NULL, NULL, (jintArray)&count));
	assert(count == TOTAL && !output[0]);
	for (int choose = 0; choose <= 1; choose++) {
		for (int i = 0; i < CAPACITY; i++) output[i] = -1;
		count = 0;
		assert(Java_com_google_android_gles_1jni_EGLImpl_native_1eglConfigs(
			&env, NULL, 1, choose, choose ? (jintArray)attrs : NULL, (jlongArray)output, (jintArray)&count));
		assert(count == TOTAL && output[TOTAL] == -1 && released == choose);
		for (int i = 0; i < count; i++) assert(output[i] == (jlong)(intptr_t)handle(i));
	}
	printf("EGL config handles passed (%zu-bit pointers, %d results)\n", sizeof(void *) * 8, TOTAL);
}
