// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// GL4ES owns X11 presentation. Only the offscreen EGL API crosses ABIs.
#define EGL_NO_X11
#include <EGL/egl.h>
#include <GLES2/gl2.h>
#include <dlfcn.h>
#include <limits.h>
#include <pthread.h>
#include <hybris/common/binding.h>
#include <hybris/common/hooks.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

// Android's libhardware searches absolute /vendor paths, outside the
// guest's driver mount. Resolve just the pinned gralloc module, with
// the same handle and module checks as the stock loader.
struct android_module {
    uint32_t tag,version;
    const char *id,*name,*author;
    void *methods,*dso;
};
static int load_gralloc(const char *name,const struct android_module **result) {
    if (!name || !result || strcmp(name,"gralloc")) return -1;
    static void *handle;
    if (!handle) handle=android_dlopen("/volumes/driver/system/vendor/lib/hw/gralloc.default.so",RTLD_NOW);
    struct android_module *module=handle ? android_dlsym(handle,"HMI") : NULL;
    if (!module || module->tag!=0x48574d54 || !module->id || strcmp(module->id,name)) return -1;
    module->dso=handle;
    *result=module;
    return 0;
}
static void *module_hook(const char *symbol,const char *requester) {
    // The legacy linker forwards key creation and writes to glibc, but
    // its Android read hook treats key zero as unallocated. Zero is valid
    // for the first key that EGL allocates in a fresh process.
    if (!strcmp(symbol,"pthread_getspecific") && requester &&
        (!strcmp(requester,"libIMGegl.so") || !strncmp(requester,"libGLES",7)))
        return (void *)pthread_getspecific;
    return !strcmp(symbol,"hw_get_module") ? (void *)load_gralloc : NULL;
}
__attribute__((constructor)) static void register_modules(void) {
    hybris_set_hook_callback(module_hook);
}

