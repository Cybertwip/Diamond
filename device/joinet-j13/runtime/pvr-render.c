// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// SGX540 on the GS702C. Use the tablet's own Bionic and vendor EGL in a
// separate process. No SurfaceFlinger, modeset or ownership of DRM resources.
// The dashboard continues on fbdev if the GLES handshake fails.
#ifdef J13_PVR_SYSTEM_HEADERS
#define EGL_NO_X11
#include <EGL/egl.h>
#include <GLES2/gl2.h>
#include <linux/fb.h>
#else
#include "pvr-abi.h"
#endif
#include "pvr-gralloc.h"
#include <stdint.h>
#include <stddef.h>

_Static_assert(sizeof(void *) == 4 && sizeof(struct fb_fix_screeninfo) == 68 &&
    offsetof(struct fb_fix_screeninfo, ypanstep) == 38 &&
    offsetof(struct fb_fix_screeninfo, line_length) == 44 &&
    sizeof(struct fb_var_screeninfo) == 160 && offsetof(struct fb_var_screeninfo, blue) == 56,
    "Unexpected J13 ARM32 fbdev layout");

// The stock Android EABI is softfp. Do not include host or armhf libc headers.
extern int read(int, void *, size_t);
extern int write(int, const void *, size_t);
extern int open(const char *, int, ...);
extern int close(int);
extern int socketpair(int, int, int, int *);
extern int pthread_create(long *, const void *, void *(*)(void *), void *);
extern int pthread_join(long, void **);
extern int lseek(int, int, int);
extern int usleep(unsigned);
extern int ioctl(int, unsigned, ...);
extern void *mmap(void *, size_t, int, int, int, int);
extern void *realloc(void *, size_t);
extern void *memcpy(void *, const void *, size_t);
extern int strcmp(const char *, const char *);
extern char *strstr(const char *, const char *);
extern int fdprintf(int, const char *, ...);

enum { WIDTH = 1024, HEIGHT = 600, ATLAS = 1024, ART_WIDTH = 256, ART_HEIGHT = 384, MAX_VERTICES = 1000000 };
static uint8_t pixels[ATLAS][ATLAS * 4];
static struct fb_var_screeninfo var;
static struct fb_fix_screeninfo fix;
static uint8_t *mapping;
static int fb;
static const struct gralloc_module *gralloc;
enum {LEFT=320, TOP=108, RIGHT=WIDTH-LEFT, BOTTOM=HEIGHT-TOP};
enum { STRIP_TOP=TOP, STRIP_HEIGHT=HEIGHT-2*STRIP_TOP };
// Each pair has an optional second target for overlap with scanout. SCISSOR
// is a partial update of FULL when a separate tile could not be allocated.
enum frame { FULL, FULL_ALT, TILE, TILE_ALT, STRIP, STRIP_ALT, SCISSOR };
static struct native_buffer buffers[SCISSOR];
static GLuint fbos[SCISSOR];
static enum frame target_of(enum frame frame) {
    if (frame == SCISSOR || (frame == STRIP && !fbos[STRIP])) return FULL;
    return frame;
}
enum material { SOLID, GLYPH, TEXTURED, APPLICATION, RESTING, MATERIAL_COUNT };
static GLuint programs[MATERIAL_COUNT];
enum { BGRA_EXT = 0x80e1 };
static GLenum read_format = GL_RGBA;

static int receive(void *dest, size_t size) {
    uint8_t *p = dest;
    while (size) {
        int n = read(0, p, size);
        if (n <= 0) return 0;
        p += n;
        size -= n;
    }
    return 1;
}

static int reply(uint8_t code) {
    return write(1, &code, 1) == 1;
}

