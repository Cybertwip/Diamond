// SPDX-License-Identifier: MPL-2.0
#include <android/native_activity.h>
#include <android/window.h>
#include <android/native_window_jni.h>
#include <android/looper.h>
#include <android/input.h>
#include <jni.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <sys/timerfd.h>
#include "_cgo_export.h"

typedef struct {
    float left, top, right, bottom;
} Rect;
typedef struct {
    ANativeActivity *activity;
    ANativeWindow *window;
    AInputQueue *input;
    ALooper *looper;
    int timer, down, visible;
    jobject apps;
    int offset, count, budget;
    Rect buttons[9];
    Hyper64Frame last;
} View;

typedef struct {
    JNIEnv *env;
    jobject canvas, paint;
    jmethodID color, size, draw, round, width;
    float w, h, unit;
    View *view;
} Draw;

static void label(Draw *d, float x, float y, float size, const char *s, unsigned color) {
    JNIEnv *e = d->env;
    jstring str = (*e)->NewStringUTF(e, s);
    (*e)->CallVoidMethod(e, d->paint, d->color, (jint)color);
    (*e)->CallVoidMethod(e, d->paint, d->size, size * d->unit);
    float width = (*e)->CallFloatMethod(e, d->paint, d->width, str);
    float room = 2 * (x < .5f ? x : 1 - x) * d->w - 10;
    if (width > room) (*e)->CallVoidMethod(e, d->paint, d->size, size * d->unit * room / width);
    (*e)->CallVoidMethod(e, d->canvas, d->draw, str, x * d->w, y * d->h, d->paint);
    (*e)->DeleteLocalRef(e, str);
}
static void rect(Draw *d, Rect box, unsigned color, float radius) {
    JNIEnv *e = d->env;
    (*e)->CallVoidMethod(e, d->paint, d->color, (jint)color);
    (*e)->CallVoidMethod(e, d->canvas, d->round, box.left, box.top, box.right, box.bottom, radius, radius,
                         d->paint);
}
static void button(Draw *d, int id, float x, float y, float width, const char *text) {
    float h = .033f * d->h;
    Rect box = {(x - width * .5f) * d->w, y * d->h - h, (x + width * .5f) * d->w, y * d->h + h};
    d->view->buttons[id] = box;
    rect(d, box, id == 4 ? 0xffffca68 : 0xff273548, 10 * d->unit);
    label(d, x, y + .011f, 16, text, id == 4 ? 0xff111b28 : 0xfff3f6fb);
}

#include "picker.h"

