#include <EGL/egl.h>

#include "../defines.h"
#include "../util.h"

#include "../../libandroid/native_window.h"

#include "../generated_headers/com_google_android_gles_jni_EGLImpl.h"

// helpers from android source (TODO: either use GetIntArrayElements, or figure out if GetPrimitiveArrayCritical is superior and use it everywhere if so)
static jint *get_int_array_crit(JNIEnv *env, jintArray array)
{
	if (array != NULL) {
		return (jint *)(*env)->GetPrimitiveArrayCritical(env, array, (jboolean *)0);
	} else {
		return (jint *)NULL; // FIXME - do apps expect us to use some default?
	}
}

static void release_int_array_crit(JNIEnv *env, jintArray array, jint *base)
{
	if (array != NULL) {
		(*env)->ReleasePrimitiveArrayCritical(env, array, base, JNI_ABORT);
	}
}

// ---

static jlong *get_long_array_crit(JNIEnv *env, jlongArray array)
{
	if (array != NULL) {
		return (jlong *)(*env)->GetPrimitiveArrayCritical(env, array, (jboolean *)0);
	} else {
		return (jlong *)NULL; // FIXME - do apps expect us to use some default?
	}
}

JNIEXPORT jlong JNICALL Java_com_google_android_gles_1jni_EGLImpl_native_1eglCreateContext(JNIEnv *env, jobject this, jlong egl_display, jlong egl_config, jlong share_context, jintArray attrib_list)
{
	printf("env: %p, this: %p, egl_display: %p, egl_config: %p, share_context: %p, attrib_list: %p\n", env, this, _PTR(egl_display), _PTR(egl_config), _PTR(share_context), attrib_list);

	jint *attrib_base = get_int_array_crit(env, attrib_list);

	EGLContext egl_context = eglCreateContext(_PTR(egl_display), _PTR(egl_config), _PTR(share_context), attrib_base);

	if (!egl_context) {
		/* GLES1 (explicit EGL_CONTEXT_CLIENT_VERSION=1, or the legacy default of no
		 * version at all) is no longer available: since Mesa 23.1.0 (May 2023) builds
		 * with -Dgles1=disabled (all mainstream distros) drop the OpenGL ES 1.x code
		 * entirely, eglCreateContext fails with EGL_BAD_CONFIG
		 * (https://gitlab.freedesktop.org/mesa/mesa/-/issues/9038). Old apps still call
		 * the ES1 fixed-function API, so for those requests create a desktop GL compatibility
		 * context instead: it implements exactly that fixed-function pipeline. It is configless
		 * (EGL_KHR_no_config_context), hence compatible with any config/surface */
		int client_version = 1;
		if (attrib_base) {
			for (EGLint *a = attrib_base; *a != EGL_NONE; a += 2) {
				if (a[0] == EGL_CONTEXT_CLIENT_VERSION) {
					client_version = a[1];
					break;
				}
			}
		}
		if (client_version == 1) {
			printf("HACK: eglCreateContext failed for GLES1; Creating desktop GL compatibility context instead, which should be mostly compatible. If possible switch to a GLES1 supporting driver. (eg. Mesa build with '-D gles1=enabled')\n");
			EGLenum prev_api = eglQueryAPI();
			eglBindAPI(EGL_OPENGL_API);
			egl_context = eglCreateContext(_PTR(egl_display), (EGLConfig)0, _PTR(share_context), NULL);
			eglBindAPI(prev_api);
		}
	}
	printf("egl_context: %p\n", egl_context);

	release_int_array_crit(env, attrib_list, attrib_base);

	return _INTPTR(egl_context);
}

