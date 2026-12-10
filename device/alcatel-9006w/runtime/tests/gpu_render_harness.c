/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
/* The production helper bodies, cleanup block and GLSL body are included by
 * test_gpu_render.py. This fixture mocks only their external API boundaries. */
#include <assert.h>
#include <errno.h>
#include <math.h>
#include <poll.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

struct gbm_bo { void *data; };
struct gbm_surface { int unused; };
struct gbm_device { int unused; };
typedef struct { int hdisplay, vdisplay; } drmModeModeInfo;
typedef struct { uint32_t crtc_id, buffer_id, x, y; drmModeModeInfo mode; } drmModeCrtc;
typedef struct {
    int version;
    void (*page_flip_handler)(int,unsigned int,unsigned int,unsigned int,void *);
} drmEventContext;
enum { DRM_MODE_PAGE_FLIP_EVENT=1, EGL_NO_DISPLAY=0, EGL_NO_SURFACE=0, EGL_NO_CONTEXT=0 };

static double now;
static char operations[256], reported[80];
static size_t operation_count;
static int flip_calls, mode_calls, closefb_calls, releases, drm_closed, owner_closed;
static int reject_flip, reject_mode, reject_close_id, close_interruptions, support_error;
static int first_release_close_count, callback_errors;
static uint32_t submitted[32], closed_ids[32];
static void *event_data;
static struct gbm_bo *cleanup_front, *cleanup_pending;
struct step { int events, error, handler_error; double elapsed; };
static struct step steps[16], current;
static size_t step_count, step_index;

static double seconds(void) { return now; }
static void operation(char value) {
    assert(operation_count+1<sizeof(operations));
    operations[operation_count++]=value;
    operations[operation_count]=0;
}
static void event(double elapsed) {
    assert(step_count<sizeof(steps)/sizeof(*steps));
    steps[step_count++]=(struct step){.events=POLLIN,.elapsed=elapsed};
}
static int mock_poll(struct pollfd *fds,unsigned long count,int milliseconds);
static int drmHandleEvent(int fd,drmEventContext *events);
static int drmModePageFlip(int fd,uint32_t crtc,uint32_t fb,uint32_t flags,void *data);
static int drmModeSetCrtc(int fd,uint32_t crtc,uint32_t fb,uint32_t x,uint32_t y,
                          uint32_t *connector,int count,drmModeModeInfo *mode);
static int drmModeCloseFB(int fd,uint32_t fb);
static void *gbm_bo_get_user_data(struct gbm_bo *bo) { return bo->data; }
#define poll mock_poll
#include "gpu-production.h"