static int framebuffer(void) {
    fb = open("/dev/fb0", 2);
    if (fb < 0) fb = open("/dev/graphics/fb0", 2);
    if (fb < 0 || ioctl(fb, FBIOGET_FSCREENINFO, &fix) || ioctl(fb, FBIOGET_VSCREENINFO, &var))
        return 0;
    // Match the dashboard's act_fb correction and retain the selected page.
    if (fix.id[sizeof(fix.id)-1] || strcmp(fix.id,"act_fb") || fix.type != FB_TYPE_PACKED_PIXELS ||
        fix.visual != FB_VISUAL_TRUECOLOR || var.xres != WIDTH || var.yres != HEIGHT ||
        var.bits_per_pixel != 32 || var.xoffset || var.xres_virtual < WIDTH ||
        var.yoffset > var.yres_virtual || var.yres_virtual-var.yoffset < HEIGHT ||
        var.red.length != 8 || var.green.length != 8 || var.blue.length != 8 ||
        var.green.offset != 8 || !((var.red.offset == 0 && var.blue.offset == 16) ||
                                  (var.red.offset == 16 && var.blue.offset == 0)) ||
        fix.line_length < WIDTH*4 || fix.smem_len > 128*1024*1024 ||
        (uint64_t)fix.line_length * (var.yoffset + HEIGHT) > fix.smem_len) return 0;
    void *base = mmap(NULL, fix.smem_len, 3 /* read/write */, 1 /* shared */, fb, 0);
    if (base == (void *)-1) return 0;
    mapping = base;
    return 1;
}

// The native buffer and its EGL image live for the entire worker process,
// like the pbuffer and GL context. There is no window queue or ownership
// transfer. No pointer into a locked buffer survives unlock.
static void buffer_ref(void *unused) { (void)unused; }

static GLuint shared_target(EGLDisplay d, struct native_buffer *out, int width, int height) {
    typedef void *(*CreateImage)(EGLDisplay, EGLContext, EGLenum, void *, const EGLint *);
    typedef void (*BindImage)(GLenum, void *);
    CreateImage create = (CreateImage)eglGetProcAddress("eglCreateImageKHR");
    BindImage bind = (BindImage)eglGetProcAddress("glEGLImageTargetRenderbufferStorageOES");
    const struct gralloc_module *module = NULL;
    struct alloc_device *device = NULL;
    if (!create || !bind || hw_get_module("gralloc", &module) || !module ||
        module->tag != MODULE_TAG || !module->id || strcmp(module->id,"gralloc") ||
        !module->lock || !module->unlock || !module->methods || !module->methods->open ||
        module->methods->open(module,"gpu0",&device) || !device || !device->alloc) return 0;

    *out = (struct native_buffer){
        .magic = NATIVE_BUFFER_MAGIC, .version = sizeof(*out),
        .inc_ref = buffer_ref, .dec_ref = buffer_ref,
        .width = width, .height = height, .format = RGBA_8888, .usage = HW_RENDER | SW_READ_OFTEN
    };
    if (device->alloc(device,width,height,out->format,out->usage,&out->handle,&out->stride) ||
        !out->handle || out->stride < width || out->stride > 4096) return 0;
    void *image = create(d,EGL_NO_CONTEXT,NATIVE_BUFFER_ANDROID,out,NULL);
    if (!image) return 0;
    GLuint target, color, depth;
    glGenFramebuffers(1,&target);
    glBindFramebuffer(GL_FRAMEBUFFER,target);
    glGenRenderbuffers(1,&color);
    glBindRenderbuffer(GL_RENDERBUFFER,color);
    bind(GL_RENDERBUFFER,image);
    glFramebufferRenderbuffer(GL_FRAMEBUFFER,GL_COLOR_ATTACHMENT0,GL_RENDERBUFFER,color);
    glGenRenderbuffers(1,&depth);
    glBindRenderbuffer(GL_RENDERBUFFER,depth);
    glRenderbufferStorage(GL_RENDERBUFFER,GL_DEPTH_COMPONENT16,width,height);
    glFramebufferRenderbuffer(GL_FRAMEBUFFER,GL_DEPTH_ATTACHMENT,GL_RENDERBUFFER,depth);
    if (glCheckFramebufferStatus(GL_FRAMEBUFFER) != GL_FRAMEBUFFER_COMPLETE ||
        glGetError() != GL_NO_ERROR) return 0;
    gralloc = module;
    return target;
}

