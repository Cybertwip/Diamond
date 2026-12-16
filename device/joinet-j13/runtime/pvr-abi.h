// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// ARM32 softfp imports used by pvr-render. Keep this small enough to build
// with a freestanding Clang and the pinned GS702C libraries alone.
#pragma once
#include <stddef.h>
#include <stdint.h>

// Linux fbdev 32-bit UAPI. Preserve all opaque fields on FBIOPAN_DISPLAY.
enum {
    FBIOGET_VSCREENINFO = 0x4600, FBIOGET_FSCREENINFO = 0x4602,
    FBIOPAN_DISPLAY = 0x4606, FB_TYPE_PACKED_PIXELS = 0, FB_VISUAL_TRUECOLOR = 2
};
struct fb_fix_screeninfo {
    char id[16];
    uint32_t smem_start, smem_len, type, type_aux, visual;
    uint16_t xpanstep, ypanstep, ywrapstep;
    uint32_t line_length, remaining[5];
};
struct fb_bitfield { uint32_t offset, length, msb_right; };
struct fb_var_screeninfo {
    uint32_t xres, yres, xres_virtual, yres_virtual;
    uint32_t xoffset, yoffset, bits_per_pixel, grayscale;
    struct fb_bitfield red, green, blue, transp;
    uint32_t remaining[20];
};

// EGL 1.4 pbuffer support.
typedef void *EGLDisplay, *EGLConfig, *EGLContext, *EGLSurface;
typedef int32_t EGLint;
typedef uint32_t EGLBoolean, EGLenum;
#define EGL_DEFAULT_DISPLAY NULL
#define EGL_NO_DISPLAY NULL
#define EGL_NO_SURFACE NULL
#define EGL_NO_CONTEXT NULL
enum {
    EGL_PBUFFER_BIT = 1, EGL_OPENGL_ES2_BIT = 4,
    EGL_BLUE_SIZE = 0x3022, EGL_GREEN_SIZE = 0x3023, EGL_RED_SIZE = 0x3024,
    EGL_DEPTH_SIZE = 0x3025, EGL_SURFACE_TYPE = 0x3033, EGL_NONE = 0x3038,
    EGL_RENDERABLE_TYPE = 0x3040, EGL_HEIGHT = 0x3056, EGL_WIDTH = 0x3057,
    EGL_CONTEXT_CLIENT_VERSION = 0x3098, EGL_OPENGL_ES_API = 0x30a0
};
EGLDisplay eglGetDisplay(void *);
EGLint eglGetError(void);
EGLBoolean eglInitialize(EGLDisplay, EGLint *, EGLint *);
EGLBoolean eglBindAPI(EGLenum);
EGLBoolean eglChooseConfig(EGLDisplay, const EGLint *, EGLConfig *, EGLint, EGLint *);
EGLSurface eglCreatePbufferSurface(EGLDisplay, EGLConfig, const EGLint *);
EGLContext eglCreateContext(EGLDisplay, EGLConfig, EGLContext, const EGLint *);
EGLBoolean eglMakeCurrent(EGLDisplay, EGLSurface, EGLSurface, EGLContext);
void (*eglGetProcAddress(const char *))(void);

