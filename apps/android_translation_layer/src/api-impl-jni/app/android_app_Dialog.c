#include <gtk/gtk.h>
#include <jni.h>

#include "../defines.h"
#include "../util.h"
#include "../generated_headers/android_app_Dialog.h"
#include "../widgets/android_widget_PopupWindow.h"
#include "android_app_Activity.h"

/* main app window */
extern GtkWindow *window;

static gboolean on_close_request(GtkWidget *dialog, jobject jobj)
{
	printf("on_close_request\n");
	JNIEnv *env = get_jni_env();
	J__DialogInterface__dismiss(env, jobj);
	return FALSE;
}

#define KEYCODE_BACK 4
#define KEYCODE_ESCAPE 111
#define ACTION_DOWN 0
#define ACTION_UP 1

/* Key events that no view consumed go to the dialog, like Window.Callback.dispatchKeyEvent() on
 * Android (the other keys reach the views through GTK): Escape as KEYCODE_ESCAPE, which
 * Dialog.onKeyUp() closes a cancelable dialog on, as on AOSP since P. */
#define FLAG_TRACKING 0x200

static gboolean dispatch_key_flags(jobject jobj, int key_code, int action, int flags)
{
	JNIEnv *env = get_jni_env();
	jobject key_event = J_new__KeyEvent(env, (jlong)0, (jlong)0, action, key_code, 0, 0);
	if (flags)
		_SET_INT_FIELD(key_event, "mFlags", flags);
	jmethodID dispatch = _METHOD(_CLASS(jobj), "dispatchKeyEvent", "(Landroid/view/KeyEvent;)Z");
	gboolean ret = (*env)->CallBooleanMethod(env, jobj, dispatch, key_event);
	if ((*env)->ExceptionCheck(env)) {
		(*env)->ExceptionDescribe(env);
		(*env)->ExceptionClear(env);
	}
	(*env)->DeleteLocalRef(env, key_event);
	return ret;
}

static gboolean dispatch_key(jobject jobj, int key_code, int action)
{
	return dispatch_key_flags(jobj, key_code, action, 0);
}

/* The views had the key first (GTK hands it to the focused widget), each with a KeyEvent of its own. On
 * AOSP one KeyEvent goes through the views and then to the dialog, and the up key keeps FLAG_TRACKING when
 * a view's dispatch (View.dispatchKeyEvent() -> DispatcherState.handleUpEvent()) has ended the tracking of
 * the window's state: Compose's DialogWrapper.onKeyUp() closes on a tracked Escape only. So the up key of
 * an Escape whose down key the dialog took (Dialog.onKeyDown() tracks it) comes tracked. */
static gboolean escape_down_taken;

static gboolean on_key_pressed(GtkEventControllerKey *controller, guint keyval, guint keycode, GdkModifierType state, jobject jobj)
{
	if (keyval != GDK_KEY_Escape)
		return FALSE;
	escape_down_taken = dispatch_key(jobj, KEYCODE_ESCAPE, ACTION_DOWN);
	return escape_down_taken;
}

static gboolean on_key_released(GtkEventControllerKey *controller, guint keyval, guint keycode, GdkModifierType state, jobject jobj)
{
	if (keyval != GDK_KEY_Escape)
		return FALSE;
	gboolean tracked = escape_down_taken;
	escape_down_taken = FALSE;
	return dispatch_key_flags(jobj, KEYCODE_ESCAPE, ACTION_UP, tracked ? FLAG_TRACKING : 0);
}

/* the back button of a mouse is the back key (see atl_window_android_mouse_back()) */
static void on_mouse_back(jobject jobj)
{
	dispatch_key(jobj, KEYCODE_BACK, ACTION_DOWN);
	dispatch_key(jobj, KEYCODE_BACK, ACTION_UP);
}

/* While a dialog is shown, a press in the app's window is a touch outside of the dialog. On AOSP
 * the dialog's window takes it (it is touch-modal): the activity below sees nothing of it, and the
 * dialog cancels itself if it closes on a touch outside (Dialog.onTouchEvent()). */
struct touch_outside {
	GtkWindow *dialog;
	GtkEventController *controller;
	jobject jobj;
};