static int context(void) {
    EGLDisplay d = eglGetDisplay(EGL_DEFAULT_DISPLAY);
    if (d == EGL_NO_DISPLAY || !eglInitialize(d, NULL, NULL) || !eglBindAPI(EGL_OPENGL_ES_API))
        return 0;
    const EGLint attrs[] = {
        EGL_SURFACE_TYPE, EGL_PBUFFER_BIT, EGL_RENDERABLE_TYPE, EGL_OPENGL_ES2_BIT,
        EGL_RED_SIZE, 8, EGL_GREEN_SIZE, 8, EGL_BLUE_SIZE, 8, EGL_DEPTH_SIZE, 16, EGL_NONE
    };
    const EGLint size[] = { EGL_WIDTH, WIDTH, EGL_HEIGHT, HEIGHT, EGL_NONE };
    const EGLint version[] = { EGL_CONTEXT_CLIENT_VERSION, 2, EGL_NONE };
    EGLConfig config;
    EGLint count;
    if (!eglChooseConfig(d,attrs,&config,1,&count) || !count) return 0;
    EGLSurface s = eglCreatePbufferSurface(d,config,size);
    EGLContext c = eglCreateContext(d,config,EGL_NO_CONTEXT,version);
    if (s == EGL_NO_SURFACE || c == EGL_NO_CONTEXT || !eglMakeCurrent(d,s,s,c)) return 0;
    const char *renderer = (const char *)glGetString(GL_RENDERER);
    if (!renderer || !strstr(renderer,"PowerVR") || !strstr(renderer,"540")) return 0;
    fdprintf(2, "Diamond GLES2 renderer %s\n",renderer);
    fdprintf(2, "SGX scanout R%u G%u B%u\n",var.red.offset,var.green.offset,var.blue.offset);
    fbos[FULL] = shared_target(d,&buffers[FULL],WIDTH,HEIGHT);
    if (fbos[FULL]) {
        // A small render target avoids resolving and synchronizing a full
        // 1024x600 buffer when only the center of Home changes.
        fbos[TILE] = shared_target(d,&buffers[TILE],RIGHT-LEFT,BOTTOM-TOP);
        if (!fbos[TILE]) glGetError();
        fbos[STRIP] = shared_target(d,&buffers[STRIP],WIDTH,STRIP_HEIGHT);
        if (!fbos[STRIP]) glGetError();
        // Prioritize scrolling on memory-constrained systems. If an allocation
        // fails, the renderer waits for that buffer's copy before reusing it.
        for (int i=STRIP;i>=FULL;i-=2) {
            if (!fbos[i]) continue;
            fbos[i+1] = shared_target(d,&buffers[i+1],buffers[i].width,buffers[i].height);
            if (!fbos[i+1]) glGetError();
        }
        glBindFramebuffer(GL_FRAMEBUFFER,fbos[FULL]);
        fdprintf(2,"SGX mesh buffer %s\n",fbos[TILE] ? "384x384" : "unavailable");
        fdprintf(2,"SGX shared RGBA buffer, stride %d\n",buffers[FULL].stride);
    } else {
        // Keep the original pbuffer available on allocation or import failure.
        glBindFramebuffer(GL_FRAMEBUFFER,0);
        glGetError();
        GLint format = 0, type = 0;
        glGetIntegerv(GL_IMPLEMENTATION_COLOR_READ_FORMAT,&format);
        glGetIntegerv(GL_IMPLEMENTATION_COLOR_READ_TYPE,&type);
        if (format == BGRA_EXT && type == GL_UNSIGNED_BYTE) read_format = BGRA_EXT;
        fdprintf(2,"SGX pbuffer readback 0x%x\n",read_format);
    }
    return 1;
}

static int attach(GLuint program, GLenum type, const char *src) {
    GLuint shader = glCreateShader(type);
    glShaderSource(shader,1,&src,NULL);
    glCompileShader(shader);
    GLint ok;
    glGetShaderiv(shader,GL_COMPILE_STATUS,&ok);
    if (!ok) {
        char log[512] = {0};
        glGetShaderInfoLog(shader,sizeof(log),NULL,log);
        fdprintf(2,"SGX shader compile failed %s\n", log);
        return 0;
    }
    glAttachShader(program,shader);
    glDeleteShader(shader);
    return 1;
}

