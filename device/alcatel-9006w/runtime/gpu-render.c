/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
/* Native-resolution Adreno presentation. No CPU framebuffer readback; normal
 * presentation replaces the already running panel's framebuffer at vblank.
 * The Rust owner serializes every completed frame with the boot animator.
 */
#define _POSIX_C_SOURCE 200809L
#include <EGL/egl.h>
#include <EGL/eglext.h>
#include <GLES2/gl2.h>
#include <gbm.h>
#include <xf86drm.h>
#include <xf86drmMode.h>
#include <drm_fourcc.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <unistd.h>
#include <fcntl.h>
#include <poll.h>
#include <signal.h>
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>
#include <time.h>

enum { ATLAS_SIDE=1024, MAX_VERTICES=1000000, EXIT_RETAINED=3 };
static volatile sig_atomic_t stopping;
static void stop(int signo) { (void)signo; stopping=1; }
static int exact(int fd, void *buffer, size_t count, int writing) {
    unsigned char *at=buffer;
    while (count && !stopping) {
        ssize_t got=writing?write(fd,at,count):read(fd,at,count);
        if (got<0 && errno==EINTR) continue;
        if (got<=0) { if (!got) errno=EPIPE; return -1; }
        at+=got; count-=(size_t)got;
    }
    return count?-1:0;
}
static int reply(unsigned char value) { return exact(STDOUT_FILENO,&value,1,1); }
static double seconds(void) {
    struct timespec time; if (clock_gettime(CLOCK_MONOTONIC,&time)) return 0;
    return time.tv_sec+time.tv_nsec/1000000000.0;
}
static void report(const char *renderer, const char *role, int w, int h, int samples,
                   unsigned long frames, double started, const char *state) {
    char path[128], clean[160]; size_t n=0;
    for (;renderer && *renderer && n+1<sizeof(clean);renderer++)
        clean[n++]=(*renderer>=' ' && *renderer!='"' && *renderer!='\\')?*renderer:'_';
    clean[n]=0;
    snprintf(path,sizeof(path),"/run/diagnostics/renderer.%ld.tmp",(long)getpid());
    FILE *file=fopen(path,"w"); if (!file) return;
    double now=seconds(), elapsed=now-started;
    fprintf(file,"{\"backend\":\"freedreno-gbm-kms\",\"renderer\":\"%s\",\"role\":\"%s\","
                 "\"state\":\"%s\",\"width\":%d,\"height\":%d,\"samples\":%d,"
                 "\"completed_frames\":%lu,\"average_fps\":%.2f,\"monotonic_seconds\":%.3f,"
                 "\"cpu_readback\":false}\n",clean,role,state,w,h,samples,frames,
                 elapsed>0?frames/elapsed:0,now);
    if (fclose(file)==0) { if (rename(path,"/run/diagnostics/renderer.json")) unlink(path); }
    else unlink(path);
}
/* Windowed timings count completed presentations only; time waiting for the
 * producer is measured separately from GPU submission and KMS vblank. */
struct frame_metrics { double start, input, draw, swap, kms; unsigned long frames; };
static void timing_report(const char *role, const struct frame_metrics *m, double now) {
    if (!m->frames || now<=m->start) return;
    char path[128];snprintf(path,sizeof(path),"/run/diagnostics/gpu-timing.%ld.tmp",(long)getpid());
    FILE *f=fopen(path,"w");if(!f)return;
    double factor=1000.0/m->frames;
    fprintf(f,"{\"role\":\"%s\",\"frames\":%lu,\"window_fps\":%.2f,\"input_ms\":%.2f,\"draw_ms\":%.2f,\"swap_ms\":%.2f,\"kms_ms\":%.2f}\n",
        role,m->frames,m->frames/(now-m->start),m->input*factor,m->draw*factor,m->swap*factor,m->kms*factor);
    if(fclose(f)==0){if(rename(path,"/run/diagnostics/gpu-frame-timing.json"))unlink(path);}else unlink(path);
}
static GLenum last_gl_error=GL_NO_ERROR;
static int check_gl(const char *stage) {
    GLenum error=glGetError();
    if (error==GL_NO_ERROR) return 0;
    last_gl_error=error;
    fprintf(stderr,"Diamond Adreno GL error at %s: 0x%x\n",stage,(unsigned)error);
    errno=EIO;
    return -1;
}
static GLuint shader(GLenum type,const char *source) {
    GLuint id=glCreateShader(type); GLint good=0;
    if (!id) { check_gl("create-shader"); return 0; }
    glShaderSource(id,1,&source,NULL); glCompileShader(id); glGetShaderiv(id,GL_COMPILE_STATUS,&good);
    if (!good) {
        char log[512]={0}; glGetShaderInfoLog(id,sizeof(log),NULL,log);
        fprintf(stderr,"Diamond Adreno shader 0x%x: %s\n",(unsigned)type,log); check_gl("compile-shader"); glDeleteShader(id); return 0;
    }
    return id;
}
static int hardware_renderer(const char *name) {
    if (!name || strstr(name,"llvmpipe") || strstr(name,"softpipe") || strstr(name,"swrast") || strstr(name,"LLVM")) return 0;
    return strstr(name,"FD306") || strstr(name,"FD307") || strstr(name,"FD308") ||
           (strstr(name,"Adreno") && (strstr(name,"306") || strstr(name,"307") || strstr(name,"308")));
}
struct scanout { int fd; uint32_t id; };
static int close_framebuffer(int fd,uint32_t id) {
    int result;
    do { result=drmModeCloseFB(fd,id); } while (result && errno==EINTR);
    return result;
}
static int closefb_supported(int fd) {
    /* Zero is never a valid framebuffer; this cannot alter the fbdev frame. */
    errno=0;
    return close_framebuffer(fd,0)!=0 && errno==ENOENT;
}
/* CLOSEFB drops only this process's ownership. Unlike RMFB it never disables
 * an active plane. The kernel keeps a pending/current framebuffer and its GEM
 * storage alive until the plane is replaced, including after this fd closes.
 * This API is required before the first page flip on our Linux 6.12 target. */