static gboolean on_touch_outside(GtkEventControllerLegacy *controller, GdkEvent *event, struct touch_outside *outside)
{
	GdkEventType event_type = gdk_event_get_event_type(event);
	if (event_type != GDK_BUTTON_PRESS && event_type != GDK_TOUCH_BEGIN)
		return FALSE;
	atl_window_press_taken(GTK_WIDGET(window), event);
	/* the press activated the app's window: the keyboard focus stays in the dialog, as on AOSP */
	gtk_window_present(outside->dialog);
	JNIEnv *env = get_jni_env();
	(*env)->CallVoidMethod(env, outside->jobj, _METHOD(_CLASS(outside->jobj), "onTouchOutside", "()V"));
	if ((*env)->ExceptionCheck(env)) {
		(*env)->ExceptionDescribe(env);
		(*env)->ExceptionClear(env);
	}
	return TRUE;
}

static void add_touch_outside(GtkWindow *dialog, jobject jobj)
{
	JNIEnv *env = get_jni_env();
	if (g_object_get_data(G_OBJECT(dialog), "touch-outside"))
		return;
	struct touch_outside *outside = g_new0(struct touch_outside, 1);
	outside->dialog = dialog;
	outside->jobj = _REF(jobj);
	GtkEventController *controller = GTK_EVENT_CONTROLLER(gtk_event_controller_legacy_new());
	/* capture phase on the toplevel runs before the view tree's own touch controllers */
	gtk_event_controller_set_propagation_phase(controller, GTK_PHASE_CAPTURE);
	g_signal_connect(controller, "event", G_CALLBACK(on_touch_outside), outside);
	gtk_widget_add_controller(GTK_WIDGET(window), controller);
	outside->controller = controller;
	g_object_set_data(G_OBJECT(dialog), "touch-outside", outside);
	/* the dialog has the input focus: the back button of a mouse is its back key wherever the pointer is */
	atl_window_set_key_window(window, dialog);
}

/* the Dialog of a shown dialog's window (for the keys of game controllers, activity_dispatch_device_key()) */
jobject dialog_get_jobj(GtkWindow *dialog)
{
	JNIEnv *env = get_jni_env();
	struct touch_outside *outside = g_object_get_data(G_OBJECT(dialog), "touch-outside");
	return outside ? (*env)->NewLocalRef(env, outside->jobj) : NULL;
}

static void remove_touch_outside(GtkWindow *dialog)
{
	struct touch_outside *outside = g_object_get_data(G_OBJECT(dialog), "touch-outside");
	if (!outside)
		return;

	JNIEnv *env = get_jni_env();
	gtk_widget_remove_controller(GTK_WIDGET(window), outside->controller);
	if (g_object_get_data(G_OBJECT(window), "key-window") == dialog)
		atl_window_set_key_window(window, NULL);
	_UNREF(outside->jobj);
	g_free(outside);
	g_object_set_data(G_OBJECT(dialog), "touch-outside", NULL);
}

/* A dialog of an activity is a window of the activity's task, as on AOSP (the window token of the activity): its decor
 * view becomes a page of AtlPages above the activity's when it is shown (activity_pages_add_dialog()), inside the
 * app's window. A dialog without an activity (an input method's, a Presentation on another display) is a desktop
 * window of its own. */
static gboolean is_page(jlong ptr)
{
	return !GTK_IS_WINDOW(_PTR(ptr));
}

JNIEXPORT jlong JNICALL Java_android_app_Dialog_nativeInit(JNIEnv *env, jobject this, jlong decor_view_ptr)
{
	GtkWidget *decor_view = GTK_WIDGET(_PTR(decor_view_ptr));
	jobject owner = _GET_OBJ_FIELD(this, "ownerActivity", "Landroid/app/Activity;");
	if (owner && activity_pages_stack()) {
		(*env)->DeleteLocalRef(env, owner);
		GtkWidget *page = gtk_widget_get_parent(decor_view);
		jobject ref = _REF(this);
		/* Escape to the dialog after the views, the window's keys go to it (key_window_jobj()) */
		GtkEventController *controller = gtk_event_controller_key_new();
		g_signal_connect(controller, "key-pressed", G_CALLBACK(on_key_pressed), ref);
		g_signal_connect(controller, "key-released", G_CALLBACK(on_key_released), ref);
		gtk_widget_add_controller(page, controller);
		return _INTPTR(g_object_ref(page));
	}
	GtkWidget *dialog = gtk_window_new();
	gtk_window_set_transient_for(GTK_WINDOW(dialog), window);
	/* an Android dialog is part of the app's window: without decorations of its own (the content
	 * draws its title), so the compositor keeps it centred on the app window instead of showing a
	 * separate "android-translation-layer" window. It is not modal for the compositor, which would
	 * keep the presses outside of it from the app; the dialog takes them (see on_touch_outside). */
	gtk_window_set_decorated(GTK_WINDOW(dialog), FALSE);
	atl_window_android_tab_focus(GTK_WINDOW(dialog));
	atl_window_android_wheel_acceleration(GTK_WINDOW(dialog));
	gtk_window_set_child(GTK_WINDOW(dialog), gtk_widget_get_parent(decor_view));
	jobject ref = _REF(this);
	atl_window_android_mouse_back(GTK_WINDOW(dialog), G_CALLBACK(on_mouse_back), ref);
	atl_window_android_touch_targets(GTK_WINDOW(dialog));
	g_signal_connect(GTK_WINDOW(dialog), "close-request", G_CALLBACK(on_close_request), ref);
	GtkEventController *controller = gtk_event_controller_key_new();
	g_signal_connect(controller, "key-pressed", G_CALLBACK(on_key_pressed), ref);
	g_signal_connect(controller, "key-released", G_CALLBACK(on_key_released), ref);
	gtk_widget_add_controller(dialog, controller);
	return _INTPTR(g_object_ref(dialog));
}