static void texture(unsigned unit, GLint filter) {
    GLuint id;
    glGenTextures(1,&id);
    glActiveTexture(GL_TEXTURE0+unit);
    glBindTexture(GL_TEXTURE_2D,id);
    glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_MIN_FILTER,filter);
    glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_MAG_FILTER,filter);
    glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_WRAP_S,GL_CLAMP_TO_EDGE);
    glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_WRAP_T,GL_CLAMP_TO_EDGE);
}

// The dashboard tags each triangle with a U range. Remove the tag in the
// vertex shader before mediump interpolation. At U=4..5 the same precision
// can otherwise select several adjacent app pixels as one during a scroll.
static enum material material_at(const float *vertex) {
    float u = vertex[7];
    return u < 0.f ? SOLID : u < 2.f ? GLYPH : u < 4.f ? TEXTURED : u < 6.f ? APPLICATION : RESTING;
}

static int program(enum material material, int inverted) {
    static const char *const fragments[MATERIAL_COUNT] = {
        [SOLID] =
            "precision mediump float; uniform bool swap_rb; varying vec3 rgb; varying float alpha;"
            "void main(){vec4 c=vec4(rgb,alpha);gl_FragColor=swap_rb?c.bgra:c;}",
        [GLYPH] =
            "precision mediump float; uniform sampler2D glyphs; uniform bool swap_rb;"
            "varying vec3 rgb; varying vec2 tex; varying float alpha;"
            "void main(){vec4 c=vec4(rgb,alpha*texture2D(glyphs,tex).a);gl_FragColor=swap_rb?c.bgra:c;}",
        [RESTING] =
            "precision mediump float; uniform sampler2D poses; uniform bool swap_rb;"
            "varying vec2 tex; varying float alpha; void main(){vec4 c=texture2D(poses,tex);c.a*=alpha;gl_FragColor=swap_rb?c.bgra:c;}",
        [TEXTURED] =
            "precision mediump float; uniform sampler2D artwork; uniform bool swap_rb;"
            "varying vec3 rgb; varying vec2 tex; varying float alpha;"
            "void main(){vec4 c=vec4(rgb,alpha)*texture2D(artwork,tex);"
            "gl_FragColor=swap_rb?c.bgra:c;}",
        [APPLICATION] =
            "precision mediump float; uniform sampler2D app; uniform bool swap_rb;"
            "varying vec2 tex; void main(){vec4 c=vec4(texture2D(app,tex).bgr,1.0);"
            "gl_FragColor=swap_rb?c.bgra:c;}"
    };
    GLuint p = programs[material] = glCreateProgram();
    if (!attach(p,GL_VERTEX_SHADER,
        "attribute vec4 pos; attribute vec3 color; attribute vec2 uv; attribute float opacity;"
        "uniform vec2 flip,tag; varying mediump vec3 rgb; varying mediump vec2 tex; varying mediump float alpha;"
        "void main(){gl_Position=vec4(pos.xy*flip,pos.zw);rgb=color;alpha=opacity;tex=uv-tag;}") ||
        !attach(p,GL_FRAGMENT_SHADER,fragments[material])) return 0;
    const char *names[] = {"pos","color","uv","opacity"};
    for (unsigned i=0;i<4;i++) glBindAttribLocation(p,i,names[i]);
    glLinkProgram(p);
    GLint ok;
    glGetProgramiv(p,GL_LINK_STATUS,&ok);
    if (!ok) return 0;
    glUseProgram(p);
    glUniform2f(glGetUniformLocation(p,"flip"), inverted ? -1.f : 1.f, inverted ? 1.f : -1.f);
    glUniform2f(glGetUniformLocation(p,"tag"),material == RESTING ? 6.f :
                material == APPLICATION ? 4.f : material == TEXTURED ? 2.f : 0.f,0.f);
    // SGX writes RGBA bytes. Use the scanout bitfields directly here. The
    // CPU splash uses packed RGB words, and BGRA readback already swaps R/B.
    glUniform1i(glGetUniformLocation(p,"swap_rb"),(var.red.offset == 16) != (read_format == BGRA_EXT));
    if (material == RESTING) glUniform1i(glGetUniformLocation(p,"poses"),3);
    if (material == GLYPH) glUniform1i(glGetUniformLocation(p,"glyphs"),0);
    if (material == TEXTURED) glUniform1i(glGetUniformLocation(p,"artwork"),1);
    if (material == APPLICATION) glUniform1i(glGetUniformLocation(p,"app"),2);
    return 1;
}

