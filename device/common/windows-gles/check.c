// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Runs as the guest uid in the Windows namespace before enabling WineD3D.
#define EGL_NO_X11
#include <EGL/egl.h>
#include <GLES2/gl2.h>
#include <stdio.h>
#include <string.h>

int main(void) {
    EGLDisplay display=eglGetDisplay(EGL_DEFAULT_DISPLAY);
    if (display==EGL_NO_DISPLAY || !eglInitialize(display,NULL,NULL) ||
        !eglBindAPI(EGL_OPENGL_ES_API)) return 1;
    const EGLint attrs[]={EGL_SURFACE_TYPE,EGL_PBUFFER_BIT,EGL_RENDERABLE_TYPE,EGL_OPENGL_ES2_BIT,
        EGL_RED_SIZE,8,EGL_GREEN_SIZE,8,EGL_BLUE_SIZE,8,EGL_DEPTH_SIZE,16,EGL_NONE};
    const EGLint size[]={EGL_WIDTH,16,EGL_HEIGHT,16,EGL_NONE};
    const EGLint version[]={EGL_CONTEXT_CLIENT_VERSION,2,EGL_NONE};
    EGLConfig config;
    EGLint count=0;
    if (!eglChooseConfig(display,attrs,&config,1,&count) || !count) return 2;
    EGLSurface surface=eglCreatePbufferSurface(display,config,size);
    EGLContext context=eglCreateContext(display,config,EGL_NO_CONTEXT,version);
    if (surface==EGL_NO_SURFACE || context==EGL_NO_CONTEXT ||
        !eglMakeCurrent(display,surface,surface,context)) return 3;
    const char *renderer=(const char *)glGetString(GL_RENDERER);
    if (!renderer || !strstr(renderer,"PowerVR") || !strstr(renderer,"SGX")) return 4;
    unsigned char pixel[4]={0};
    glClearColor(0.25f,0.5f,1.f,1.f);
    glClear(GL_COLOR_BUFFER_BIT);
    glReadPixels(0,0,1,1,GL_RGBA,GL_UNSIGNED_BYTE,pixel);
    if (glGetError()!=GL_NO_ERROR || pixel[0]<62 || pixel[0]>65 ||
        pixel[1]<126 || pixel[1]>129 || pixel[2]!=255) return 5;
    eglMakeCurrent(display,EGL_NO_SURFACE,EGL_NO_SURFACE,EGL_NO_CONTEXT);
    eglDestroyContext(display,context);
    eglDestroySurface(display,surface);
    eglTerminate(display);
    puts("sgx");
    return 0;
}