static void render(View *v, int action) {
    ANativeActivity *a = v->activity;
    JNIEnv *e = a->env;
    Hyper64Frame frame = {0};
    Hyper64Screen(&frame, v->apps ? 0 : action,
                  (int)((long long)sysconf(_SC_PHYS_PAGES) * sysconf(_SC_PAGESIZE) >> 20));
    if (!v->window || !v->visible || (action == 0 && !memcmp(&frame, &v->last, sizeof(frame)))) return;
    if ((*e)->PushLocalFrame(e, 64) < 0) return;
    if (frame.cpus) {
        Hyper64Configure(frame.cpus, frame.mib);
        ANativeActivity_setWindowFlags(a, frame.cpus > 0 ? AWINDOW_FLAG_KEEP_SCREEN_ON : 0,
                                       frame.cpus > 0 ? 0 : AWINDOW_FLAG_KEEP_SCREEN_ON);
    }
    if (frame.launch || v->apps) {
        picker(v, action, frame.launch);
        if ((*e)->ExceptionCheck(e)) {
            (*e)->ExceptionClear(e);
            close_picker(v);
            Hyper64Screen(&frame, 8, (int)((long long)sysconf(_SC_PHYS_PAGES) * sysconf(_SC_PAGESIZE) >> 20));
        }
    }
    jobject surface = ANativeWindow_toSurface(e, v->window);
    if (!surface) goto done;
    jclass sc = (*e)->GetObjectClass(e, surface);
    jmethodID lock =
        (*e)->GetMethodID(e, sc, "lockCanvas", "(Landroid/graphics/Rect;)Landroid/graphics/Canvas;");
    jobject canvas = (*e)->CallObjectMethod(e, surface, lock, NULL);
    if (!canvas) goto done;
    jclass pc = (*e)->FindClass(e, "android/graphics/Paint"),
           cc = (*e)->FindClass(e, "android/graphics/Canvas");
    jobject paint = (*e)->NewObject(e, pc, (*e)->GetMethodID(e, pc, "<init>", "(I)V"), 1);
    jclass align = (*e)->FindClass(e, "android/graphics/Paint$Align");
    jobject center = (*e)->GetStaticObjectField(
        e, align, (*e)->GetStaticFieldID(e, align, "CENTER", "Landroid/graphics/Paint$Align;"));
    (*e)->CallVoidMethod(
        e, paint, (*e)->GetMethodID(e, pc, "setTextAlign", "(Landroid/graphics/Paint$Align;)V"), center);
    float w = ANativeWindow_getWidth(v->window), h = ANativeWindow_getHeight(v->window);
    Draw d = {e,
              canvas,
              paint,
              (*e)->GetMethodID(e, pc, "setColor", "(I)V"),
              (*e)->GetMethodID(e, pc, "setTextSize", "(F)V"),
              (*e)->GetMethodID(e, cc, "drawText", "(Ljava/lang/String;FFLandroid/graphics/Paint;)V"),
              (*e)->GetMethodID(e, cc, "drawRoundRect", "(FFFFFFLandroid/graphics/Paint;)V"),
              (*e)->GetMethodID(e, pc, "measureText", "(Ljava/lang/String;)F"),
              w,
              h,
              w / 380 < h / 660 ? w / 380 : h / 660,
              v};
    (*e)->CallVoidMethod(e, canvas, (*e)->GetMethodID(e, cc, "drawColor", "(I)V"), (jint)0xff101927);
    memset(v->buttons, 0, sizeof(v->buttons));
    if (v->apps) {
        draw_picker(&d);
    } else {
        label(&d, .5, .11, 30, "Hyper64", 0xffffca68);
        label(&d, .5, .154, 16, "RAM64   /   CPU64   /   VRAM64", 0xfff3f6fb);
        label(&d, .5, .202, 14, frame.lines[0], 0xffafc6dd);
        button(&d, 1, .14, .269, .16, "-");
        label(&d, .5, .28, 19, frame.lines[1], 0xfff3f6fb);
        button(&d, 2, .86, .269, .16, "+");
        label(&d, .5, .343, 18, frame.lines[2], 0xffffca68);
        button(&d, 4, .5, .418, .88, "Launch compatible app");
        button(&d, 3, .5, .5, .88, frame.lines[3]);
        label(&d, .5, .578, 14, frame.lines[4], 0xffafc6dd);
        label(&d, .5, .648, 18, "LAN worker", 0xffffca68);
        button(&d, 5, .14, .714, .16, "-");
        label(&d, .5, .725, 17, frame.lines[5], 0xfff3f6fb);
        button(&d, 6, .86, .714, .16, "+");
        button(&d, 7, .5, .798, .88, frame.lines[6]);
        label(&d, .5, .873, 14, frame.lines[7], 0xffafc6dd);
        unsigned long long max = 1;
        for (int i = 0; i < 61; i++)
            if (frame.samples[i] > max) max = frame.samples[i];
        for (int i = 0; i < 61; i++) {
            float x = (.06f + i * .88f / 61) * w;
            rect(&d, (Rect){x, .93f * h - .04f * h * frame.samples[i] / max, x + .012f * w, .93f * h},
                 0xff73cabe, 0);
        }
    }
    (*e)->CallVoidMethod(
        e, surface, (*e)->GetMethodID(e, sc, "unlockCanvasAndPost", "(Landroid/graphics/Canvas;)V"), canvas);
    if (!(*e)->ExceptionCheck(e)) v->last = frame;
done:
    if ((*e)->ExceptionCheck(e)) (*e)->ExceptionClear(e);
    (*e)->PopLocalFrame(e, NULL);
}