static int close_scanout(struct gbm_bo *bo) {
    if (!bo) return 0;
    struct scanout *fb=gbm_bo_get_user_data(bo);
    if (!fb || !fb->id) return 0;
    if (close_framebuffer(fb->fd,fb->id) && errno!=ENOENT) return -1;
    fb->id=0;
    return 0;
}
static void destroy_scanout(struct gbm_bo *bo, void *data) {
    (void)bo;
    struct scanout *fb=data;
    if (fb) {
        if (fb->id && close_framebuffer(fb->fd,fb->id) && errno!=ENOENT)
            perror("Diamond Adreno CLOSEFB");
        free(fb);
    }
}
static uint32_t framebuffer_id(int fd,struct gbm_bo *bo) {
    struct scanout *fb=gbm_bo_get_user_data(bo); if (fb) return fb->id;
    fb=calloc(1,sizeof(*fb)); if (!fb) return 0;
    fb->fd=fd;
    uint32_t handles[4]={gbm_bo_get_handle(bo).u32,0,0,0};
    uint32_t strides[4]={gbm_bo_get_stride(bo),0,0,0}, offsets[4]={0};
    if (gbm_bo_get_modifier(bo)!=DRM_FORMAT_MOD_LINEAR && gbm_bo_get_modifier(bo)!=DRM_FORMAT_MOD_INVALID) { free(fb); return 0; }
    if (drmModeAddFB2(fd,gbm_bo_get_width(bo),gbm_bo_get_height(bo),DRM_FORMAT_XRGB8888,
                     handles,strides,offsets,&fb->id,0)) { free(fb); return 0; }
    gbm_bo_set_user_data(bo,fb,destroy_scanout); return fb->id;
}
static void flipped(int fd,unsigned int sequence,unsigned int sec,unsigned int usec,void *data) {
    (void)fd;(void)sequence;(void)sec;(void)usec; *(int *)data=1;
}
/* Event userdata must outlive a timeout and a later restoration attempt. */
static int flip_complete, flip_pending;
static int finish_flip_until(int fd,double deadline) {
    if (!flip_pending) return 0;
    drmEventContext events={0}; events.version=2; events.page_flip_handler=flipped;
    while (!flip_complete) {
        double remaining=deadline-seconds(); if (remaining<=0) { errno=ETIMEDOUT;return -1; }
        struct pollfd pollfd={.fd=fd,.events=POLLIN};
        int result=poll(&pollfd,1,(int)(remaining*1000)+1);
        if (result<0 && errno==EINTR) continue;
        if (!result) {errno=ETIMEDOUT;return -1;}
        if (result<0) return -1;
        if (pollfd.revents&(POLLERR|POLLHUP|POLLNVAL)) {errno=EIO;return -1;}
        if ((pollfd.revents&POLLIN) && drmHandleEvent(fd,&events)) return -1;
    }
    flip_pending=0;
    return 0;
}
static int page_flip_until(int fd,uint32_t crtc,uint32_t fb,double deadline) {
    if (finish_flip_until(fd,deadline)) return -1;
    if (seconds()>=deadline) {errno=ETIMEDOUT;return -1;}
    flip_complete=0;
    if (drmModePageFlip(fd,crtc,fb,DRM_MODE_PAGE_FLIP_EVENT,&flip_complete)) return -1;
    flip_pending=1;
    return finish_flip_until(fd,deadline);
}
static int page_flip(int fd,uint32_t crtc,uint32_t fb) {
    return page_flip_until(fd,crtc,fb,seconds()+1.5);
}
/* A single deadline covers both a previous pending flip and the restoration
 * flip. A failed renderer can still retire safely; only an unconfirmed restore
 * returns EXIT_RETAINED to prevent CPU-copy/rotation from claiming visibility. */
