// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
#include <EGL/egl.h>
#include <EGL/eglext.h>
#include <GL/gl.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

// The X server owns the framebuffer. Probe a separate EGL device for rendering,
// using the same successful-initialization order as VirtualGL's EGL backend.
int main(int argc, char **argv)
{
    if (argc != 2) return 1;
    alarm(6);
    PFNEGLQUERYDEVICESEXTPROC devices = (void *)eglGetProcAddress("eglQueryDevicesEXT");
    PFNEGLQUERYDEVICESTRINGEXTPROC device_string = (void *)eglGetProcAddress("eglQueryDeviceStringEXT");
    PFNEGLGETPLATFORMDISPLAYEXTPROC platform = (void *)eglGetProcAddress("eglGetPlatformDisplayEXT");
    EGLDeviceEXT available[16];
    EGLint count;
    if (!devices || !device_string || !platform || !devices(16,available,&count)) return 1;
    int valid=0;
    for (int i=0; i<count; ++i) {
        EGLDisplay d=platform(EGL_PLATFORM_DEVICE_EXT,available[i],NULL);
        if (!d || !eglInitialize(d,NULL,NULL)) continue;
        int index=valid++;
        const char *ext=eglQueryString(d,EGL_EXTENSIONS);
        const char *node=device_string(available[i],EGL_DRM_RENDER_NODE_FILE_EXT);
        int hardware=node && *argv[1] && !strcmp(node,argv[1]);
        if ((hardware || (!*argv[1] && !node)) && ext && strstr(ext,"EGL_KHR_no_config_context") &&
            strstr(ext,"EGL_KHR_surfaceless_context") && eglBindAPI(EGL_OPENGL_API)) {
            EGLContext ctx=eglCreateContext(d,EGL_NO_CONFIG_KHR,EGL_NO_CONTEXT,NULL);
            if (ctx && eglMakeCurrent(d,EGL_NO_SURFACE,EGL_NO_SURFACE,ctx)) {
                const char *renderer=(const char *)glGetString(GL_RENDERER);
                if (renderer) {
                    fprintf(stderr,"Application GL renderer: %s\n",renderer);
                    printf("egl%d\n",index);
                    return 0;
                }
            }
        }
        eglTerminate(d);
    }
    return 1;
}