// OpenGL ES 2.0.
typedef uint32_t GLenum, GLuint, GLbitfield;
typedef int32_t GLint, GLsizei;
typedef uint8_t GLboolean, GLubyte;
enum {
    GL_FALSE = 0, GL_ZERO = 0, GL_ONE = 1, GL_NO_ERROR = 0, GL_TRIANGLES = 4,
    GL_DEPTH_BUFFER_BIT = 0x0100, GL_COLOR_BUFFER_BIT = 0x4000,
    GL_SRC_ALPHA = 0x0302, GL_ONE_MINUS_SRC_ALPHA = 0x0303,
    GL_DEPTH_TEST = 0x0b71, GL_BLEND = 0x0be2, GL_TEXTURE_2D = 0x0de1,
    GL_UNSIGNED_BYTE = 0x1401, GL_FLOAT = 0x1406, GL_ALPHA = 0x1906, GL_RGBA = 0x1908,
    GL_RENDERER = 0x1f01, GL_NEAREST = 0x2600, GL_LINEAR = 0x2601,
    GL_TEXTURE_MAG_FILTER = 0x2800, GL_TEXTURE_MIN_FILTER = 0x2801,
    GL_TEXTURE_WRAP_S = 0x2802, GL_TEXTURE_WRAP_T = 0x2803, GL_CLAMP_TO_EDGE = 0x812f,
    GL_TEXTURE0 = 0x84c0, GL_ARRAY_BUFFER = 0x8892, GL_STREAM_DRAW = 0x88e0,
    GL_FRAGMENT_SHADER = 0x8b30, GL_VERTEX_SHADER = 0x8b31,
    GL_COMPILE_STATUS = 0x8b81, GL_LINK_STATUS = 0x8b82
};
enum {
    GL_FRAMEBUFFER = 0x8d40, GL_RENDERBUFFER = 0x8d41,
    GL_COLOR_ATTACHMENT0 = 0x8ce0, GL_DEPTH_ATTACHMENT = 0x8d00,
    GL_DEPTH_COMPONENT16 = 0x81a5, GL_FRAMEBUFFER_COMPLETE = 0x8cd5,
    GL_IMPLEMENTATION_COLOR_READ_FORMAT = 0x8b9b, GL_IMPLEMENTATION_COLOR_READ_TYPE = 0x8b9a
};
void glGenFramebuffers(GLsizei, GLuint *);
void glBindFramebuffer(GLenum, GLuint);
void glGenRenderbuffers(GLsizei, GLuint *);
void glBindRenderbuffer(GLenum, GLuint);
void glRenderbufferStorage(GLenum, GLenum, GLsizei, GLsizei);
void glFramebufferRenderbuffer(GLenum, GLenum, GLenum, GLuint);
GLenum glCheckFramebufferStatus(GLenum);
void glFinish(void);
void glGetIntegerv(GLenum, GLint *);
void glActiveTexture(GLenum);
void glAttachShader(GLuint, GLuint);
void glBindAttribLocation(GLuint, GLuint, const char *);
void glBindBuffer(GLenum, GLuint);
void glBindTexture(GLenum, GLuint);
void glBlendFuncSeparate(GLenum, GLenum, GLenum, GLenum);
void glBufferData(GLenum, ptrdiff_t, const void *, GLenum);
void glClear(GLbitfield);
void glClearColor(float, float, float, float);
void glCompileShader(GLuint);
GLuint glCreateProgram(void);
GLuint glCreateShader(GLenum);
void glDeleteShader(GLuint);
void glDisable(GLenum);
void glDrawArrays(GLenum, GLint, GLsizei);
void glEnable(GLenum);
void glEnableVertexAttribArray(GLuint);
void glGenBuffers(GLsizei, GLuint *);
void glGenTextures(GLsizei, GLuint *);
GLenum glGetError(void);
void glGetProgramiv(GLuint, GLenum, GLint *);
void glGetShaderiv(GLuint, GLenum, GLint *);
void glGetShaderInfoLog(GLuint, GLsizei, GLsizei *, char *);
const GLubyte *glGetString(GLenum);
GLint glGetUniformLocation(GLuint, const char *);
void glLinkProgram(GLuint);
enum { GL_SCISSOR_TEST = 0x0C11 };
void glScissor(GLint, GLint, GLsizei, GLsizei);
void glReadPixels(GLint, GLint, GLsizei, GLsizei, GLenum, GLenum, void *);
void glShaderSource(GLuint, GLsizei, const char *const *, const GLint *);
void glTexImage2D(GLenum, GLint, GLint, GLsizei, GLsizei, GLint, GLenum, GLenum, const void *);
void glTexSubImage2D(GLenum, GLint, GLint, GLint, GLsizei, GLsizei, GLenum, GLenum, const void *);
void glTexParameteri(GLenum, GLenum, GLint);
void glUniform1i(GLint, GLint);
void glUniform2f(GLint, float, float);
void glUseProgram(GLuint);
void glVertexAttribPointer(GLuint, GLint, GLenum, GLboolean, GLsizei, const void *);
void glViewport(GLint, GLint, GLsizei, GLsizei);