static int setup(int inverted) {
    for (int i=0; i<MATERIAL_COUNT; ++i) if (!program(i,inverted)) return 0;
    glViewport(0,0,WIDTH,HEIGHT);
    glEnable(GL_BLEND);
    glBlendFuncSeparate(GL_SRC_ALPHA,GL_ONE_MINUS_SRC_ALPHA,GL_ZERO,GL_ONE);
    glClearColor(0,0,0,1);
    GLuint vbo;
    glGenBuffers(1,&vbo);
    glBindBuffer(GL_ARRAY_BUFFER,vbo);
    const int sizes[] = {4,3,2,1};
    for (unsigned i=0,off=0;i<4;i++) {
        glEnableVertexAttribArray(i);
        glVertexAttribPointer(i,sizes[i],GL_FLOAT,GL_FALSE,40,(const void *)(uintptr_t)off);
        off += sizes[i]*4;
    }
    texture(0,GL_LINEAR);
    if (!receive(pixels, ATLAS*ATLAS)) return 0;
    glTexImage2D(GL_TEXTURE_2D,0,GL_ALPHA,ATLAS,ATLAS,0,GL_ALPHA,GL_UNSIGNED_BYTE,pixels);
    if (glGetError() != GL_NO_ERROR || !reply(14)) return 0;
    texture(1,GL_LINEAR);
    if (!receive(pixels,ART_WIDTH*ART_HEIGHT*4)) return 0;
    glTexImage2D(GL_TEXTURE_2D,0,GL_RGBA,ART_WIDTH,ART_HEIGHT,0,GL_RGBA,GL_UNSIGNED_BYTE,pixels);
    texture(3,GL_LINEAR);
    if (!receive(pixels,ATLAS*ATLAS*4)) return 0;
    glTexImage2D(GL_TEXTURE_2D,0,GL_RGBA,ATLAS,ATLAS,0,GL_RGBA,GL_UNSIGNED_BYTE,pixels);
    texture(2,GL_NEAREST);
    glTexImage2D(GL_TEXTURE_2D,0,GL_RGBA,1,1,0,GL_RGBA,GL_UNSIGNED_BYTE,pixels);
    return glGetError() == GL_NO_ERROR && reply(1);
}

static int copy_frame(uint8_t *page, enum frame frame) {
    const int tile = frame == TILE || frame == TILE_ALT;
    const int partial = tile || frame == SCISSOR;
    const int strip = frame == STRIP || frame == STRIP_ALT;
    const struct native_buffer *target = &buffers[target_of(frame)];
    void *src = pixels;
    unsigned stride = WIDTH*4;
    if (gralloc) {
        if (gralloc->lock(gralloc,target->handle,SW_READ_OFTEN,0,0,target->width,target->height,&src)) return 0;
        stride = target->stride*4;
    } else {
        if (partial) {
            glReadPixels(LEFT,TOP,RIGHT-LEFT,BOTTOM-TOP,read_format,GL_UNSIGNED_BYTE,src);
            stride = (RIGHT-LEFT)*4;
        } else if (strip) {
            glReadPixels(0,STRIP_TOP,WIDTH,STRIP_HEIGHT,read_format,GL_UNSIGNED_BYTE,src);
        } else {
            if (fix.line_length == stride) src = page;
            glReadPixels(0,0,WIDTH,HEIGHT,read_format,GL_UNSIGNED_BYTE,src);
        }
        if (glGetError() != GL_NO_ERROR) return 0;
    }
    if (src && src != page) {
        if (strip) {
            uint8_t *p = (uint8_t *)src + (gralloc && !fbos[STRIP] ? STRIP_TOP*stride : 0);
            for (unsigned y=0;y<STRIP_HEIGHT;y++,p+=stride)
                memcpy(page+(y+STRIP_TOP)*fix.line_length,p,WIDTH*4);
        } else if (partial) {
            uint8_t *p = (uint8_t *)src + (gralloc && !tile ? TOP*stride+LEFT*4 : 0);
            for (unsigned y=TOP;y<BOTTOM;y++,p+=stride) memcpy(page+y*fix.line_length+LEFT*4,p,(RIGHT-LEFT)*4);
        } else {
            for (unsigned y=0;y<HEIGHT;y++) memcpy(page+y*fix.line_length,(uint8_t *)src+y*stride,WIDTH*4);
        }
    }
    if (gralloc && gralloc->unlock(gralloc,target->handle)) return 0;
    return src != NULL;
}