static int restore_framebuffer(int fd,uint32_t connector,drmModeCrtc *saved) {
    if (!page_flip_until(fd,saved->crtc_id,saved->buffer_id,seconds()+1.5)) return 0;
    fprintf(stderr,"Diamond Adreno: restore page flip failed: %s\n",strerror(errno));
    if (!drmModeSetCrtc(fd,saved->crtc_id,saved->buffer_id,saved->x,saved->y,
                       &connector,1,&saved->mode)) return 0;
    perror("Diamond Adreno emergency framebuffer restore");
    return -1;
}
/* Run while both the completed and the submitted BO are still locked. Closing
 * their FB registrations before any destruction is essential when even the
 * emergency restore fails: otherwise DRM file close can remove active usage. */
static int preserve_scanouts(struct gbm_bo *front,struct gbm_bo *pending) {
    int failed=close_scanout(front);
    if (pending!=front && close_scanout(pending)) failed=-1;
    return failed;
}
/* Require the already active panel/mode. A renderer cannot turn an unrelated
 * connector on, pick another mode or replace the OEM/kernel takeover policy. */
static int find_panel(int fd,int physical_w,int physical_h,uint32_t *connector,drmModeCrtc **saved) {
    drmModeRes *res=drmModeGetResources(fd); if (!res) return -1;
    int matches=0;
    for (int i=0;i<res->count_connectors;i++) {
        drmModeConnector *con=drmModeGetConnector(fd,res->connectors[i]);
        if (!con) continue;
        if (con->connection==DRM_MODE_CONNECTED && con->connector_type==DRM_MODE_CONNECTOR_DSI && con->encoder_id) {
            drmModeEncoder *enc=drmModeGetEncoder(fd,con->encoder_id);
            drmModeCrtc *crtc=enc&&enc->crtc_id?drmModeGetCrtc(fd,enc->crtc_id):NULL;
            if (crtc && crtc->mode_valid && crtc->buffer_id && !crtc->x && !crtc->y &&
                crtc->mode.hdisplay==physical_w && crtc->mode.vdisplay==physical_h) {
                if (++matches==1) { *connector=con->connector_id; *saved=crtc;crtc=NULL; }
            }
            if (crtc) drmModeFreeCrtc(crtc);
            if (enc) drmModeFreeEncoder(enc);
        }
        drmModeFreeConnector(con);
    }
    drmModeFreeResources(res); return matches==1?0:-1;
}
/* Publish before potentially blocking calls, so a terminated worker still
 * leaves a useful phase even if it cannot reach the cleanup handler. */
