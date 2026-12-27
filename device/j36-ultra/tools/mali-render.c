/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
/* Render the Rust dashboard's 2D and depth-tested 3D triangles on Lima, retaining LK scanout. */
#include <EGL/egl.h>
#include <EGL/eglext.h>
#include <GLES2/gl2.h>
#include <gbm.h>
#include <linux/fb.h>
#include <sys/ioctl.h>
#include <sys/file.h>
#include <fcntl.h>
#include <errno.h>
#include <unistd.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static GLuint shader(GLenum type, const char *source)
{
    GLuint id = glCreateShader(type);
    GLint ok = 0;
    glShaderSource(id, 1, &source, NULL);
    glCompileShader(id);
    glGetShaderiv(id, GL_COMPILE_STATUS, &ok);
    if (!ok) {
        char log[512];
        glGetShaderInfoLog(id, sizeof(log), NULL, log);
        fprintf(stderr, "Diamond Mali shader: %s\n", log);
        exit(1);
    }
    return id;
}

static int egl_failure(const char *stage)
{
    fprintf(stderr, "Diamond Mali %s: EGL error 0x%x\n", stage, eglGetError());
    return 1;
}

static int ack(void)
{
    return putchar(1) != EOF && fflush(stdout) == 0;
}

int main(int argc, char **argv)
{
    if (argc != 3 && argc != 4) return 1;
    int w = atoi(argv[1]), h = atoi(argv[2]);
    if (w <= 0 || h <= 0 || w > 4096 || h > 4096) return 1;
    int fb = open("/dev/fb0", O_RDWR | O_CLOEXEC);
    struct fb_fix_screeninfo fix;
    struct fb_var_screeninfo var;
    if (fb < 0 || ioctl(fb, FBIOGET_FSCREENINFO, &fix) || ioctl(fb, FBIOGET_VSCREENINFO, &var) ||
        var.xres != (unsigned)w || var.yres != (unsigned)h || var.bits_per_pixel != 32 ||
        var.red.offset != 16 || var.green.offset != 8 || var.blue.offset != 0 ||
        var.xoffset || var.yoffset || fix.line_length < (unsigned)w * 4) return 1;
    enum { ATLAS_SIDE = 1024 };
    uint8_t *atlas = malloc(ATLAS_SIDE * ATLAS_SIDE);
    if (!atlas || fread(atlas, 1, ATLAS_SIDE * ATLAS_SIDE, stdin) != ATLAS_SIDE * ATLAS_SIDE) return 1;
    int fd = open(argc == 4 ? argv[3] : "/dev/dri/renderD128", O_RDWR | O_CLOEXEC | O_NOFOLLOW);
    if (argc == 3 && fd < 0) fd = open("/dev/dri/card0", O_RDWR | O_CLOEXEC | O_NOFOLLOW);
    if (fd < 0) { perror("Diamond Mali DRM open"); return 1; }
    struct gbm_device *gbm = gbm_create_device(fd);
    if (!gbm) { perror("Diamond Mali GBM device"); return 1; }
    PFNEGLGETPLATFORMDISPLAYEXTPROC platform = (PFNEGLGETPLATFORMDISPLAYEXTPROC)eglGetProcAddress("eglGetPlatformDisplayEXT");
    EGLDisplay display = platform ? platform(EGL_PLATFORM_GBM_KHR, gbm, NULL) : eglGetDisplay((EGLNativeDisplayType)gbm);
    EGLint attr[] = {EGL_RED_SIZE,8,EGL_GREEN_SIZE,8,EGL_BLUE_SIZE,8,EGL_RENDERABLE_TYPE,EGL_OPENGL_ES2_BIT,EGL_SURFACE_TYPE,0,EGL_NONE};
    EGLint context_attr[] = {EGL_CONTEXT_CLIENT_VERSION,2,EGL_NONE};
    EGLConfig config;
    EGLint count;
    if (!eglInitialize(display,NULL,NULL)) return egl_failure("initialize");
    if (!eglBindAPI(EGL_OPENGL_ES_API)) return egl_failure("bind API");
    if (!eglChooseConfig(display,attr,&config,1,&count) || count == 0) return egl_failure("choose config");
    EGLContext context = eglCreateContext(display,config,EGL_NO_CONTEXT,context_attr);
    if (context == EGL_NO_CONTEXT) return egl_failure("create context");
    if (!eglMakeCurrent(display,EGL_NO_SURFACE,EGL_NO_SURFACE,context)) return egl_failure("make current");
    const char *renderer = (const char *)glGetString(GL_RENDERER);
    if (!renderer || (!strstr(renderer,"Mali") && !strstr(renderer,"lima") && !strstr(renderer,"Lima"))) {
        fprintf(stderr, "Diamond Mali unexpected renderer: %s\n", renderer ? renderer : "none");
        return 1;
    }
    fprintf(stderr,"Diamond renderer: %s\n",renderer);
    GLuint program = glCreateProgram();
    glAttachShader(program,shader(GL_VERTEX_SHADER,"attribute vec4 pos; attribute vec3 color; attribute vec2 uv; attribute float opacity; varying vec3 rgb; varying vec2 tex; varying float alpha; void main(){gl_Position=pos;rgb=color;tex=uv;alpha=opacity;}"));
    glAttachShader(program,shader(GL_FRAGMENT_SHADER,"precision mediump float;uniform sampler2D glyphs;uniform sampler2D artwork;varying vec3 rgb;varying vec2 tex;varying float alpha;void main(){if(tex.x>=2.0){vec4 image=texture2D(artwork,vec2(tex.x-2.0,tex.y));gl_FragColor=vec4(rgb*image.rgb,alpha*image.a);}else{float coverage=tex.x<0.0?1.0:texture2D(glyphs,tex).a;gl_FragColor=vec4(rgb,alpha*coverage);}}"));
    glBindAttribLocation(program,0,"pos");
    glBindAttribLocation(program,1,"color");
    glBindAttribLocation(program,2,"uv");
    glBindAttribLocation(program,3,"opacity");
    glLinkProgram(program);
    GLint linked;
    glGetProgramiv(program,GL_LINK_STATUS,&linked);
    if (!linked) return 1;
    glUseProgram(program);
    GLuint font_texture;
    glGenTextures(1,&font_texture);
    glActiveTexture(GL_TEXTURE0);
    glBindTexture(GL_TEXTURE_2D,font_texture);
    glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_MIN_FILTER,GL_NEAREST);
    glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_MAG_FILTER,GL_NEAREST);
    glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_WRAP_S,GL_CLAMP_TO_EDGE);
    glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_WRAP_T,GL_CLAMP_TO_EDGE);
    glTexImage2D(GL_TEXTURE_2D,0,GL_ALPHA,ATLAS_SIDE,ATLAS_SIDE,0,GL_ALPHA,GL_UNSIGNED_BYTE,atlas);
    free(atlas);
    glUniform1i(glGetUniformLocation(program,"glyphs"),0);
    glEnable(GL_BLEND);
    glBlendFunc(GL_SRC_ALPHA,GL_ONE_MINUS_SRC_ALPHA);
    GLuint fbo, texture, vbo, depth;
    glGenFramebuffers(1,&fbo);
    glBindFramebuffer(GL_FRAMEBUFFER,fbo);
    glGenTextures(1,&texture);
    glBindTexture(GL_TEXTURE_2D,texture);
    glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_MIN_FILTER,GL_NEAREST);
    glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_MAG_FILTER,GL_NEAREST);
    glTexImage2D(GL_TEXTURE_2D,0,GL_RGBA,w,h,0,GL_RGBA,GL_UNSIGNED_BYTE,NULL);
    glFramebufferTexture2D(GL_FRAMEBUFFER,GL_COLOR_ATTACHMENT0,GL_TEXTURE_2D,texture,0);
    glGenRenderbuffers(1,&depth);
    glBindRenderbuffer(GL_RENDERBUFFER,depth);
    glRenderbufferStorage(GL_RENDERBUFFER,GL_DEPTH_COMPONENT16,w,h);
    glFramebufferRenderbuffer(GL_FRAMEBUFFER,GL_DEPTH_ATTACHMENT,GL_RENDERBUFFER,depth);
    glDepthFunc(GL_LESS);
    if (glCheckFramebufferStatus(GL_FRAMEBUFFER) != GL_FRAMEBUFFER_COMPLETE) return 1;
    glViewport(0,0,w,h);
    glGenBuffers(1,&vbo);
    glBindBuffer(GL_ARRAY_BUFFER,vbo);
    glEnableVertexAttribArray(0);
    glEnableVertexAttribArray(1);
    glEnableVertexAttribArray(2);
    glEnableVertexAttribArray(3);
    glVertexAttribPointer(0,4,GL_FLOAT,GL_FALSE,10*sizeof(float),0);
    glVertexAttribPointer(1,3,GL_FLOAT,GL_FALSE,10*sizeof(float),(void *)(4*sizeof(float)));
    glVertexAttribPointer(2,2,GL_FLOAT,GL_FALSE,10*sizeof(float),(void *)(7*sizeof(float)));
    glVertexAttribPointer(3,1,GL_FLOAT,GL_FALSE,10*sizeof(float),(void *)(9*sizeof(float)));
    glBindTexture(GL_TEXTURE_2D,font_texture);
    size_t row = (size_t)w * 4;
    uint8_t *rgba = malloc(row*h), *scanout = calloc(fix.line_length,h);
    if (!rgba || !scanout || putchar(11) == EOF || fflush(stdout) != 0) return 1;
    /* Protocol 11 uploads the shared NeoGeo and Alice atlas once at startup. */
    enum { ARTWORK_WIDTH=256, ARTWORK_HEIGHT=384, ARTWORK_BYTES=ARTWORK_WIDTH*ARTWORK_HEIGHT*4 };
    uint8_t *artwork = malloc(ARTWORK_BYTES);
    if (!artwork || fread(artwork, 1, ARTWORK_BYTES, stdin) != ARTWORK_BYTES) return 1;
    GLuint artwork_texture;
    glGenTextures(1,&artwork_texture);
    glActiveTexture(GL_TEXTURE1);
    glBindTexture(GL_TEXTURE_2D,artwork_texture);
    glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_MIN_FILTER,GL_LINEAR);
    glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_MAG_FILTER,GL_LINEAR);
    glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_WRAP_S,GL_CLAMP_TO_EDGE);
    glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_WRAP_T,GL_CLAMP_TO_EDGE);
    glTexImage2D(GL_TEXTURE_2D,0,GL_RGBA,ARTWORK_WIDTH,ARTWORK_HEIGHT,0,GL_RGBA,GL_UNSIGNED_BYTE,artwork);
    free(artwork);
    glUniform1i(glGetUniformLocation(program,"artwork"),1);
    glActiveTexture(GL_TEXTURE0);
    glBindTexture(GL_TEXTURE_2D,font_texture);
    if (glGetError()!=GL_NO_ERROR || !ack()) return 1;
    uint32_t n;
    float *vertices = NULL;
    size_t capacity = 0;
    while (fread(&n,sizeof(n),1,stdin) == 1) {
        if (n == 0 || n > 1000000 || n % 3) return 1;
        size_t bytes = (size_t)n * 10 * sizeof(float);
        if (bytes > capacity) {
            float *next = realloc(vertices,bytes);
            if (!next) return 1;
            vertices = next;
            capacity = bytes;
        }
        if (fread(vertices,1,bytes,stdin) != bytes) return 1;
        glBufferData(GL_ARRAY_BUFFER,bytes,vertices,GL_STREAM_DRAW);
        glClearColor(0,0,0,1);
        glClear(GL_COLOR_BUFFER_BIT);
        /* 2D vertices have w=1; each contiguous perspective object is
         * depth-tested against itself, preserving the ordered UI layers. */
        for (uint32_t first=0; first<n;) {
            int is_3d = vertices[(size_t)first*10+3] != 1.0f;
            uint32_t end = first+3;
            while (end<n && (vertices[(size_t)end*10+3] != 1.0f) == is_3d)
                end += 3;
            if (is_3d) {
                glEnable(GL_DEPTH_TEST);
                glClear(GL_DEPTH_BUFFER_BIT);
            } else glDisable(GL_DEPTH_TEST);
            glDrawArrays(GL_TRIANGLES,first,end-first);
            first = end;
        }
        glReadPixels(0,0,w,h,GL_RGBA,GL_UNSIGNED_BYTE,rgba);
        if (glGetError() != GL_NO_ERROR) return 1;
        for (int y=0; y<h; ++y) {
            const uint8_t *src = rgba + (h-1-y)*row;
            uint8_t *dst = scanout + y*fix.line_length;
            for (int x=0; x<w; ++x,src+=4,dst+=4) {
                dst[0]=src[2]; dst[1]=src[1]; dst[2]=src[0]; dst[3]=0;
            }
        }
        size_t size = (size_t)fix.line_length*h;
        if (flock(fb, LOCK_EX | LOCK_NB) != 0) {
            /* A competing short-lived fb0 lock is not an EGL failure.
             * Drop this frame, report it as skipped (not presented) and
             * retain the GPU context for the next dashboard frame. */
            if (errno != EWOULDBLOCK && errno != EAGAIN && errno != EINTR) return 1;
            if (putchar(2) == EOF || fflush(stdout) != 0) return 1;
            continue;
        }
        ssize_t written = pwrite(fb,scanout,size,0);
        int unlocked = flock(fb, LOCK_UN);
        if (written != (ssize_t)size || unlocked != 0 || !ack()) return 1;
    }
    return ferror(stdin) ? 1 : 0;
}