JNIEXPORT void JNICALL Java_android_app_Dialog_nativeSetContentView(JNIEnv *env, jobject this, jlong ptr, jlong widget_ptr)
{
	GtkWindow *dialog = GTK_WINDOW(_PTR(ptr));
	GtkWidget *widget = GTK_WIDGET(_PTR(widget_ptr));

	gtk_window_set_child(dialog, gtk_widget_get_parent(widget));
}

JNIEXPORT void JNICALL Java_android_app_Dialog_nativeShow(JNIEnv *env, jobject this, jlong ptr)
{
	if (is_page(ptr)) {
		jobject owner = _GET_OBJ_FIELD(this, "ownerActivity", "Landroid/app/Activity;");
		jobject window_jobj = _GET_OBJ_FIELD(this, "window", "Landroid/view/Window;");
		activity_pages_add_dialog(env, owner, GTK_WIDGET(_PTR(ptr)), window_jobj);
		(*env)->DeleteLocalRef(env, window_jobj);
		(*env)->DeleteLocalRef(env, owner);
		return;
	}
	GtkWindow *dialog = GTK_WINDOW(_PTR(ptr));
	/* the dialog is in touch mode (no focus shown) if the app window is */
	gtk_window_set_focus_visible(dialog, gtk_window_get_focus_visible(window));
	gtk_window_present(dialog);
	add_touch_outside(dialog, this);
}

JNIEXPORT void JNICALL Java_android_app_Dialog_nativeClose(JNIEnv *env, jobject this, jlong ptr)
{
	if (is_page(ptr)) {
		activity_pages_remove_dialog(env, GTK_WIDGET(_PTR(ptr)));
		return;
	}
	GtkWindow *dialog = GTK_WINDOW(_PTR(ptr));
	remove_touch_outside(dialog);
	/* not gtk_window_close(): it emits close-request, which dismisses the dialog again */
	gtk_widget_set_visible(GTK_WIDGET(dialog), FALSE);
}

JNIEXPORT jboolean JNICALL Java_android_app_Dialog_nativeIsShowing(JNIEnv *env, jobject this, jlong ptr)
{
	if (is_page(ptr))
		return activity_pages_has(GTK_WIDGET(_PTR(ptr)));
	GtkWindow *dialog = GTK_WINDOW(_PTR(ptr));
	return gtk_widget_is_visible(GTK_WIDGET(dialog));
}

static void undim_done(GtkWidget *content)
{
	gtk_widget_remove_css_class(GTK_WIDGET(window), "ATL-dim-behind");
}

/* FLAG_DIM_BEHIND: Android puts a black layer of alpha dimAmount behind the dialog window. The app's
 * window gets a black background and its content fades to 1 - dimAmount, which looks the same. */
JNIEXPORT void JNICALL Java_android_app_Dialog_nativeDimBehind(JNIEnv *env, jclass this, jfloat amount, jint duration)
{
	GtkWidget *content = gtk_window_get_child(window);
	if (!content)
		return;
	if (amount > 0) {
		gtk_widget_add_css_class(GTK_WIDGET(window), "ATL-dim-behind");
		atl_fade_widget(content, 1 - amount, duration, NULL);
	} else {
		atl_fade_widget(content, 1, duration, undim_done);
	}
}