static void startup_phase(const char *role,const char *stage) {
    char path[128],temp[160];
    snprintf(path,sizeof(path),"/run/diagnostics/gpu-%s-phase",role);
    snprintf(temp,sizeof(temp),"%s.%ld.tmp",path,(long)getpid());
    FILE *f=fopen(temp,"w");
    if (!f) return;
    fprintf(f,"%s\n",stage);
    if (fclose(f)==0) {if (rename(temp,path)) unlink(temp);} else unlink(temp);
}
static void startup_report(const char *role,const char *stage,int result,unsigned long frames) {
    if (result) {
        int saved_errno=errno; EGLint egl_error=eglGetError();
        char path[128],temp[160];
        snprintf(path,sizeof(path),"/run/diagnostics/gpu-%s-startup.json",role);
        snprintf(temp,sizeof(temp),"%s.%ld.tmp",path,(long)getpid());
        FILE *f=fopen(temp,"w");
        if (f) {
            fprintf(f,"{\"stage\":\"%s\",\"errno\":%d,\"egl_error\":%d,\"gl_error\":%u,\"completed_frames\":%lu}\n",stage,saved_errno,(int)egl_error,(unsigned)last_gl_error,frames);
            if (fclose(f)==0) {if (rename(temp,path)) unlink(temp);} else unlink(temp);
        }
        fprintf(stderr,"Diamond Adreno: %s failed at %s (errno=%d, EGL=0x%x, GL=0x%x)\n",role,stage,saved_errno,egl_error,(unsigned)last_gl_error);
    } else if (frames) {
        char path[128];snprintf(path,sizeof(path),"/run/diagnostics/gpu-%s-startup.json",role);unlink(path);
    }
}
int main(int argc,char **argv) {
    if (argc!=5) return 2;
    char *end; long width=strtol(argv[1],&end,10); if (*end || width<320 || width>2048) return 2;
    long height=strtol(argv[2],&end,10); if (*end || height<320 || height>2048 || width<height) return 2;
    long rotation=strtol(argv[3],&end,10); if (*end || (rotation!=90 && rotation!=270)) return 2;
    const char *role=argv[4]; if (strcmp(role,"spinner") && strcmp(role,"dashboard")) return 2;
    struct sigaction action={0};action.sa_handler=stop;sigemptyset(&action.sa_mask);
    sigaction(SIGTERM,&action,NULL);sigaction(SIGINT,&action,NULL);signal(SIGPIPE,SIG_IGN);
    int result=1,fd=-1,owner=-1,shown=0,samples=0,preservation_failed=0;
    uint32_t connector=0; drmModeCrtc *saved=NULL;
    struct gbm_device *gbm=NULL; struct gbm_surface *surface=NULL; struct gbm_bo *front=NULL,*pending_bo=NULL;
    EGLDisplay display=EGL_NO_DISPLAY; EGLSurface window=EGL_NO_SURFACE; EGLContext context=EGL_NO_CONTEXT;
    unsigned char *atlas=NULL,*app_pixels=NULL; float *vertices=NULL; size_t capacity=0,app_capacity=0;
    const char *renderer=NULL,*stage="ownership"; double started=seconds(),last_report=started; unsigned long frames=0;
    startup_phase(role,stage);
    owner=open("/run/mixos-gpu-owner.lock",O_RDWR|O_CREAT|O_CLOEXEC,0600);
    if (owner<0 || flock(owner,LOCK_EX|LOCK_NB)) { fprintf(stderr,"Diamond Adreno: previous presenter still owns scanout\n");goto out; }
    stage="find-native-panel"; startup_phase(role,stage);
    for (int i=0;i<16;i++) {
        char path[64];snprintf(path,sizeof(path),"/dev/dri/card%d",i);
        int candidate=open(path,O_RDWR|O_CLOEXEC);if (candidate<0) continue;
        drmVersion *version=drmGetVersion(candidate);
        int msm=version && version->name_len==3 && !memcmp(version->name,"msm",3);
        if (version) drmFreeVersion(version);
        if (msm && !find_panel(candidate,(int)height,(int)width,&connector,&saved)) {fd=candidate;break;}
        if (saved) {drmModeFreeCrtc(saved);saved=NULL;}
        close(candidate);
    }
    if (fd<0) {fprintf(stderr,"Diamond Adreno: active native DSI scanout unavailable\n");goto out;}
    stage="drm-master"; startup_phase(role,stage);
    if (!drmIsMaster(fd) && drmSetMaster(fd)) {perror("Diamond Adreno DRM master");goto out;}
    /* Object zero is never a valid framebuffer. ENOENT proves the non-removing
     * CLOSEFB ioctl exists without altering a framebuffer owned by fbdev. */
    stage="closefb"; startup_phase(role,stage);
    if (!closefb_supported(fd)) {
        fprintf(stderr,"Diamond Adreno: non-disruptive CLOSEFB support unavailable\n");goto out;
    }
    stage="gbm-device"; startup_phase(role,stage);
    gbm=gbm_create_device(fd);if (!gbm) goto out;
    stage="gbm-surface"; startup_phase(role,stage);
    surface=gbm_surface_create(gbm,(uint32_t)height,(uint32_t)width,GBM_FORMAT_XRGB8888,
                              GBM_BO_USE_SCANOUT|GBM_BO_USE_RENDERING|GBM_BO_USE_LINEAR);
    if (!surface) goto out;
    PFNEGLGETPLATFORMDISPLAYEXTPROC platform=(PFNEGLGETPLATFORMDISPLAYEXTPROC)eglGetProcAddress("eglGetPlatformDisplayEXT");
    display=platform?platform(EGL_PLATFORM_GBM_KHR,gbm,NULL):eglGetDisplay((EGLNativeDisplayType)gbm);
    stage="egl-initialize"; startup_phase(role,stage);
    if (!eglInitialize(display,NULL,NULL) || !eglBindAPI(EGL_OPENGL_ES_API)) goto out;
    stage="egl-config"; startup_phase(role,stage);
    EGLConfig config=NULL;
    for (int requested=4;requested>=0;requested-=2) {
        EGLint attributes[]={EGL_SURFACE_TYPE,EGL_WINDOW_BIT,EGL_RENDERABLE_TYPE,EGL_OPENGL_ES2_BIT,
            EGL_RED_SIZE,8,EGL_GREEN_SIZE,8,EGL_BLUE_SIZE,8,EGL_ALPHA_SIZE,0,EGL_DEPTH_SIZE,16,
            EGL_SAMPLE_BUFFERS,requested?1:0,EGL_SAMPLES,requested,EGL_NONE};
        EGLConfig candidates[64];EGLint count=0;
        if (!eglChooseConfig(display,attributes,candidates,64,&count)) continue;
        for (int i=0;i<count;i++) {
            EGLint visual=0;eglGetConfigAttrib(display,candidates[i],EGL_NATIVE_VISUAL_ID,&visual);
            if ((uint32_t)visual==GBM_FORMAT_XRGB8888) {config=candidates[i];break;}
        }
        if (config) break;
    }
    if (!config) goto out;
    stage="egl-context"; startup_phase(role,stage);
    EGLint context_attributes[]={EGL_CONTEXT_CLIENT_VERSION,2,EGL_NONE};
    context=eglCreateContext(display,config,EGL_NO_CONTEXT,context_attributes);
    window=eglCreateWindowSurface(display,config,(EGLNativeWindowType)surface,NULL);
    if (context==EGL_NO_CONTEXT || window==EGL_NO_SURFACE || !eglMakeCurrent(display,window,window,context)) goto out;
    stage="native-dimensions"; startup_phase(role,stage);
    EGLint surface_width=0,surface_height=0,minimum_swap=0;
    if (!eglQuerySurface(display,window,EGL_WIDTH,&surface_width) ||
        !eglQuerySurface(display,window,EGL_HEIGHT,&surface_height) ||
        surface_width!=height || surface_height!=width) {
        fprintf(stderr,"Diamond Adreno: native surface dimensions do not match the full scanout\n");goto out;
    }
    /* The DRM page flip below owns vblank pacing. Do not add EGL's default
     * swap interval on top; report implementations that clamp it to >0. */
    eglGetConfigAttrib(display,config,EGL_MIN_SWAP_INTERVAL,&minimum_swap);
    stage="swap-interval"; startup_phase(role,stage);
    if (!eglSwapInterval(display,0)) goto out;
    if (minimum_swap>0) fprintf(stderr,"Diamond Adreno: EGL minimum swap interval=%d; KMS remains authoritative\n",minimum_swap);
    stage="hardware-renderer-identity"; startup_phase(role,stage);
    renderer=(const char *)glGetString(GL_RENDERER);
    if (!hardware_renderer(renderer)) {fprintf(stderr,"Diamond Adreno: rejected renderer %s\n",renderer?renderer:"none");goto out;}
    EGLint actual_samples=0;eglGetConfigAttrib(display,config,EGL_SAMPLES,&actual_samples);samples=actual_samples;
    fprintf(stderr,"Diamond renderer: %s; native %ldx%ld; %d samples; GBM/KMS vblank page flips; no readback\n",renderer,height,width,samples);
    /* EGL success does not imply successful GLES setup. Clear stale GL state
     * before reporting individual failures. */
    (void)glGetError(); errno=0;
    stage="vertex-shader-compile"; startup_phase(role,stage);
    GLuint vs=shader(GL_VERTEX_SHADER,"attribute vec4 pos;attribute vec3 color;attribute vec2 uv;attribute float opacity;uniform int turn;varying vec3 rgb;varying vec2 tex;varying float alpha;void main(){gl_Position=turn==1?vec4(pos.y,-pos.x,pos.z,pos.w):vec4(-pos.y,pos.x,pos.z,pos.w);rgb=color;tex=uv;alpha=opacity;}");
    if (!vs || check_gl(stage)) goto out;
    stage="fragment-shader-compile"; startup_phase(role,stage);
    GLuint fs=shader(GL_FRAGMENT_SHADER,"precision mediump float;uniform sampler2D glyphs;uniform sampler2D artwork;uniform sampler2D app_surface;varying vec3 rgb;varying vec2 tex;varying float alpha;void main(){if(tex.x>=4.0){vec3 pixel=texture2D(app_surface,vec2(tex.x-4.0,tex.y)).bgr;gl_FragColor=vec4(pixel,1.0);}else if(tex.x>=2.0){vec4 image=texture2D(artwork,vec2(tex.x-2.0,tex.y));gl_FragColor=vec4(rgb*image.rgb,alpha*image.a);}else{float coverage=tex.x<0.0?1.0:texture2D(glyphs,tex).a;gl_FragColor=vec4(rgb,alpha*coverage);}}");
    if (!fs || check_gl(stage)) goto out;
    stage="shader-program-link"; startup_phase(role,stage);
    GLuint program=glCreateProgram();if (!program) {check_gl(stage);goto out;}
    glAttachShader(program,vs);glAttachShader(program,fs);
    glBindAttribLocation(program,0,"pos");glBindAttribLocation(program,1,"color");
    glBindAttribLocation(program,2,"uv");glBindAttribLocation(program,3,"opacity");glLinkProgram(program);
    GLint linked=0;glGetProgramiv(program,GL_LINK_STATUS,&linked);
    if (!linked) {
        char log[1024]={0};glGetProgramInfoLog(program,sizeof(log),NULL,log);
        fprintf(stderr,"Diamond Adreno link: %s\n",log);check_gl(stage);goto out;
    }
    glDeleteShader(vs);glDeleteShader(fs);
    stage="shader-uniforms"; startup_phase(role,stage);
    glUseProgram(program);glUniform1i(glGetUniformLocation(program,"turn"),rotation==90?1:3);
    glUniform1i(glGetUniformLocation(program,"glyphs"),0);
    glUniform1i(glGetUniformLocation(program,"artwork"),1);
    if (check_gl(stage)) goto out;
    stage="font-atlas-transfer"; startup_phase(role,stage);
    atlas=malloc(ATLAS_SIDE*ATLAS_SIDE);if (!atlas || exact(STDIN_FILENO,atlas,ATLAS_SIDE*ATLAS_SIDE,0)) goto out;
    stage="font-atlas-upload"; startup_phase(role,stage);
    GLuint texture,vbo;glGenTextures(1,&texture);glActiveTexture(GL_TEXTURE0);glBindTexture(GL_TEXTURE_2D,texture);
    glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_MIN_FILTER,GL_LINEAR);glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_MAG_FILTER,GL_LINEAR);
    glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_WRAP_S,GL_CLAMP_TO_EDGE);glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_WRAP_T,GL_CLAMP_TO_EDGE);
    glPixelStorei(GL_UNPACK_ALIGNMENT,1);
    if (check_gl(stage)) goto out;
    glTexImage2D(GL_TEXTURE_2D,0,GL_ALPHA,ATLAS_SIDE,ATLAS_SIDE,0,GL_ALPHA,GL_UNSIGNED_BYTE,atlas);
    if (check_gl(stage)) {
        // Some legacy driver paths reject the single-channel upload. Keep
        // precisely the same glyph coverage using a conventional RGBA atlas.
        stage="font-atlas-rgba-retry"; startup_phase(role,stage);
        unsigned char *rgba=malloc((size_t)ATLAS_SIDE*ATLAS_SIDE*4);
        if (!rgba) goto out;
        for (size_t i=0;i<(size_t)ATLAS_SIDE*ATLAS_SIDE;i++) {
            rgba[i*4]=rgba[i*4+1]=rgba[i*4+2]=255;rgba[i*4+3]=atlas[i];
        }
        glTexImage2D(GL_TEXTURE_2D,0,GL_RGBA,ATLAS_SIDE,ATLAS_SIDE,0,GL_RGBA,GL_UNSIGNED_BYTE,rgba);
        free(rgba);if (check_gl(stage)) goto out;
        last_gl_error=GL_NO_ERROR;errno=0;
        fprintf(stderr,"Diamond Adreno: RGBA glyph atlas fallback accepted\n");
    }
    free(atlas);atlas=NULL;
    stage="vertex-buffer-and-state"; startup_phase(role,stage);
    glEnable(GL_BLEND);glBlendFunc(GL_SRC_ALPHA,GL_ONE_MINUS_SRC_ALPHA);
    glDepthFunc(GL_LEQUAL);glViewport(0,0,(GLsizei)height,(GLsizei)width);
    glGenBuffers(1,&vbo);glBindBuffer(GL_ARRAY_BUFFER,vbo);
    for (int i=0;i<4;i++) glEnableVertexAttribArray((GLuint)i);
    glVertexAttribPointer(0,4,GL_FLOAT,GL_FALSE,40,0);glVertexAttribPointer(1,3,GL_FLOAT,GL_FALSE,40,(void *)16);
    glVertexAttribPointer(2,2,GL_FLOAT,GL_FALSE,40,(void *)28);glVertexAttribPointer(3,1,GL_FLOAT,GL_FALSE,40,(void *)36);
    if (check_gl(stage)) goto out;
    stage="protocol-version-reply"; startup_phase(role,stage);
    if (reply(7)) goto out;
    /* Protocol 7 adds an optional tightly packed XRGB app texture following
     * the vertex batch. Normal dashboard frames send no surface bytes. */
    enum { ARTWORK_SIDE=128, ARTWORK_BYTES=ARTWORK_SIDE*ARTWORK_SIDE*4 };
    stage="artwork-transfer"; startup_phase(role,stage);
    atlas=malloc(ARTWORK_BYTES);
    if (!atlas || exact(STDIN_FILENO,atlas,ARTWORK_BYTES,0)) goto out;
    stage="artwork-upload"; startup_phase(role,stage);
    GLuint artwork_texture;
    glGenTextures(1,&artwork_texture);glActiveTexture(GL_TEXTURE1);glBindTexture(GL_TEXTURE_2D,artwork_texture);
    glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_MIN_FILTER,GL_LINEAR);glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_MAG_FILTER,GL_LINEAR);
    glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_WRAP_S,GL_CLAMP_TO_EDGE);glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_WRAP_T,GL_CLAMP_TO_EDGE);
    glTexImage2D(GL_TEXTURE_2D,0,GL_RGBA,ARTWORK_SIDE,ARTWORK_SIDE,0,GL_RGBA,GL_UNSIGNED_BYTE,atlas);
    free(atlas);atlas=NULL;glUniform1i(glGetUniformLocation(program,"artwork"),1);
    glActiveTexture(GL_TEXTURE0);glBindTexture(GL_TEXTURE_2D,texture);
    if (check_gl(stage)) goto out;
    GLuint app_texture;
    glGenTextures(1,&app_texture);glActiveTexture(GL_TEXTURE2);glBindTexture(GL_TEXTURE_2D,app_texture);
    glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_MIN_FILTER,GL_NEAREST);glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_MAG_FILTER,GL_NEAREST);
    glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_WRAP_S,GL_CLAMP_TO_EDGE);glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_WRAP_T,GL_CLAMP_TO_EDGE);
    glUniform1i(glGetUniformLocation(program,"app_surface"),2);
    /* A complete placeholder also permits ordinary UI draws before any app. */
    const unsigned char black[4]={0,0,0,255};
    glTexImage2D(GL_TEXTURE_2D,0,GL_RGBA,1,1,0,GL_RGBA,GL_UNSIGNED_BYTE,black);
    glActiveTexture(GL_TEXTURE0);
    if (check_gl("app-texture-setup")) goto out;
    uint32_t app_width=1,app_height=1;
    stage="startup-ready-reply"; startup_phase(role,stage);
    if (reply(1)) goto out;
    report(renderer,role,(int)width,(int)height,samples,0,started,"ready-before-first-frame");
    startup_phase(role,"awaiting-first-frame");
    stage="frame-present";
    struct frame_metrics metrics={.start=seconds()};
    while (!stopping) {
        double began=seconds();
        uint32_t n=0;if (exact(STDIN_FILENO,&n,sizeof(n),0)) {result=0;break;}
        if (!n) {result=0;break;}
        int has_app=(n&UINT32_C(0x80000000))!=0;
        n&=UINT32_C(0x7fffffff);
        if (!n || n>MAX_VERTICES || n%3) goto out;
        size_t bytes=(size_t)n*40;
        if (bytes>capacity) {float *next=realloc(vertices,bytes);if (!next) goto out;vertices=next;capacity=bytes;}
        if (exact(STDIN_FILENO,vertices,bytes,0)) goto out;
        for (size_t i=0;i<(size_t)n*10;i++) if (!isfinite(vertices[i])) goto out;
        uint32_t dimensions[2]={0,0};
        if (has_app) {
            stage="app-texture-transfer";
            if (exact(STDIN_FILENO,dimensions,sizeof(dimensions),0) || !dimensions[0] || !dimensions[1]
                || dimensions[0]>(uint32_t)width || dimensions[1]>(uint32_t)height) goto out;
            size_t surface_bytes=(size_t)dimensions[0]*dimensions[1]*4;
            if (surface_bytes>app_capacity) {
                unsigned char *next=realloc(app_pixels,surface_bytes);if (!next) goto out;
                app_pixels=next;app_capacity=surface_bytes;
            }
            if (exact(STDIN_FILENO,app_pixels,surface_bytes,0)) goto out;
        }
        /* Reject a surface draw without a surface in THIS packet. */
        for (uint32_t i=0;i<n;i++) if (vertices[(size_t)i*10+7]>=4.0f && !has_app) goto out;
        double received=seconds();
        if (has_app) {
            stage="app-texture-upload";
            glActiveTexture(GL_TEXTURE2);
            if (dimensions[0]!=app_width || dimensions[1]!=app_height) {
                glTexImage2D(GL_TEXTURE_2D,0,GL_RGBA,dimensions[0],dimensions[1],0,GL_RGBA,GL_UNSIGNED_BYTE,app_pixels);
                app_width=dimensions[0];app_height=dimensions[1];
            }else glTexSubImage2D(GL_TEXTURE_2D,0,0,0,app_width,app_height,GL_RGBA,GL_UNSIGNED_BYTE,app_pixels);
            glActiveTexture(GL_TEXTURE0);
            if (check_gl(stage)) goto out;
        }
        glBufferData(GL_ARRAY_BUFFER,(GLsizeiptr)bytes,vertices,GL_STREAM_DRAW);
        glClearColor(0,0,0,1);glClear(GL_COLOR_BUFFER_BIT);
        for (uint32_t first=0;first<n;) {
            int depth=vertices[(size_t)first*10+3]!=1.0f;uint32_t end=first+3;
            while (end<n && (vertices[(size_t)end*10+3]!=1.0f)==depth) end+=3;
            if (depth) {glEnable(GL_DEPTH_TEST);glClear(GL_DEPTH_BUFFER_BIT);}else glDisable(GL_DEPTH_TEST);
            glDrawArrays(GL_TRIANGLES,(GLint)first,(GLsizei)(end-first));first=end;
        }
        stage="frame-draw"; if (!frames) startup_phase(role,stage);
        if (check_gl(stage)) goto out;
        stage="egl-swap-buffers"; if (!frames) startup_phase(role,stage);
        double drawn=seconds();
        if (!eglSwapBuffers(display,window)) goto out;
        double swapped=seconds();
        stage="gbm-lock-front-buffer"; if (!frames) startup_phase(role,stage);
        struct gbm_bo *next=gbm_surface_lock_front_buffer(surface);if (!next) goto out;
        stage="kms-register-framebuffer"; if (!frames) startup_phase(role,stage);
        uint32_t fb=framebuffer_id(fd,next);
        if (!fb) {gbm_surface_release_buffer(surface,next);goto out;}
        pending_bo=next;
        stage="kms-page-flip"; if (!frames) startup_phase(role,stage);
        int present_result=page_flip(fd,saved->crtc_id,fb);
        if (!present_result || flip_pending) shown=1;
        if (present_result) goto out;
        pending_bo=NULL;
        shown=1;if (front) gbm_surface_release_buffer(surface,front);front=next;
        double completed=seconds();
        metrics.frames++;metrics.input+=received-began;metrics.draw+=drawn-received;
        metrics.swap+=swapped-drawn;metrics.kms+=completed-swapped;
        if(completed-metrics.start>=1.0){timing_report(role,&metrics,completed);metrics=(struct frame_metrics){.start=completed};}
        frames++;if (frames==1) startup_phase(role,"first-page-flip-completed");
        if (frames==1 || seconds()-last_report>=1) {
            report(renderer,role,(int)width,(int)height,samples,frames,started,"presenting");last_report=seconds();
        }
        stage="frame-acknowledgment"; if (!frames) startup_phase(role,stage);
        if (reply(1)) goto out;
        stage="frame-present";
    }
