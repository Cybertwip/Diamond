// SPDX-License-Identifier: GPL-3.0-only
// Host fixture for NativeActivity callbacks, linked without GTK or a display.
#include <assert.h>
#include "../../src/api-impl-jni/android_app_NativeActivity.c"

static int window, queue, acquisitions, releases;
static char events[32];
static int count;

static void event(char kind) { events[count++] = kind; }
static void created(ANativeActivity *activity, ANativeWindow *w) { assert(w == &window); event('C'); }
static void resized(ANativeActivity *activity, ANativeWindow *w) { assert(w == &window); event('S'); }
static void redraw(ANativeActivity *activity, ANativeWindow *w) { assert(w == &window); event('R'); }
static void destroyed(ANativeActivity *activity, ANativeWindow *w) { assert(w == &window); event('D'); }
static void destroyed_activity(ANativeActivity *activity) { event('X'); }
static void low_memory(ANativeActivity *activity) { event('M'); }
static void configuration(ANativeActivity *activity) { event('F'); }
static void queue_added(ANativeActivity *activity, AInputQueue *q) { assert(q == &queue); event('+'); }
static void queue_removed(ANativeActivity *activity, AInputQueue *q) { assert(q == &queue); event('-'); }
static void content(ANativeActivity *activity, const ARect *r)
{
	assert(r->left == -2 && r->top == 4 && r->right == 28 && r->bottom == 54);
	event('B');
}

void *bionic_dlopen(const char *path, int flags) { abort(); }
void *bionic_dlsym(void *handle, const char *symbol) { abort(); }
struct AssetManager *AAssetManager_fromJava(JNIEnv *env, jobject assets) { abort(); }
ANativeWindow *ANativeWindow_fromSurface(JNIEnv *env, jobject surface)
{
	assert(surface);
	acquisitions++;
	return &window;
}
void ANativeWindow_release(ANativeWindow *w) { assert(w == &window); releases++; }

int main(void)
{
	struct NativeCode *code = NativeCode_new(NULL, NULL);
	assert(code && !code->native_activity.instance && !code->nativeWindow);
	code->callbacks = (ANativeActivityCallbacks){
		.onNativeWindowCreated = created, .onNativeWindowResized = resized,
		.onNativeWindowRedrawNeeded = redraw, .onNativeWindowDestroyed = destroyed,
		.onContentRectChanged = content, .onDestroy = destroyed_activity,
		.onInputQueueCreated = queue_added, .onInputQueueDestroyed = queue_removed,
		.onConfigurationChanged = configuration, .onLowMemory = low_memory,
	};
	jobject surface = (jobject)&window;
	jlong handle = _INTPTR(code);
#define CALL(fn, ...) Java_android_app_NativeActivity_##fn##Native(NULL, NULL, handle, ##__VA_ARGS__)
	CALL(onSurfaceCreated, surface);
	CALL(onSurfaceChanged, surface, 1, 0, 0);
	assert(!acquisitions);
	CALL(onSurfaceChanged, surface, 1, 640, 480);
	CALL(onSurfaceChanged, surface, 1, 640, 480);
	CALL(onSurfaceChanged, surface, 1, 640, 400);
	CALL(onSurfaceRedrawNeeded, surface);
	CALL(onContentRectChanged, -2, 4, 30, 50);
	CALL(onInputQueueCreated, _INTPTR(&queue));
	CALL(onInputQueueDestroyed, _INTPTR(&queue));
	CALL(onLowMemory);
	CALL(onConfigurationChanged);
	assert(acquisitions == 1 && !releases);
	CALL(onSurfaceDestroyed);
	CALL(onSurfaceDestroyed);
	CALL(onSurfaceRedrawNeeded, surface);
	assert(releases == 1);
	CALL(onSurfaceCreated, surface);
	CALL(onSurfaceChanged, surface, 1, 640, 400);
	Java_android_app_NativeActivity_unloadNativeCode(NULL, NULL, handle);
	assert(acquisitions == 2 && releases == 2);
	assert(!strcmp(events, "CSRB+-MFDCDX"));
	return 0;
}