JNIEXPORT jboolean JNICALL Java_com_google_android_gles_1jni_EGLImpl_native_1eglChooseConfig(JNIEnv *env, jobject this, jlong egl_display, jintArray attrib_list, jlongArray egl_configs, jint config_size, jintArray num_config)
{
	int ret;

	if (num_config && (*env)->GetArrayLength(env, num_config) < 1) {
		(*env)->ThrowNew(env, (*env)->FindClass(env, "java/lang/IllegalArgumentException"), "num_config length < 1");
		return JNI_FALSE;
	}
	jint *attrib_base = get_int_array_crit(env, attrib_list);
	jlong *configs_base = get_long_array_crit(env, egl_configs);
	EGLint num = 0;

	ret = bionic_eglChooseConfig(_PTR(egl_display), attrib_base, egl_configs ? _PTR(configs_base) : NULL, config_size, &num);
	printf(".. eglChooseConfig: egl_display: %w64x, egl_configs: %p, _PTR(configs_base): %p, config_size: %d, num_config: %d\n", egl_display, egl_configs, _PTR(configs_base), config_size, num);

	release_int_array_crit(env, attrib_list, attrib_base);
	if (egl_configs != NULL)
		(*env)->ReleasePrimitiveArrayCritical(env, egl_configs, configs_base, ret ? 0 : JNI_ABORT);
	if (num_config != NULL) { // AOSP: the count also when eglChooseConfig() failed
		jint out = num;
		(*env)->SetIntArrayRegion(env, num_config, 0, 1, &out);
	}

	return ret ? JNI_TRUE : JNI_FALSE;
}

JNIEXPORT jlong JNICALL Java_com_google_android_gles_1jni_EGLImpl_native_1eglCreateWindowSurface(JNIEnv *env, jobject this, jlong display, jlong config, jobject surface, jintArray _attrib_list)
{
	struct ANativeWindow *native_window = ANativeWindow_fromSurface(env, surface);
	/* AOSP jni_eglCreateWindowSurface(): a Surface without a native window */
	if (!native_window) {
		(*env)->ThrowNew(env, (*env)->FindClass(env, "java/lang/IllegalArgumentException"), "Make sure the SurfaceView or associated SurfaceHolder has a valid Surface");
		return 0;
	}
	EGLint *attrib_list = get_int_array_crit(env, _attrib_list);
	EGLSurface ret = bionic_eglCreateWindowSurface(_PTR(display), _PTR(config), native_window, attrib_list);
	release_int_array_crit(env, _attrib_list, attrib_list);
	ANativeWindow_release(native_window);
	return _INTPTR(ret);
}

JNIEXPORT jlong JNICALL Java_com_google_android_gles_1jni_EGLImpl_native_1eglGetDisplay(JNIEnv *env, jobject this, jobject display)
{
	return _INTPTR(bionic_eglGetDisplay(0)); // FIXME: why is display passed as an Object??? how do we get an integer from that
}

JNIEXPORT jboolean JNICALL Java_com_google_android_gles_1jni_EGLImpl_native_1eglInitialize(JNIEnv *env, jobject this, jlong display, jintArray _major_minor)
{
	if (_major_minor && (*env)->GetArrayLength(env, _major_minor) < 2) {
		(*env)->ThrowNew(env, (*env)->FindClass(env, "java/lang/IllegalArgumentException"), "major_minor length < 2");
		return JNI_FALSE;
	}
	/* AOSP jni_eglInitialize(): major_minor may be null, and EGL10 exposes only EGL 1.0 */
	bool ret = eglInitialize(_PTR(display), NULL, NULL);
	if (ret && _major_minor) {
		jint out[2] = {1, 0};
		(*env)->SetIntArrayRegion(env, _major_minor, 0, 2, out);
	}
	return ret ? JNI_TRUE : JNI_FALSE;
}

JNIEXPORT jboolean JNICALL Java_com_google_android_gles_1jni_EGLImpl_native_1eglGetConfigAttrib(JNIEnv *env, jobject this, jlong display, jlong config, jint attribute, jintArray _value)
{
	if (!_value || (*env)->GetArrayLength(env, _value) < 1) {
		(*env)->ThrowNew(env, (*env)->FindClass(env, "java/lang/IllegalArgumentException"), "value == null or length < 1");
		return JNI_FALSE;
	}
	EGLint v = 0;
	bool ret = bionic_eglGetConfigAttrib(_PTR(display), _PTR(config), attribute, &v);
	if (ret) {
		jint out = v;
		(*env)->SetIntArrayRegion(env, _value, 0, 1, &out);
	}
	return ret ? JNI_TRUE : JNI_FALSE;
}

JNIEXPORT jboolean JNICALL Java_com_google_android_gles_1jni_EGLImpl_native_1eglMakeCurrent(JNIEnv *env, jobject this, jlong display, jlong draw_surface, jlong read_surface, jlong context)
{
	return bionic_eglMakeCurrent(_PTR(display), _PTR(draw_surface), _PTR(read_surface), _PTR(context));
}