out:
    startup_report(role,stage,result,frames);
    if (shown && saved) {
        /* The parent prepares fb0 before handing ownership back. A page flip
         * restores that complete frame, without reinitializing the panel. */
        if (restore_framebuffer(fd,connector,saved)) {
            result=EXIT_RETAINED;
            if (preserve_scanouts(front,pending_bo)) {
                preservation_failed=1;
                perror("Diamond Adreno: could not preserve unconfirmed scanout");
            }
        }
    }
    if (renderer && hardware_renderer(renderer)) report(renderer,role,(int)width,(int)height,samples,frames,started,
        preservation_failed?"preservation-failed":result==EXIT_RETAINED?"retained-unconfirmed":result?"failed-restored":frames?"released":"released-before-first-frame");
    if (result) fprintf(stderr,"Diamond Adreno unavailable/failed: errno=%d EGL=0x%x\n",errno,eglGetError());
    if (front && surface) gbm_surface_release_buffer(surface,front);
    if (pending_bo && surface) gbm_surface_release_buffer(surface,pending_bo);
    if (display!=EGL_NO_DISPLAY) {
        eglMakeCurrent(display,EGL_NO_SURFACE,EGL_NO_SURFACE,EGL_NO_CONTEXT);
        if (window!=EGL_NO_SURFACE) eglDestroySurface(display,window);
        if (context!=EGL_NO_CONTEXT) eglDestroyContext(display,context);
        eglTerminate(display);
    }
    if (surface) gbm_surface_destroy(surface);
    if (gbm) gbm_device_destroy(gbm);
    if (saved) drmModeFreeCrtc(saved);
    if (fd>=0) close(fd);
    if (owner>=0) close(owner);
    free(vertices);free(atlas);free(app_pixels);return result;
}
