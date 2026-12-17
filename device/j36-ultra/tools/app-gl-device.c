// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
#include <EGL/egl.h>
#include <EGL/eglext.h>
#include <GL/gl.h>
#include <GL/glx.h>
#include <X11/Xutil.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static int hardware_renderer(const char *name)
{
    return name && *name && !strstr(name,"llvmpipe") && !strstr(name,"softpipe") &&
           !strstr(name,"Software Rasterizer") && !strstr(name,"SwiftShader") && !strstr(name,"swrast");
}

/* The EGL probe and X11 presentation exercise different parts of the stack.
 * Test the GLX path with the same credentials and libraries as the app. */
static int probe_error;
static int record_x_error(Display *display, XErrorEvent *event)
{
    (void)display;
    probe_error = event->error_code;
    return 0;
}

static int present(int core33)
{
    Display *d = XOpenDisplay(NULL);
    if (!d) return 1;
    int screen = DefaultScreen(d);
    int attrs[] = {GLX_DRAWABLE_TYPE, GLX_WINDOW_BIT, GLX_RENDER_TYPE, GLX_RGBA_BIT, GLX_DOUBLEBUFFER, True,
                   GLX_RED_SIZE, 8, GLX_GREEN_SIZE, 8, GLX_BLUE_SIZE, 8, None};
    int count=0;
    GLXFBConfig *configs=glXChooseFBConfig(d,screen,attrs,&count);
    if (!configs || !count) return 1;
    XVisualInfo *vi = glXGetVisualFromFBConfig(d, configs[0]);
    if (!vi) return 1;
    Window root = RootWindow(d, screen);
    XSetWindowAttributes wa = {.colormap=XCreateColormap(d, root, vi->visual, AllocNone), .override_redirect=True};
    Window win = XCreateWindow(d, root, 0, 0, 4, 4, 0, vi->depth, InputOutput, vi->visual,
                               CWColormap | CWOverrideRedirect, &wa);
    GLXContext ctx = NULL;
    if (core33) {
        PFNGLXCREATECONTEXTATTRIBSARBPROC create=(void *)glXGetProcAddress((const GLubyte*)"glXCreateContextAttribsARB");
        int attribs[]={GLX_CONTEXT_MAJOR_VERSION_ARB,3,GLX_CONTEXT_MINOR_VERSION_ARB,3,
                       GLX_CONTEXT_PROFILE_MASK_ARB,GLX_CONTEXT_CORE_PROFILE_BIT_ARB,None};
        if (create) {
            XSync(d, False);
            XErrorHandler previous = XSetErrorHandler(record_x_error);
            ctx=create(d,configs[0],NULL,True,attribs);
            XSync(d, False);
            XSetErrorHandler(previous);
            if (probe_error) return 1;
        }
    } else ctx=glXCreateContext(d, vi, NULL, True);
    XFree(configs);
    if (!win || !ctx || !glXMakeCurrent(d, win, ctx)) return 1;
    XMapWindow(d, win);
    XSync(d, False);
    glDrawBuffer(GL_BACK);
    glClearColor(0, 1, 0, 1);
    glClear(GL_COLOR_BUFFER_BIT);
    unsigned char rgb[4] = {0};
    glReadBuffer(GL_BACK);
    glReadPixels(1, 1, 1, 1, GL_RGBA, GL_UNSIGNED_BYTE, rgb);
    if (glGetError() || rgb[1] < 240 || rgb[0] > 15 || rgb[2] > 15) return 1;
    glXSwapBuffers(d, win);
    int ok = 0;
    for (int i=0; i<15 && !ok; i++) {
        XImage *pixels = XGetImage(d, win, 1, 1, 1, 1, AllPlanes, ZPixmap);
        if (pixels) {
            ok = XGetPixel(pixels,0,0) == vi->green_mask;
            XDestroyImage(pixels);
        }
        if (!ok) usleep(10000);
    }
    const char *renderer=(const char *)glGetString(GL_RENDERER);
    if (getenv("DIAMOND_REQUIRE_GPU") && !hardware_renderer(renderer)) ok=0;
    if (ok) fprintf(stderr, "X11 GL presentation passed on %s\n", renderer);
    glXMakeCurrent(d, None, NULL);
    glXDestroyContext(d, ctx);
    XDestroyWindow(d, win);
    XFreeColormap(d, wa.colormap);
    XFree(vi);
    XCloseDisplay(d);
    return ok ? 0 : 1;
}

// The X server owns the framebuffer. Probe a separate EGL device for rendering,
// using the same successful-initialization order as VirtualGL's EGL backend.
int main(int argc, char **argv)
{
    if (argc != 2) return 1;
    alarm(12);
    if (!strcmp(argv[1],"--present") || !strcmp(argv[1],"--present-core33"))
        return present(!strcmp(argv[1],"--present-core33"));
    const char *client = eglQueryString(EGL_NO_DISPLAY,EGL_EXTENSIONS);
    if (!client || !strstr(client,"EGL_EXT_platform_device")) return 1;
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
                if (renderer && (!hardware || hardware_renderer(renderer))) {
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