JNIEXPORT jboolean JNICALL Java_com_google_android_gles_1jni_EGLImpl_native_1eglSwapBuffers(JNIEnv *env, jobject this, jlong display, jlong surface)
{
	return bionic_eglSwapBuffers(_PTR(display), _PTR(surface));
}

JNIEXPORT jboolean JNICALL Java_com_google_android_gles_1jni_EGLImpl_native_1eglDestroySurface(JNIEnv *env, jobject this, jlong display, jlong surface)
{
	return bionic_eglDestroySurface(_PTR(display), _PTR(surface));
}

JNIEXPORT jboolean JNICALL Java_com_google_android_gles_1jni_EGLImpl_native_1eglDestroyContext(JNIEnv *env, jobject this, jlong display, jlong context)
{
	return eglDestroyContext(_PTR(display), _PTR(context));
}

JNIEXPORT jlong JNICALL Java_com_google_android_gles_1jni_EGLImpl_native_1eglCreatePbufferSurface(JNIEnv *env, jobject this, jlong display, jlong config, jintArray _attrib_list)
{
	EGLint *attrib_list = get_int_array_crit(env, _attrib_list);
	EGLSurface ret = bionic_eglCreatePbufferSurface(_PTR(display), _PTR(config), attrib_list);
	release_int_array_crit(env, _attrib_list, attrib_list);
	return _INTPTR(ret);
}

JNIEXPORT jlong JNICALL Java_com_google_android_gles_1jni_EGLImpl_native_1eglGetCurrentContext(JNIEnv *env, jobject this)
{
	return _INTPTR(eglGetCurrentContext());
}

JNIEXPORT jlong JNICALL Java_com_google_android_gles_1jni_EGLImpl_native_1eglGetCurrentDisplay(JNIEnv *env, jobject this)
{
	return _INTPTR(eglGetCurrentDisplay());
}

JNIEXPORT jboolean JNICALL Java_com_google_android_gles_1jni_EGLImpl_native_1eglSwapInterval(JNIEnv *env, jobject this, jlong display, jint interval)
{
	return eglSwapInterval(_PTR(display), interval);
}

JNIEXPORT jlong JNICALL Java_com_google_android_gles_1jni_EGLImpl_native_1eglGetCurrentSurface(JNIEnv *env, jobject this, jint readdraw)
{
	return _INTPTR(eglGetCurrentSurface(readdraw));
}

JNIEXPORT jboolean JNICALL Java_com_google_android_gles_1jni_EGLImpl_native_1eglQueryContext(JNIEnv *env, jobject this, jlong display, jlong context, jint attribute, jintArray value)
{
	EGLint v = 0;
	EGLBoolean ret = eglQueryContext(_PTR(display), _PTR(context), attribute, &v);
	jint value_out = v;
	(*env)->SetIntArrayRegion(env, value, 0, 1, &value_out);
	return ret;
}

JNIEXPORT jboolean JNICALL Java_com_google_android_gles_1jni_EGLImpl_native_1eglQuerySurface(JNIEnv *env, jobject this, jlong display, jlong surface, jint attribute, jintArray value)
{
	EGLint v = 0;
	EGLBoolean ret = bionic_eglQuerySurface(_PTR(display), _PTR(surface), attribute, &v);
	jint value_out = v;
	(*env)->SetIntArrayRegion(env, value, 0, 1, &value_out);
	return ret;
}

JNIEXPORT jstring JNICALL Java_com_google_android_gles_1jni_EGLImpl_native_1eglQueryString(JNIEnv *env, jobject this, jlong display, jint name)
{
	const char *ret = eglQueryString(_PTR(display), name);
	return ret ? (*env)->NewStringUTF(env, ret) : NULL;
}

JNIEXPORT jboolean JNICALL Java_com_google_android_gles_1jni_EGLImpl_native_1eglBindAPI(JNIEnv *env, jclass this, jint api)
{
	return eglBindAPI(api);
}

JNIEXPORT jint JNICALL Java_com_google_android_gles_1jni_EGLImpl_native_1eglGetError(JNIEnv *env, jclass this)
{
	return eglGetError();
}