// The stock driver's FBIO_WAITFORVSYNC succeeds immediately. The display
// engine's counter advances once per real panel refresh (about 17.9 ms).
static int vsync_fd = -1;
static uint32_t last_refresh;
static int have_refresh;
static unsigned back_y;
static int flipping;

static int refresh_count(uint32_t *count) {
    char buf[16];
    if (lseek(vsync_fd,0,0) != 0) return 0;
    int n = read(vsync_fd,buf,sizeof(buf));
    if (n > 0 && buf[n-1] == '\n') --n;
    if (n < 1 || n > 10) return 0;
    uint32_t value = 0;
    for (int i=0;i<n;i++) {
        unsigned digit = (unsigned)(buf[i]-'0');
        if (digit > 9 || value > (UINT32_MAX-digit)/10) return 0;
        value = value*10 + digit;
    }
    *count = value;
    return 1;
}

static void pace(void) {
    static unsigned samples, late, single;
    if (vsync_fd < 0) return;
    // A full scene can also follow the panel when rendering and scanout
    // overlap. Keep the slower cadence for synchronous pbuffer readback.
    const unsigned target = gralloc ? 1U : 2U;
    for (unsigned attempt=0;attempt<48;attempt++) {
        uint32_t now;
        if (!refresh_count(&now)) break;
        uint32_t elapsed = now-last_refresh;
        if (!have_refresh || elapsed >= target) {
            // Report one continuous animation sample. Long gaps are normal
            // on static pages and after the display has been asleep.
            if (have_refresh && samples < 120) {
                if (elapsed > 8) {
                    samples = late = single = 0;
                } else {
                    if (target == 1) single++;
                    if (elapsed > target) late++;
                    if (++samples == 120)
                        fdprintf(2,"SGX pacing: %u/120 on time, %u single-refresh targets\n",
                                 samples-late,single);
                }
            }
            last_refresh = now;
            have_refresh = 1;
            return;
        }
        usleep(750);
    }
    vsync_fd = -1;
    fdprintf(2,"SGX refresh counter unavailable, continuing without pacing\n");
}

static void presentation_init(void) {
    back_y = var.yoffset;
    // The dashboard owns the original page for its CPU fallback. Alternate
    // between the other two only on the measured triple-buffer layout.
    if (var.yres_virtual != 3*HEIGHT || var.yoffset%HEIGHT || !fix.ypanstep ||
        HEIGHT%fix.ypanstep || (uint64_t)fix.line_length*3*HEIGHT > fix.smem_len) return;
    back_y = (var.yoffset+HEIGHT)%(3*HEIGHT);
    flipping = 1;
    vsync_fd = open("/sys/devices/platform/act_de.1/display/de/vsync_cnt",0);
    fdprintf(2,"SGX page flips, refresh counter %s\n",vsync_fd < 0 ? "unavailable" : "enabled");
}

static int present(enum frame frame) {
    if (!copy_frame(mapping+back_y*fix.line_length,frame)) return 0;
    __sync_synchronize();
    if (flipping) {
        struct fb_var_screeninfo next = var;
        next.yoffset = back_y;
        pace();
        if (ioctl(fb,FBIOPAN_DISPLAY,&next) == 0) {
            // Page offsets are 0, HEIGHT and 2*HEIGHT, in any order.
            back_y = 3*HEIGHT - var.yoffset - back_y;
            return 1;
        }
        fdprintf(2,"SGX page change failed, returning to the original page\n");
        // The completed page contains both the surround and the tile.
        // Preserve them together if the driver stops accepting page flips.
        memcpy(mapping+var.yoffset*fix.line_length,mapping+back_y*fix.line_length,HEIGHT*fix.line_length);
        flipping = 0;
        back_y = var.yoffset;
        __sync_synchronize();
    }
    if (ioctl(fb,FBIOPAN_DISPLAY,&var) == 0) return 1;
    struct fb_var_screeninfo live;
    return !ioctl(fb,FBIOGET_VSCREENINFO,&live) && live.yoffset==var.yoffset &&
           live.xoffset==var.xoffset && live.xres==WIDTH && live.yres==HEIGHT;
}