static int mock_poll(struct pollfd *fds,unsigned long count,int milliseconds) {
    assert(count==1 && fds[0].fd==7 && fds[0].events==POLLIN);
    assert(milliseconds>0 && milliseconds<=1501);
    if (step_index==step_count) {
        now+=milliseconds/1000.0;
        fds[0].revents=0;
        return 0;
    }
    current=steps[step_index++];
    assert(current.elapsed<=milliseconds/1000.0+0.000001);
    now+=current.elapsed;
    fds[0].revents=(short)current.events;
    if (current.error) { errno=current.error; return -1; }
    return current.events?1:0;
}
static int drmHandleEvent(int fd,drmEventContext *events) {
    assert(fd==7 && events->version==2);
    if (current.handler_error) { errno=EIO; return -1; }
    assert(event_data==&flip_complete);
    if (event_data!=&flip_complete) callback_errors++;
    events->page_flip_handler(fd,1,0,0,event_data);
    operation('E');
    return 0;
}
static int drmModePageFlip(int fd,uint32_t crtc,uint32_t fb,uint32_t flags,void *data) {
    assert(fd==7 && crtc==42 && flags==DRM_MODE_PAGE_FLIP_EVENT);
    assert(!flip_pending); /* No second submission while an earlier one owns scanout. */
    assert(flip_calls<(int)(sizeof(submitted)/sizeof(*submitted)));
    submitted[flip_calls++]=fb;
    operation('F');
    if (reject_flip) { reject_flip--; errno=EBUSY; return -1; }
    event_data=data;
    return 0;
}
static int drmModeSetCrtc(int fd,uint32_t crtc,uint32_t fb,uint32_t x,uint32_t y,
                         uint32_t *connector,int count,drmModeModeInfo *mode) {
    assert(fd==7 && crtc==42 && fb==900 && x==0 && y==0);
    assert(count==1 && *connector==80 && mode->hdisplay==600 && mode->vdisplay==1024);
    mode_calls++;
    operation('M');
    if (reject_mode) { errno=EIO; return -1; }
    return 0;
}
static int drmModeCloseFB(int fd,uint32_t fb) {
    assert(fd==7);
    assert(closefb_calls<(int)(sizeof(closed_ids)/sizeof(*closed_ids)));
    closed_ids[closefb_calls++]=fb;
    operation('C');
    if (close_interruptions) { close_interruptions--; errno=EINTR; return -1; }
    if (!fb) { errno=support_error?support_error:ENOENT; return -1; }
    if ((int)fb==reject_close_id) { errno=EIO; return -1; }
    if (reject_close_id==-1) { errno=ENOENT; return -1; }
    return 0;
}
static void report(const char *renderer,const char *role,int w,int h,int samples,
                   unsigned long frames,double started,const char *state) {
    assert(!strcmp(renderer,"FD307"));
    snprintf(reported,sizeof(reported),"%s",state);
    operation('S');
}
static void gbm_surface_release_buffer(struct gbm_surface *surface,struct gbm_bo *bo) {
    assert(surface && bo);
    if (!releases) first_release_close_count=closefb_calls;
    releases++;
    operation('R');
}
static void gbm_surface_destroy(struct gbm_surface *surface) {
    assert(surface);
    operation('D');
    if (cleanup_front && cleanup_front->data) {
        destroy_scanout(cleanup_front,cleanup_front->data);
        cleanup_front->data=NULL;
    }
    if (cleanup_pending!=cleanup_front && cleanup_pending && cleanup_pending->data) {
        destroy_scanout(cleanup_pending,cleanup_pending->data);
        cleanup_pending->data=NULL;
    }
}
static void gbm_device_destroy(struct gbm_device *gbm) { assert(gbm);operation('G'); }
static void drmModeFreeCrtc(drmModeCrtc *saved) { assert(saved);operation('V'); }
static int mock_close(int fd) {
    if (fd==7) {drm_closed++;operation('K');}
    else if (fd==8) {owner_closed++;operation('O');}
    else abort();
    return 0;
}
static int eglGetError(void) { return 0; }
static int eglMakeCurrent(int d,int a,int b,int c) { assert(d==1);operation('U');return 1; }
static int eglDestroySurface(int d,int s) { assert(d==1 && s==1);operation('W');return 1; }
static int eglDestroyContext(int d,int c) { assert(d==1 && c==1);operation('X');return 1; }
static int eglTerminate(int d) { assert(d==1);operation('T');return 1; }
#define close mock_close

static void startup_report(const char *role,const char *stage,int result,unsigned long frames) { (void)role;(void)stage;(void)result;(void)frames; }