// The Android linker keys objects by basename. A driver opening its
// versioned GLES library and our wrapper opening a generic symlink would
// otherwise get different copies, with different current-context state.
static void *driver_library(const char *alias) {
    static const char root[]="/volumes/driver/system/vendor/lib/egl/";
    char path[PATH_MAX],resolved[PATH_MAX];
    if (snprintf(path,sizeof path,"%s%s",root,alias)>=(int)sizeof path ||
        !realpath(path,resolved) || strncmp(resolved,root,sizeof root-1) ||
        strchr(resolved+sizeof root-1,'/')) return NULL;
    return android_dlopen(resolved,RTLD_LAZY);
}
void *egl_handle, *glesv2_handle;
void hybris_egl_initialize(void) { egl_handle=driver_library("libEGL.so"); }
void hybris_glesv2_initialize(void) { glesv2_handle=driver_library("libGLESv2.so"); }
HYBRIS_IMPLEMENT_FUNCTION0(egl, EGLint, eglGetError)
HYBRIS_IMPLEMENT_FUNCTION1(egl, EGLDisplay, eglGetDisplay, EGLNativeDisplayType)
HYBRIS_IMPLEMENT_FUNCTION3(egl, EGLBoolean, eglInitialize, EGLDisplay, EGLint *, EGLint *)
HYBRIS_IMPLEMENT_FUNCTION1(egl, EGLBoolean, eglTerminate, EGLDisplay)
HYBRIS_IMPLEMENT_FUNCTION2(egl, const char *, eglQueryString, EGLDisplay, EGLint)
HYBRIS_IMPLEMENT_FUNCTION4(egl, EGLBoolean, eglGetConfigs, EGLDisplay, EGLConfig *, EGLint, EGLint *)
HYBRIS_IMPLEMENT_FUNCTION5(egl, EGLBoolean, eglChooseConfig, EGLDisplay, const EGLint *, EGLConfig *, EGLint, EGLint *)
HYBRIS_IMPLEMENT_FUNCTION4(egl, EGLBoolean, eglGetConfigAttrib, EGLDisplay, EGLConfig, EGLint, EGLint *)
HYBRIS_IMPLEMENT_FUNCTION3(egl, EGLSurface, eglCreatePbufferSurface, EGLDisplay, EGLConfig, const EGLint *)
HYBRIS_IMPLEMENT_FUNCTION2(egl, EGLBoolean, eglDestroySurface, EGLDisplay, EGLSurface)
HYBRIS_IMPLEMENT_FUNCTION4(egl, EGLBoolean, eglQuerySurface, EGLDisplay, EGLSurface, EGLint, EGLint *)
HYBRIS_IMPLEMENT_FUNCTION1(egl, EGLBoolean, eglBindAPI, EGLenum)
HYBRIS_IMPLEMENT_FUNCTION0(egl, EGLenum, eglQueryAPI)
HYBRIS_IMPLEMENT_FUNCTION0(egl, EGLBoolean, eglReleaseThread)
HYBRIS_IMPLEMENT_FUNCTION4(egl, EGLContext, eglCreateContext, EGLDisplay, EGLConfig, EGLContext, const EGLint *)
HYBRIS_IMPLEMENT_FUNCTION2(egl, EGLBoolean, eglDestroyContext, EGLDisplay, EGLContext)
EGLBoolean eglMakeCurrent(EGLDisplay display,EGLSurface draw,EGLSurface read,EGLContext context) {
    static EGLBoolean (*make_current)(EGLDisplay,EGLSurface,EGLSurface,EGLContext);
    static int reported;
    HYBRIS_DLSYSM(egl,&make_current,"eglMakeCurrent")
    if (!make_current || !make_current(display,draw,read,context)) return EGL_FALSE;
    if (context!=EGL_NO_CONTEXT && !reported) {
        const char *renderer=(const char *)glGetString(GL_RENDERER);
        if (!renderer || !strstr(renderer,"PowerVR") || !strstr(renderer,"SGX")) {
            make_current(display,EGL_NO_SURFACE,EGL_NO_SURFACE,EGL_NO_CONTEXT);
            return EGL_FALSE;
        }
        if (getenv("DIAMOND_WINDOWS_GLES")) fputs("diamond-gles: sgx-context\n",stderr);
        reported=1;
    }
    return EGL_TRUE;
}
HYBRIS_IMPLEMENT_FUNCTION0(egl, EGLContext, eglGetCurrentContext)
HYBRIS_IMPLEMENT_FUNCTION1(egl, EGLSurface, eglGetCurrentSurface, EGLint)
HYBRIS_IMPLEMENT_FUNCTION0(egl, EGLDisplay, eglGetCurrentDisplay)
HYBRIS_IMPLEMENT_FUNCTION4(egl, EGLBoolean, eglQueryContext, EGLDisplay, EGLContext, EGLint, EGLint *)
HYBRIS_IMPLEMENT_FUNCTION2(egl, EGLBoolean, eglSwapBuffers, EGLDisplay, EGLSurface)
HYBRIS_IMPLEMENT_FUNCTION2(egl, EGLBoolean, eglSwapInterval, EGLDisplay, EGLint)

typedef __eglMustCastToProperFunctionPointerType Proc;
Proc eglGetProcAddress(const char *name) {
    // Never return a soft-float driver entry point for a core GL call.
    // The compiled GLES2 wrappers provide the hard-float ABI to GL4ES.
    static void *self;
    if (!name || (strncmp(name,"gl",2) && strncmp(name,"egl",3))) return NULL;
    if (!self) self=dlopen("/volumes/gl/android.so",RTLD_NOW|RTLD_LOCAL);
    Proc wrapped=self ? (Proc)dlsym(self,name) : NULL;
    if (wrapped) return wrapped;
    // These optional functions have only integer and pointer arguments.
    static const char *const extensions[]={
        "glMapBufferOES", "glUnmapBufferOES", "glGetBufferPointervOES",
        "glBindVertexArrayOES", "glGenVertexArraysOES", "glDeleteVertexArraysOES",
        "glIsVertexArrayOES", "glDiscardFramebufferEXT", NULL
    };
    for (int i=0;extensions[i];++i) if (!strcmp(name,extensions[i])) {
        Proc (*resolve)(const char *)=NULL;
        HYBRIS_DLSYSM(egl,&resolve,"eglGetProcAddress")
        return resolve ? resolve(name) : NULL;
    }
    return NULL;
}