// Keep GL on its owning thread. Transfer one finished buffer at a time to
// the display thread. It alone owns back_y, the refresh counter and page
// flips until it exits. The dashboard permits two packets in flight, so
// render N+1 during the copy and refresh wait of N without another queue.
static long display_thread;
static int display_fds[2], threaded;
static int pending = -1;

static void *scanout(void *unused) {
    (void)unused;
    uint8_t frame;
    while (read(display_fds[1],&frame,1) == 1) {
        uint8_t ok = present(frame);
        // A static screen may have no next packet to wake the GL thread.
        // Always acknowledge here, after the page is on screen.
        if (!reply(ok)) ok = 0;
        if (write(display_fds[1],&ok,1) != 1 || !ok) break;
    }
    close(display_fds[1]);
    return NULL;
}

static void start_scanout(void) {
    if (!gralloc || !flipping || socketpair(1 /* AF_UNIX */,1 /* SOCK_STREAM */,0,display_fds)) return;
    if (pthread_create(&display_thread,NULL,scanout,NULL)) {
        close(display_fds[0]);
        close(display_fds[1]);
        return;
    }
    threaded = 1;
    fdprintf(2,"SGX asynchronous scanout, paired targets full %u mesh %u swipe %u\n",
             !!fbos[FULL_ALT],!!fbos[TILE_ALT],!!fbos[STRIP_ALT]);
}

static int wait_scanout(void) {
    if (pending < 0) return 1;
    uint8_t ok;
    pending = -1;
    return read(display_fds[0],&ok,1) == 1 && ok;
}

static int submit(enum frame frame) {
    if (gralloc) {
        glFinish();
        if (glGetError() != GL_NO_ERROR) return 0;
    }
    if (!threaded) return present(frame) && reply(1);
    uint8_t request = frame;
    if (!wait_scanout() || write(display_fds[0],&request,1) != 1) return 0;
    pending = target_of(frame);
    return 1;
}

struct app_texture { unsigned width, height; int current; };

// Texture unit 2 remains bound after setup. Keep its allocation across
// pages but only accept row updates against the preceding app frame.
static int update_app(struct app_texture *app, int rows) {
    uint32_t info[2];
    if (!receive(info,sizeof(info))) return 0;
    unsigned y = 0, width = info[0], height = info[1];
    if (rows) {
        y = info[0];
        if (!app->current || y >= app->height || height > app->height-y) return 0;
        if (!height) return y == 0; // Overlay-only frame, no pixel payload.
        width = app->width;
    } else if (!width || !height || width > WIDTH || height > HEIGHT) return 0;
    if (!receive(pixels,width*height*4)) return 0;
    if (rows || (width == app->width && height == app->height)) {
        glTexSubImage2D(GL_TEXTURE_2D,0,0,y,width,height,GL_RGBA,GL_UNSIGNED_BYTE,pixels);
    } else {
        glTexImage2D(GL_TEXTURE_2D,0,GL_RGBA,width,height,0,GL_RGBA,GL_UNSIGNED_BYTE,pixels);
        app->width = width;
        app->height = height;
    }
    app->current = 1;
    return 1;
}