static int cleanup(int shown,int result,struct gbm_bo *front,struct gbm_bo *pending_bo) {
    int fd=7,owner=8,samples=4,preservation_failed=0;
    uint32_t connector=80;
    drmModeCrtc original={.crtc_id=42,.buffer_id=900,.mode={600,1024}};
    drmModeCrtc *saved=&original;
    struct gbm_surface surface_value={0};struct gbm_surface *surface=&surface_value;
    struct gbm_device device_value={0};struct gbm_device *gbm=&device_value;
    int display=1,window=1,context=1;
    const char *renderer="FD307",*role="dashboard",*stage="frame-present";
    long width=1024,height=600;unsigned long frames=1;double started=0;
    void *vertices=NULL,*atlas=NULL,*app_pixels=NULL;
    cleanup_front=front;cleanup_pending=pending_bo;
    goto out;
#include "gpu-cleanup.h"

struct v4 { float x,y,z,w; };
struct v3 { float x,y,z; };
struct v2 { float x,y; };
static struct v4 pos,gl_Position;
static struct v3 color,rgb;
static struct v2 uv,tex;
static float opacity,alpha;
static int turn;
#define vec4(...) ((struct v4){__VA_ARGS__})
#include "gpu-vertex.h"

static struct gbm_bo bo(uint32_t id) {
    struct scanout *fb=calloc(1,sizeof(*fb));assert(fb);
    fb->fd=7;fb->id=id;
    return (struct gbm_bo){.data=fb};
}
static void reset(void) {
    now=0;operation_count=0;operations[0]=0;reported[0]=0;
    flip_calls=mode_calls=closefb_calls=releases=drm_closed=owner_closed=0;
    reject_flip=reject_mode=reject_close_id=close_interruptions=support_error=0;
    first_release_close_count=callback_errors=0;
    event_data=NULL;cleanup_front=cleanup_pending=NULL;
    memset(steps,0,sizeof(steps));step_count=step_index=0;
    flip_complete=flip_pending=0;
}
static void submitted_timeout(void) {
    assert(page_flip(7,42,101)==-1);
    assert(errno==ETIMEDOUT && flip_pending && !flip_complete);
    assert(flip_calls==1 && event_data==&flip_complete);
}

int main(int argc,char **argv) {
    assert(argc==2);reset();
    const char *name=argv[1];
    if (!strcmp(name,"renderers")) {
        const char *good[]={"FD306","FD307","FD308","Adreno (TM) 306","Adreno 307","Adreno 308"};
        const char *bad[]={NULL,"llvmpipe (LLVM 19.1, 128 bits)","softpipe","swrast",
                           "FD307 LLVM","Adreno 306 softpipe","Mali-450","Apple M2",""};
        for (size_t i=0;i<sizeof(good)/sizeof(*good);i++) assert(hardware_renderer(good[i]));
        for (size_t i=0;i<sizeof(bad)/sizeof(*bad);i++) assert(!hardware_renderer(bad[i]));
    } else if (!strcmp(name,"closefb-support")) {
        assert(closefb_supported(7));assert(closefb_calls==1 && closed_ids[0]==0);
        support_error=ENOTTY;assert(!closefb_supported(7));
        support_error=EOPNOTSUPP;assert(!closefb_supported(7));
        assert(!flip_calls && !mode_calls);
    } else if (!strcmp(name,"flip-complete")) {
        event(0.016);assert(!page_flip(7,42,101));
        assert(flip_calls==1 && !flip_pending && flip_complete);
        assert(!strcmp(operations,"FE"));assert(now==0.016);
    } else if (!strcmp(name,"flip-rejected")) {
        reject_flip=1;assert(page_flip(7,42,101)==-1);
        assert(!flip_pending);struct gbm_bo pending=bo(101);
        assert(cleanup(0,1,NULL,&pending)==1);
        assert(flip_calls==1 && !mode_calls && !strcmp(reported,"failed-restored"));
    } else if (!strcmp(name,"late-completion")) {
        submitted_timeout();event(0.016);event(0.016);
        assert(!page_flip(7,42,900));
        assert(flip_calls==2 && submitted[1]==900 && !flip_pending && !callback_errors);
        assert(!strcmp(operations,"FEFE"));
    } else if (!strcmp(name,"poll-interrupted")) {
        steps[step_count++]=(struct step){.error=EINTR,.elapsed=0.1};event(0.016);
        assert(!page_flip(7,42,101));assert(flip_calls==1 && !flip_pending);
    } else if (!strcmp(name,"poll-hangup") || !strcmp(name,"event-error")) {
        steps[step_count++]=(struct step){.events=!strcmp(name,"poll-hangup")?POLLHUP:POLLIN,
                                         .handler_error=1,.elapsed=0.01};
        assert(page_flip(7,42,101)==-1);assert(flip_calls==1 && flip_pending);
    } else if (!strcmp(name,"restore-deadline")) {
        flip_pending=1;event_data=&flip_complete;event(0.75);reject_mode=1;
        struct gbm_bo front=bo(100),pending=bo(101);
        assert(cleanup(1,1,&front,&pending)==EXIT_RETAINED);
        assert(now>=1.5 && now<=1.502 && mode_calls==1 && flip_calls==1);
    } else if (!strcmp(name,"restore-normal") || !strcmp(name,"restore-after-error")) {
        event(0.016);struct gbm_bo front=bo(100);
        int initial=!strcmp(name,"restore-after-error");
        assert(cleanup(1,initial,&front,NULL)==initial);
        assert(flip_calls==1 && submitted[0]==900 && !mode_calls);
        assert(!strcmp(reported,initial?"failed-restored":"released"));
        assert(strchr(operations,'E')<strchr(operations,'R'));
        assert(strchr(operations,'C')<strchr(operations,'K'));
        assert(strchr(operations,'K')<strchr(operations,'O'));
        assert(drm_closed==1 && owner_closed==1);
    } else if (!strcmp(name,"restore-emergency")) {
        submitted_timeout();struct gbm_bo front=bo(100),pending=bo(101);
        assert(cleanup(1,1,&front,&pending)==1);
        assert(mode_calls==1 && !strcmp(reported,"failed-restored"));
        assert(strchr(operations,'M')<strchr(operations,'R'));
    } else if (!strcmp(name,"restore-both-fail") || !strcmp(name,"preservation-failed")) {
        submitted_timeout();reject_mode=1;
        int fail=!strcmp(name,"preservation-failed");
        if (fail) reject_close_id=100;
        struct gbm_bo front=bo(100),pending=bo(101);
        assert(cleanup(1,1,&front,&pending)==EXIT_RETAINED);
        assert(mode_calls==1 && flip_calls==1 && releases==2);
        assert(first_release_close_count==2 && closed_ids[0]==100 && closed_ids[1]==101);
        assert(!strcmp(reported,fail?"preservation-failed":"retained-unconfirmed"));
        assert(now<=3.004 && drm_closed==1 && owner_closed==1);
    } else if (!strcmp(name,"closefb-interrupted")) {
        struct gbm_bo front=bo(100);close_interruptions=2;
        assert(!close_scanout(&front) && closefb_calls==3);
        assert(!((struct scanout *)front.data)->id);destroy_scanout(&front,front.data);
        assert(closefb_calls==3);
    } else if (!strcmp(name,"closefb-missing")) {
        struct gbm_bo front=bo(100);reject_close_id=-1;
        assert(!close_scanout(&front));destroy_scanout(&front,front.data);assert(closefb_calls==1);
    } else if (!strcmp(name,"closefb-unique")) {
        struct gbm_bo front=bo(100);
        assert(!preserve_scanouts(&front,&front) && closefb_calls==1);
        assert(!preserve_scanouts(NULL,NULL));destroy_scanout(&front,front.data);
        assert(closefb_calls==1);
    } else if (!strcmp(name,"rotation")) {
        const int points[][2]={{0,0},{1023,0},{0,599},{1023,599},{511,299},{37,193},{906,417}};
        for (int rotation=90;rotation<=270;rotation+=180) {
            turn=rotation==90?1:3;
            for (size_t i=0;i<sizeof(points)/sizeof(*points);i++) {
                int x=points[i][0],y=points[i][1];
                pos=(struct v4){2*(x+0.5f)/1024-1,1-2*(y+0.5f)/600,0.25f,0.75f};
                color=(struct v3){0.25f,0.5f,0.75f};uv=(struct v2){0.2f,0.7f};opacity=0.6f;
                vertex_shader();
                float px=(gl_Position.x+1)*600/2-0.5f;
                float py=(1-gl_Position.y)*1024/2-0.5f;
                int expected_x=rotation==90?599-y:y;
                int expected_y=rotation==90?x:1023-x;
                assert(fabsf(px-expected_x)<0.001f && fabsf(py-expected_y)<0.001f);
                assert(gl_Position.z==pos.z && gl_Position.w==pos.w);
                assert(rgb.x==color.x && rgb.y==color.y && rgb.z==color.z);
                assert(tex.x==uv.x && tex.y==uv.y && alpha==opacity);
            }
        }
    } else { fprintf(stderr,"unknown case %s\n",name);return 2; }
    return 0;
}