static int input(int fd, int events, void *data) {
    View *v = data;
    AInputEvent *ev;
    while (AInputQueue_getEvent(v->input, &ev) >= 0) {
        if (AInputQueue_preDispatchEvent(v->input, ev)) continue;
        int touch = AInputEvent_getType(ev) == AINPUT_EVENT_TYPE_MOTION;
        if (touch) {
            int act = AMotionEvent_getAction(ev) & AMOTION_EVENT_ACTION_MASK;
            float x = AMotionEvent_getX(ev, 0), y = AMotionEvent_getY(ev, 0);
            int hit = 0;
            for (int i = 1; i <= 8; i++) {
                Rect r = v->buttons[i];
                if (x >= r.left && x < r.right && y >= r.top && y < r.bottom) hit = i;
            }
            if (act == AMOTION_EVENT_ACTION_DOWN) v->down = hit;
            if (act == AMOTION_EVENT_ACTION_CANCEL) v->down = 0;
            if (act == AMOTION_EVENT_ACTION_UP && hit && hit == v->down) {
                v->down = 0;
                render(v, hit);
            }
        }
        AInputQueue_finishEvent(v->input, ev, touch);
    }
    return 1;
}
static int refresh(int fd, int events, void *data) {
    uint64_t ticks;
    if (read(fd, &ticks, sizeof(ticks)) > 0) render(data, 0);
    return 1;
}
static void window(ANativeActivity *a, ANativeWindow *w) {
    View *v = a->instance;
    v->window = w;
    render(v, -2);
}
static void gone(ANativeActivity *a, ANativeWindow *w) { ((View *)a->instance)->window = NULL; }
static void attach(ANativeActivity *a, AInputQueue *q) {
    View *v = a->instance;
    v->input = q;
    AInputQueue_attachLooper(q, v->looper, ALOOPER_POLL_CALLBACK, input, v);
}
static void detach(ANativeActivity *a, AInputQueue *q) {
    AInputQueue_detachLooper(q);
    ((View *)a->instance)->input = NULL;
}
static void resume(ANativeActivity *a) {
    View *v = a->instance;
    v->visible = 1;
    struct itimerspec t = {{0, 400000000}, {0, 400000000}};
    timerfd_settime(v->timer, 0, &t, NULL);
    render(v, -2);
}
static void pause_view(ANativeActivity *a) {
    View *v = a->instance;
    v->visible = 0;
    struct itimerspec t = {0};
    timerfd_settime(v->timer, 0, &t, NULL);
}
static void stop_view(ANativeActivity *a) {
    Hyper64Configure(0, 0);
    ANativeActivity_setWindowFlags(a, 0, AWINDOW_FLAG_KEEP_SCREEN_ON);
}
static void destroy(ANativeActivity *a) {
    View *v = a->instance;
    v->visible = 0;
    close_picker(v);
    render(v, -1);
    ALooper_removeFd(v->looper, v->timer);
    close(v->timer);
    free(v);
}
JNIEXPORT void ANativeActivity_onCreate(ANativeActivity *a, void *saved, size_t n) {
    View *v = calloc(1, sizeof(*v));
    if (!v) {
        ANativeActivity_finish(a);
        return;
    }
    a->instance = v;
    v->activity = a;
    v->looper = ALooper_forThread();
    v->timer = timerfd_create(CLOCK_MONOTONIC, TFD_NONBLOCK | TFD_CLOEXEC);
    ALooper_addFd(v->looper, v->timer, ALOOPER_POLL_CALLBACK, ALOOPER_EVENT_INPUT, refresh, v);
    a->callbacks->onResume = resume;
    a->callbacks->onPause = pause_view;
    a->callbacks->onStop = stop_view;
    a->callbacks->onNativeWindowCreated = window;
    a->callbacks->onNativeWindowResized = window;
    a->callbacks->onNativeWindowRedrawNeeded = window;
    a->callbacks->onNativeWindowDestroyed = gone;
    a->callbacks->onInputQueueCreated = attach;
    a->callbacks->onInputQueueDestroyed = detach;
    a->callbacks->onDestroy = destroy;
}