static int frames(void) {
    float *v = NULL;
    size_t capacity = 0;
    uint32_t header;
    unsigned full = 0;
    struct app_texture app = {0};
    glScissor(LEFT,TOP,RIGHT-LEFT,BOTTOM-TOP);
    while (receive(&header,sizeof(header)) && header) {
        // The dashboard compares both static layers before sending a
        // central crop. Both pages must already have a complete surround.
        int partial = (header & 0x40000000U) != 0;
        int strip = (header & 0x20000000U) != 0;
        int has_app = header >> 31;
        int rows = (header & 0x10000000U) != 0;
        if ((partial || strip) && (full < 2 || has_app || (partial && strip))) return 1;
        if (rows && !has_app) return 1;
        if (!partial && !strip && full < 2) full++;
        uint32_t n = header & 0x0fffffff;
        if (!n || n > MAX_VERTICES || n%3) return 1;
        size_t bytes = n*40;
        if (bytes > capacity) {
            v = realloc(v,bytes);
            if (!v) return 1;
            capacity = bytes;
        }
        if (!receive(v,bytes)) return 1;
        if (has_app) {
            if (!update_app(&app,rows)) return 1;
        } else app.current = 0;
        enum frame frame = strip ? STRIP : partial ? (fbos[TILE] ? TILE : SCISSOR) : FULL;
        if ((int)target_of(frame) == pending) {
            if (frame != SCISSOR && fbos[frame+1]) ++frame;
            else if (!wait_scanout()) return 1;
        }
        glBindFramebuffer(GL_FRAMEBUFFER,fbos[target_of(frame)]);
        if (frame == SCISSOR) glEnable(GL_SCISSOR_TEST);
        else glDisable(GL_SCISSOR_TEST);
        // Shift the origin without changing the projection or scale.
        glViewport(frame == TILE || frame == TILE_ALT ? -LEFT : 0,
                   strip && fbos[STRIP] ? -STRIP_TOP : frame == TILE || frame == TILE_ALT ? -TOP : 0,WIDTH,HEIGHT);
        glBufferData(GL_ARRAY_BUFFER,bytes,v,GL_STREAM_DRAW);
        glClear(GL_COLOR_BUFFER_BIT);
        // Most pixels are solid gradients or meshes. Don't evaluate the
        // texture branches there. Keep the original triangle and depth order.
        int depth = 0;
        glDisable(GL_DEPTH_TEST);
        for (uint32_t first=0;first<n;) {
            int perspective = v[first*10+3] != 1.f;
            enum material material = material_at(v+first*10);
            uint32_t end=first+3;
            while (end<n && (v[end*10+3] != 1.f)==perspective &&
                   material_at(v+end*10)==material) end+=3;
            if (material == APPLICATION && !has_app) return 1;
            if (material == APPLICATION || material == TEXTURED) {
                for (uint32_t i=first;i<end;i++) if (material_at(v+i*10) != material) return 1;
            }
            if (perspective != depth) {
                depth = perspective;
                if (depth) { glEnable(GL_DEPTH_TEST); glClear(GL_DEPTH_BUFFER_BIT); }
                else glDisable(GL_DEPTH_TEST);
            }
            // The app quad covers the content and always emits opaque
            // pixels. Let SGX discard the background beneath it.
            if ((perspective && material == SOLID) || material == APPLICATION) glDisable(GL_BLEND);
            else glEnable(GL_BLEND);
            glUseProgram(programs[material]);
            glDrawArrays(GL_TRIANGLES,first,end-first);
            first=end;
        }
        if (!submit(frame)) return 1;
    }
    return 0;
}

int main(int argc, char **argv, char **envp) {
    (void)envp;
    if (argc != 2 || (strcmp(argv[1],"0") && strcmp(argv[1],"180"))) return 1;
    if (!framebuffer()) { fdprintf(2,"SGX unsupported framebuffer\n"); return 1; }
    if (!context()) { fdprintf(2,"SGX EGL initialization failed 0x%x\n",eglGetError()); return 1; }
    if (!setup(!strcmp(argv[1],"180"))) { fdprintf(2,"SGX setup failed\n"); return 1; }
    presentation_init();
    start_scanout();
    int status = frames();
    if (threaded) {
        if (!wait_scanout()) status = 1;
        close(display_fds[0]);
        if (pthread_join(display_thread,NULL)) return 1;
    }
    if (flipping && ioctl(fb,FBIOPAN_DISPLAY,&var)) {
        fdprintf(2,"SGX could not restore the dashboard page\n");
        return 1;
    }
    return status;
}
