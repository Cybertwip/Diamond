#include <gtk/gtk.h>
#include <gdk/wayland/gdkwayland.h>
#include <libportal/portal.h>

#include <jni.h>
#include <math.h>
#include <string.h>

#include "../defines.h"
#include "../util.h"
#include "../generated_headers/android_app_Activity.h"
#include "../../main-executable/back_button.h"
#include "../content/android_content_Context.h"
#include "../widgets/WrapperWidget.h"
#include "android_app_Activity.h"

extern GtkWindow *window;

static GList *activity_backlog = NULL;
static jobject activity_current = NULL;

/* in another process of the app (android:process, see ATLProcess.java) every activity was started by one of
 * another process: on Android that one is below it in the same task, so back goes to it */
static gboolean starter_below(void)
{
	return getenv("ATL_PROCESS_NAME") != NULL;
}

/* the activity change that plays window animations: from which activity, and whether the new one
 * opens (otherwise one is closed, or it is recreated if transition_from is NULL) */
static jobject transition_from = NULL;
static gboolean transition_opening = FALSE;

/* The window's child is a GtkOverlay around the windows of the activities (AtlPages, see doc/activity-windows.md):
 * the window that an activity change animates out is shown by a snapshot (AtlWindowGhost) in one of the two
 * layers around them - below for an opening change (the new window slides in over the old one), above for a
 * closing one (the old window slides away over the revealed one). */
static GtkWidget *pages;
static GtkWidget *pages_below;
static GtkWidget *pages_above;

static gboolean on_touch_outside(GtkEventControllerLegacy *controller, GdkEvent *event, gpointer user_data);
static GType atl_pages_get_type(void);

GtkWidget *activity_pages_new(void)
{
	GtkWidget *overlay = gtk_overlay_new();
	pages_below = gtk_box_new(GTK_ORIENTATION_VERTICAL, 0);
	pages = g_object_new(atl_pages_get_type(), NULL);
	pages_above = gtk_box_new(GTK_ORIENTATION_VERTICAL, 0);
	gtk_widget_set_can_target(pages_above, FALSE);
	gtk_overlay_set_child(GTK_OVERLAY(overlay), pages_below);
	gtk_overlay_add_overlay(GTK_OVERLAY(overlay), pages);
	gtk_overlay_set_measure_overlay(GTK_OVERLAY(overlay), pages, TRUE);
	gtk_overlay_add_overlay(GTK_OVERLAY(overlay), pages_above);
	GtkEventController *controller = gtk_event_controller_legacy_new();
	g_signal_connect(controller, "event", G_CALLBACK(on_touch_outside), NULL);
	gtk_widget_add_controller(pages, controller);
	return overlay;
}

GtkWidget *activity_pages_stack(void)
{
	return pages;
}

/* ---- AtlWindowGhost: the snapshot of a window that an activity change animates out ---- */

#define ATL_TYPE_WINDOW_GHOST (atl_window_ghost_get_type())
G_DECLARE_FINAL_TYPE(AtlWindowGhost, atl_window_ghost, ATL, WINDOW_GHOST, GtkWidget)

struct _AtlWindowGhost {
	GtkWidget parent_instance;
	GskRenderNode *image; /* what the window showed, as it was when the change started */
	float alpha;
	float matrix[9]; /* android.graphics.Matrix values of the window animation */
	gint64 start;
	gint64 duration; /* ms */
};

G_DEFINE_FINAL_TYPE(AtlWindowGhost, atl_window_ghost, GTK_TYPE_WIDGET)

static void atl_window_ghost_snapshot(GtkWidget *widget, GtkSnapshot *snapshot)
{
	AtlWindowGhost *ghost = ATL_WINDOW_GHOST(widget);
	graphene_matrix_t matrix;
	/* a 2D affine transformation: x' = xx * x + xy * y + x_0, y' = yx * x + yy * y + y_0 */
	graphene_matrix_init_from_2d(&matrix, ghost->matrix[0], ghost->matrix[3], ghost->matrix[1], ghost->matrix[4], ghost->matrix[2], ghost->matrix[5]);
	GskTransform *transform = gsk_transform_matrix(NULL, &matrix);
	gtk_snapshot_save(snapshot);
	gtk_snapshot_transform(snapshot, transform);
	gtk_snapshot_push_opacity(snapshot, ghost->alpha);
	if (ghost->image)
		gtk_snapshot_append_node(snapshot, ghost->image);
	gtk_snapshot_pop(snapshot);
	gtk_snapshot_restore(snapshot);
	gsk_transform_unref(transform);
}

static void atl_window_ghost_dispose(GObject *object)
{
	g_clear_pointer(&ATL_WINDOW_GHOST(object)->image, gsk_render_node_unref);
	G_OBJECT_CLASS(atl_window_ghost_parent_class)->dispose(object);
}

static void atl_window_ghost_class_init(AtlWindowGhostClass *class)
{
	G_OBJECT_CLASS(class)->dispose = atl_window_ghost_dispose;
	GTK_WIDGET_CLASS(class)->snapshot = atl_window_ghost_snapshot;
}

static void atl_window_ghost_init(AtlWindowGhost *ghost)
{
	ghost->alpha = 1;
	ghost->matrix[0] = ghost->matrix[4] = ghost->matrix[8] = 1;
	gtk_widget_set_can_target(GTK_WIDGET(ghost), FALSE);
	gtk_widget_set_overflow(GTK_WIDGET(ghost), GTK_OVERFLOW_HIDDEN);
	gtk_widget_set_hexpand(GTK_WIDGET(ghost), TRUE);
	gtk_widget_set_vexpand(GTK_WIDGET(ghost), TRUE);
}

/* each frame: Activity.sampleWindowTransition() gives the transformation of the window animation */
static gboolean ghost_tick(GtkWidget *widget, GdkFrameClock *clock, gpointer user_data)
{
	AtlWindowGhost *ghost = ATL_WINDOW_GHOST(widget);
	gint64 now = gdk_frame_clock_get_frame_time(clock);
	if (!ghost->start)
		ghost->start = now;
	JNIEnv *env = get_jni_env();
	jfloatArray values = (*env)->NewFloatArray(env, 10);
	jboolean more = J__Activity__sampleWindowTransition(env, (now - ghost->start) / 1000, values);
	if ((*env)->ExceptionCheck(env)) {
		(*env)->ExceptionDescribe(env);
		(*env)->ExceptionClear(env);
		more = FALSE;
	}
	if (more) {
		float out[10];
		(*env)->GetFloatArrayRegion(env, values, 0, 10, out);
		ghost->alpha = out[0];
		memcpy(ghost->matrix, out + 1, sizeof(ghost->matrix));
		gtk_widget_queue_draw(widget);
	}
	(*env)->DeleteLocalRef(env, values);
	if (!more)
		gtk_box_remove(GTK_BOX(gtk_widget_get_parent(widget)), widget);
	return more ? G_SOURCE_CONTINUE : G_SOURCE_REMOVE;
}

/* shows a snapshot of what is about to be left (a page, or all of AtlPages), for the time the window animations need */
static void ghost_start(GtkWidget *what, gboolean below)
{
	AtlWindowGhost *ghost = g_object_new(ATL_TYPE_WINDOW_GHOST, NULL);
	GtkSnapshot *snapshot = gtk_snapshot_new();
	gtk_widget_snapshot_child(gtk_widget_get_parent(what), what, snapshot);
	ghost->image = gtk_snapshot_free_to_node(snapshot);
	gtk_box_append(GTK_BOX(below ? pages_below : pages_above), GTK_WIDGET(ghost));
	gtk_widget_add_tick_callback(GTK_WIDGET(ghost), ghost_tick, NULL, NULL);
}

/* ---- AtlPages: the windows of the activities of the task, like AOSP's window stack (doc/activity-windows.md) ----
 * The children are the pages (decor views) of the activities in back stack order, bottom first, and the popovers of
 * WindowManagerImpl, which are windows of their own. pages_update() decides which pages are visible; those are drawn
 * live, bottom to top, the one dim layer right below the topmost visible page with FLAG_DIM_BEHIND. A page that is not
 * floating fills the window, a floating one gets the frame of Window.layoutFloating(). Only the top page takes input
 * and focus; presses next to a floating top page go to it as well (on_touch_outside()). */

typedef struct {
	jobject window; /* android.view.Window of the page's activity or dialog (global reference) */
	gboolean floating; /* windowIsFloating */
	/* the window of a dialog: the page of the activity it belongs to (only compared), NULL for an activity's */
	GtkWidget *owner;
} PageInfo;

static void page_info_free(gpointer data)
{
	PageInfo *info = data;
	(*get_jni_env())->DeleteGlobalRef(get_jni_env(), info->window);
	g_free(info);
}

/* NULL for a child that is not a page (a popover) */
static PageInfo *page_info(GtkWidget *child)
{
	return g_object_get_data(G_OBJECT(child), "atl-page");
}

#define ATL_TYPE_PAGES (atl_pages_get_type())
G_DECLARE_FINAL_TYPE(AtlPages, atl_pages, ATL, PAGES, GtkWidget)

struct _AtlPages {
	GtkWidget parent_instance;
	GtkWidget *top; /* the visible page on top: input and focus */
	/* the dim layer (Dimmer): drawn right below dim_page, or over all pages while it fades out after dim_page was
	 * removed (NULL); dim is the amount shown, fading from dim_from to dim_to */
	GtkWidget *dim_page;
	float dim, dim_from, dim_to;
	gint64 dim_start, dim_duration; /* us */
	guint dim_tick;
};

G_DEFINE_FINAL_TYPE(AtlPages, atl_pages, GTK_TYPE_WIDGET)

/* like GtkStack (homogeneous): as large as the largest page that is not floating */
static void atl_pages_measure(GtkWidget *widget, GtkOrientation orientation, int for_size, int *minimum, int *natural, int *minimum_baseline, int *natural_baseline)
{
	*minimum = *natural = 0;
	for (GtkWidget *child = gtk_widget_get_first_child(widget); child; child = gtk_widget_get_next_sibling(child)) {
		PageInfo *info = page_info(child);
		if (!info || info->floating || info->owner || !gtk_widget_get_visible(child))
			continue;
		int child_minimum, child_natural;
		gtk_widget_measure(child, orientation, for_size, &child_minimum, &child_natural, NULL, NULL);
		*minimum = MAX(*minimum, child_minimum);
		*natural = MAX(*natural, child_natural);
	}
}

static void atl_pages_size_allocate(GtkWidget *widget, int width, int height, int baseline)
{
	JNIEnv *env = get_jni_env();
	for (GtkWidget *child = gtk_widget_get_first_child(widget); child; child = gtk_widget_get_next_sibling(child)) {
		PageInfo *info = page_info(child);
		if (!info || !gtk_widget_get_child_visible(child))
			continue;
		if (!info->floating && !info->owner) {
			gtk_widget_allocate(child, width, height, -1, NULL);
			continue;
		}
		int minimum;
		gtk_widget_measure(child, GTK_ORIENTATION_HORIZONTAL, -1, &minimum, NULL, NULL, NULL); /* GTK's order; the size is the window's */
		jintArray frame_array = (*env)->NewIntArray(env, 4);
		J__Window__layoutFloating(env, info->window, width, height, frame_array);
		jint frame[4] = {0, 0, width, height};
		if ((*env)->ExceptionCheck(env)) {
			(*env)->ExceptionDescribe(env);
			(*env)->ExceptionClear(env);
		} else {
			(*env)->GetIntArrayRegion(env, frame_array, 0, 4, frame);
		}
		(*env)->DeleteLocalRef(env, frame_array);
		gtk_widget_allocate(child, frame[2], frame[3], -1, gsk_transform_translate(NULL, &GRAPHENE_POINT_INIT(frame[0], frame[1])));
	}
}

static void atl_pages_snapshot(GtkWidget *widget, GtkSnapshot *snapshot)
{
	AtlPages *self = ATL_PAGES(widget);
	graphene_rect_t bounds = GRAPHENE_RECT_INIT(0, 0, gtk_widget_get_width(widget), gtk_widget_get_height(widget));
	for (GtkWidget *child = gtk_widget_get_first_child(widget); child; child = gtk_widget_get_next_sibling(child)) {
		if (!page_info(child) || !gtk_widget_get_child_visible(child))
			continue;
		if (child == self->dim_page && self->dim > 0)
			gtk_snapshot_append_color(snapshot, &(GdkRGBA){0, 0, 0, self->dim}, &bounds);
		gtk_widget_snapshot_child(widget, child, snapshot);
		static gboolean first_frame = TRUE;
		if (first_frame && activity_current != NULL && bounds.size.width > 0 && bounds.size.height > 0) {
			first_frame = FALSE;
			J__Activity__firstWindowFrame(get_jni_env());
		}
	}
	if (!self->dim_page && self->dim > 0)
		gtk_snapshot_append_color(snapshot, &(GdkRGBA){0, 0, 0, self->dim}, &bounds);
}

static void atl_pages_dispose(GObject *object)
{
	AtlPages *self = ATL_PAGES(object);
	GtkWidget *child;
	if (self->dim_tick)
		gtk_widget_remove_tick_callback(GTK_WIDGET(self), self->dim_tick);
	self->dim_tick = 0;
	while ((child = gtk_widget_get_first_child(GTK_WIDGET(self))))
		gtk_widget_unparent(child);
	G_OBJECT_CLASS(atl_pages_parent_class)->dispose(object);
}

static void atl_pages_class_init(AtlPagesClass *class)
{
	G_OBJECT_CLASS(class)->dispose = atl_pages_dispose;
	GTK_WIDGET_CLASS(class)->measure = atl_pages_measure;
	GTK_WIDGET_CLASS(class)->size_allocate = atl_pages_size_allocate;
	GTK_WIDGET_CLASS(class)->snapshot = atl_pages_snapshot;
}

static void atl_pages_init(AtlPages *self)
{
	gtk_widget_set_overflow(GTK_WIDGET(self), GTK_OVERFLOW_HIDDEN);
}

static gboolean dim_tick(GtkWidget *widget, GdkFrameClock *clock, gpointer user_data)
{
	AtlPages *self = ATL_PAGES(widget);
	gint64 now = gdk_frame_clock_get_frame_time(clock);
	if (!self->dim_start)
		self->dim_start = now;
	double t = self->dim_duration > 0 ? (double)(now - self->dim_start) / self->dim_duration : 1;
	self->dim = t >= 1 ? self->dim_to : self->dim_from + (self->dim_to - self->dim_from) * t;
	gtk_widget_queue_draw(widget);
	if (t < 1)
		return G_SOURCE_CONTINUE;
	self->dim_tick = 0;
	return G_SOURCE_REMOVE;
}

/* Dimmer: the dim layer goes to page with amount (or away, page NULL); a change of the amount fades in 200 ms
 * (times the animator duration scale), as AOSP's default dim animation. A dim whose page was covered by an opaque
 * one goes at once (it is below that page). */
static void pages_dim(AtlPages *self, GtkWidget *page, float amount)
{
	GtkWidget *old = self->dim_page;
	gboolean old_gone = old && gtk_widget_get_parent(old) != GTK_WIDGET(self);
	if (page)
		self->dim_page = page;
	else if (old_gone)
		self->dim_page = NULL;
	else if (old && !gtk_widget_get_child_visible(old))
		self->dim = 0;
	if (self->dim_tick)
		gtk_widget_remove_tick_callback(GTK_WIDGET(self), self->dim_tick);
	self->dim_tick = 0;
	if (self->dim == amount) {
		gtk_widget_queue_draw(GTK_WIDGET(self));
		return;
	}
	JNIEnv *env = get_jni_env();
	jclass animator = (*env)->FindClass(env, "android/animation/ValueAnimator");
	float scale = (*env)->CallStaticFloatMethod(env, animator, (*env)->GetStaticMethodID(env, animator, "getDurationScale", "()F"));
	if ((*env)->ExceptionCheck(env)) {
		(*env)->ExceptionDescribe(env);
		(*env)->ExceptionClear(env);
		scale = 1;
	}
	(*env)->DeleteLocalRef(env, animator);
	self->dim_from = self->dim;
	self->dim_to = amount;
	self->dim_start = 0;
	self->dim_duration = 200 * 1000 * scale;
	self->dim_tick = gtk_widget_add_tick_callback(GTK_WIDGET(self), dim_tick, NULL, NULL);
}

static GtkWidget *get_decor_view(JNIEnv *env, jobject activity)
{
	jobject window_jobj = _GET_OBJ_FIELD(activity, "window", "Landroid/view/Window;");
	jobject decor_view_jobj = _GET_OBJ_FIELD(window_jobj, "decorView", "Landroid/view/ViewGroup;");
	GtkWidget *decor_view = GTK_WIDGET(_PTR(_GET_LONG_FIELD(decor_view_jobj, "widget")));
	/* called from signal handlers and idles, outside of a native method: these would stay */
	(*env)->DeleteLocalRef(env, decor_view_jobj);
	(*env)->DeleteLocalRef(env, window_jobj);
	return gtk_widget_get_parent(decor_view);
}

/* like ViewRootImpl: the window's views get the focus change, its decor view hands it to the
 * Window.Callback (AppCompat wraps the activity in its own) */
static void window_focus_changed(JNIEnv *env, jobject activity, jboolean has_focus)
{
	jobject window_jobj = _GET_OBJ_FIELD(activity, "window", "Landroid/view/Window;");
	J__Window__dispatchWindowFocusChanged(env, window_jobj, has_focus);
	if ((*env)->ExceptionCheck(env)) {
		(*env)->ExceptionDescribe(env);
		(*env)->ExceptionClear(env);
	}
	(*env)->DeleteLocalRef(env, window_jobj);
}

/* the activity whose window has the focus, like the focused window of the window manager */
static jobject focused_activity = NULL;

/* like the input dispatcher, the window that had the focus loses it before the next one gains it; an
 * activity that is paused keeps the focus until the next one is resumed, and one that is destroyed
 * meanwhile (finished or recreated) is not told, its window is gone */
static void activity_take_focus(JNIEnv *env, jobject activity)
{
	if (focused_activity) {
		if (!(*env)->IsSameObject(env, focused_activity, activity))
			window_focus_changed(env, focused_activity, false);
		_UNREF(focused_activity);
	}
	focused_activity = _REF(activity);
	window_focus_changed(env, activity, true);
}

/* fields of android.app.Activity itself, which an app's subclass may hide with fields of the same name */
static jboolean activity_get_bool(JNIEnv *env, jobject activity, const char *name)
{
	return (*env)->GetBooleanField(env, activity, _FIELD_ID(_CACHED_CLASS(Activity), name, "Z"));
}

/* like AOSP, the activity that is left is paused before the next one comes up, loses the focus when that
 * one is resumed (see activity_take_focus) and is stopped only once it is idle (see stop_when_idle) */
static void activity_pause(JNIEnv *env, jobject activity, bool user_leaving)
{
	if (!_GET_BOOL_FIELD(activity, "paused")) {
		J__Activity__onTopResumedActivityChanged(env, activity, false);
		if ((*env)->ExceptionCheck(env)) {
			(*env)->ExceptionDescribe(env);
			(*env)->ExceptionClear(env);
		}
		if (user_leaving) {
			J__Activity__performUserLeaving(env, activity);
			if ((*env)->ExceptionCheck(env)) {
				(*env)->ExceptionDescribe(env);
				(*env)->ExceptionClear(env);
			}
		}
		J__Activity__performPause(env, activity);
		if ((*env)->ExceptionCheck(env)) {
			(*env)->ExceptionDescribe(env);
			(*env)->ExceptionClear(env);
		}
	}
}

/* onStop(), then (unless it is finishing or save_state is false) onSaveInstanceState() */
static void activity_stop(JNIEnv *env, jobject activity, bool save_state)
{
	if (!activity_get_bool(env, activity, "started"))
		return;
	J__Activity__performStop(env, activity, save_state);
	if ((*env)->ExceptionCheck(env)) {
		(*env)->ExceptionDescribe(env);
		(*env)->ExceptionClear(env);
	}
}

/* AOSP stops the activity that was left once the next one is idle, not while the app is still in the
 * call that started or finished an activity: that call may still change the fragments of the activity
 * it left, which must not have saved its state yet */
static jobject pinned_activity;

/* ActivityRecord.occludesParent(): a floating or translucent window (ActivityInfo.isTranslucentOrFloating(),
 * e.g. a dialog-themed activity) lets the activity behind it be seen */
static gboolean activity_occludes(JNIEnv *env, jobject activity)
{
	jobject window_jobj = _GET_OBJ_FIELD(activity, "window", "Landroid/view/Window;");
	gboolean occludes = !window_jobj || !(_GET_BOOL_FIELD(window_jobj, "isFloating") || _GET_BOOL_FIELD(window_jobj, "isTranslucent"));
	(*env)->DeleteLocalRef(env, window_jobj);
	return occludes;
}

static void stop_if_paused(JNIEnv *env, jobject activity)
{
	/* unless it came back meanwhile, or went into picture-in-picture: that one stays paused and visible */
	if (_GET_BOOL_FIELD(activity, "paused") && !(pinned_activity && (*env)->IsSameObject(env, activity, pinned_activity)))
		activity_stop(env, activity, true);
}

/* like AOSP's visibility update (TaskFragment.updateActivityVisibilities()): from the top of the back stack down,
 * activities are visible up to and including the first one that occludes what is behind it; those below are
 * stopped, the visible ones that are not on top stay paused (an activity under a dialog-themed one gets onPause
 * only). An activity that left the back stack (finished) is stopped as before. */
static gboolean stop_when_idle(gpointer activity)
{
	JNIEnv *env = get_jni_env();
	gboolean in_backlog = FALSE;
	gboolean visible = TRUE;
	for (GList *l = activity_backlog; l != NULL; l = l->next) {
		if ((*env)->IsSameObject(env, l->data, activity))
			in_backlog = TRUE;
		if (!visible)
			stop_if_paused(env, l->data);
		else if (activity_occludes(env, l->data))
			visible = FALSE;
	}
	if (!in_backlog)
		stop_if_paused(env, activity);
	_UNREF(activity);
	return G_SOURCE_REMOVE;
}

static void stop_later(JNIEnv *env, jobject activity)
{
	g_idle_add(stop_when_idle, _REF(activity));
}

static void pages_update(JNIEnv *env, GtkWidget *shown);

static void activity_close(JNIEnv *env, jobject activity)
{
	// in case some exception was left unhandled in native code, print it here so we don't confuse it with an exception thrown by onDestroy
	if ((*env)->ExceptionCheck(env)) {
		fprintf(stderr, "activity.onDestroy: seems there was a pending exception... :");
		(*env)->ExceptionDescribe(env);
		(*env)->ExceptionClear(env);
	}

	activity_stop(env, activity, false);

	if (focused_activity && (*env)->IsSameObject(env, focused_activity, activity)) {
		_UNREF(focused_activity);
		focused_activity = NULL;
	}

	GtkWidget *decor_view = get_decor_view(env, activity);
	if (pages && gtk_widget_get_parent(decor_view) == pages) {
		gtk_widget_unparent(decor_view);
		pages_update(env, NULL);
	}

	/* -- run the activity's onDestroy -- */
	J__Activity__performDestroy(env, activity);
	if ((*env)->ExceptionCheck(env)) {
		(*env)->ExceptionDescribe(env);
		(*env)->ExceptionClear(env);
	}
}

static void weak_ref_free(gpointer ref)
{
	g_weak_ref_clear(ref);
	g_free(ref);
}

/* gives the focus back to a widget without the viewports around it scrolling to it */
static void grab_focus_in_place(GtkWidget *widget)
{
	GSList *viewports = NULL;
	for (GtkWidget *w = widget; w; w = gtk_widget_get_parent(w)) {
		if (GTK_IS_VIEWPORT(w) && gtk_viewport_get_scroll_to_focus(GTK_VIEWPORT(w))) {
			gtk_viewport_set_scroll_to_focus(GTK_VIEWPORT(w), FALSE);
			viewports = g_slist_prepend(viewports, w);
		}
	}
	gtk_widget_grab_focus(widget);
	for (GSList *l = viewports; l; l = l->next)
		gtk_viewport_set_scroll_to_focus(GTK_VIEWPORT(l->data), TRUE);
	g_slist_free(viewports);
}

/* WindowManager.addView() of the activity's window: its page goes into AtlPages, hidden until pages_update() shows it.
 * Like Activity.makeVisible(), the decor view is asked for (installDecor(): windowIsFloating, windowIsTranslucent). */
static void pages_add(JNIEnv *env, jobject activity, GtkWidget *page)
{
	jobject window_jobj = _GET_OBJ_FIELD(activity, "window", "Landroid/view/Window;");
	jobject decor = (*env)->CallObjectMethod(env, window_jobj, _METHOD(_CLASS(window_jobj), "getDecorView", "()Landroid/view/View;"));
	if ((*env)->ExceptionCheck(env)) {
		(*env)->ExceptionDescribe(env);
		(*env)->ExceptionClear(env);
	}
	PageInfo *info = g_new0(PageInfo, 1);
	info->window = (*env)->NewGlobalRef(env, window_jobj);
	info->floating = _GET_BOOL_FIELD(window_jobj, "isFloating");
	g_object_set_data_full(G_OBJECT(page), "atl-page", info, page_info_free);
	(*env)->DeleteLocalRef(env, decor);
	(*env)->DeleteLocalRef(env, window_jobj);
	gtk_widget_set_child_visible(page, FALSE);
	gtk_widget_insert_before(page, pages, NULL);
}

/* Like TaskFragment.updateActivityVisibilities() for the windows: from the top of the back stack down, the pages
 * of the activities up to and including the first one that occludes what is behind it (activity_occludes(), the
 * same rule as for stopping, stop_when_idle()) are visible; those below are hidden. A visible activity whose page
 * is not in AtlPages yet gets it now (Activity.makeVisible(): e.g. one that started a translucent activity from
 * onCreate()), except the top of the back stack, whose page comes when it is shown after onResume() (shown).
 * The pages keep the order of the back stack; the top visible page gets input and focus; the dim layer goes
 * right below the topmost visible page with FLAG_DIM_BEHIND (Dimmer). */
static void pages_update(JNIEnv *env, GtkWidget *shown)
{
	if (!pages)
		return;
	AtlPages *self = ATL_PAGES(pages);
	GList *visible = NULL; /* top first */
	for (GList *l = activity_backlog; l; l = l->next) {
		GtkWidget *page = get_decor_view(env, l->data);
		if (gtk_widget_get_parent(page) != pages) {
			if (l == activity_backlog && page != shown)
				continue;
			pages_add(env, l->data, page);
		}
		visible = g_list_append(visible, page);
		if (activity_occludes(env, l->data))
			break;
	}
	GtkWidget *prev = NULL;
	for (GList *l = g_list_last(activity_backlog); l; l = l->prev) {
		GtkWidget *page = get_decor_view(env, l->data);
		if (gtk_widget_get_parent(page) != pages)
			continue;
		/* the windows of its dialogs right above it, in the order they were shown */
		GList *group = g_list_prepend(NULL, page);
		for (GtkWidget *child = gtk_widget_get_first_child(pages); child; child = gtk_widget_get_next_sibling(child))
			if (page_info(child) && page_info(child)->owner == page)
				group = g_list_prepend(group, child);
		group = g_list_reverse(group);
		for (GList *g = group; g; g = g->next) {
			if ((prev ? gtk_widget_get_next_sibling(prev) : gtk_widget_get_first_child(pages)) != g->data)
				gtk_widget_insert_after(g->data, pages, prev);
			prev = g->data;
		}
		g_list_free(group);
	}
	/* a dialog's window is visible with its activity's */
	for (GtkWidget *child = gtk_widget_get_first_child(pages); child; child = gtk_widget_get_next_sibling(child)) {
		PageInfo *info = page_info(child);
		if (!info)
			continue;
		gboolean shown = g_list_find(visible, info->owner ? info->owner : child) != NULL;
		gtk_widget_set_child_visible(child, shown);
	}
	g_list_free(visible);
	visible = NULL; /* now in the order of the windows, top first */
	for (GtkWidget *child = gtk_widget_get_last_child(pages); child; child = gtk_widget_get_prev_sibling(child))
		if (page_info(child) && gtk_widget_get_child_visible(child))
			visible = g_list_append(visible, child);
	self->top = visible ? visible->data : NULL;
	for (GtkWidget *child = gtk_widget_get_first_child(pages); child; child = gtk_widget_get_next_sibling(child)) {
		if (!page_info(child))
			continue;
		gtk_widget_set_can_target(child, child == self->top);
		gtk_widget_set_can_focus(child, child == self->top);
	}
	GtkWidget *dim_page = NULL;
	float dim = 0;
	for (GList *l = visible; l && !dim_page; l = l->next) {
		dim = J__Window__getDimBehind(env, page_info(l->data)->window);
		if ((*env)->ExceptionCheck(env)) {
			(*env)->ExceptionDescribe(env);
			(*env)->ExceptionClear(env);
			dim = 0;
		}
		if (dim > 0)
			dim_page = l->data;
	}
	pages_dim(self, dim_page, dim);
	g_list_free(visible);
}

GtkWidget *activity_pages_top(void)
{
	return pages ? ATL_PAGES(pages)->top : NULL;
}

/* On Android every activity has a window of its own, which keeps its focused view while another
 * activity is in front; a window that gets the focus back assigns no new focus and does not scroll.
 * Here all activities are pages of AtlPages, in one GtkWindow: GTK would move the focus to the widget
 * focused in the page before, or else to the first focusable one, and the viewports of the scroll views
 * would then scroll to it (e.g. back to the top of a page that the user had scrolled down). So
 * remember the focus of the page that is left, and only give it back, in place, when the page is
 * shown again; a page shown for the first time gets the first focusable widget. */
static void pages_show(JNIEnv *env, GtkWidget *page)
{
	GtkRoot *root = gtk_widget_get_root(pages);
	GtkWidget *old_page = ATL_PAGES(pages)->top;
	GtkWidget *focus = root ? gtk_root_get_focus(root) : NULL;
	gboolean had_focus = old_page && focus && gtk_widget_is_ancestor(focus, old_page);

	if (old_page && old_page != page) {
		GWeakRef *ref = g_new(GWeakRef, 1);
		g_weak_ref_init(ref, had_focus ? focus : NULL);
		g_object_set_data_full(G_OBJECT(old_page), "atl-last-focus", ref, weak_ref_free);
		if (had_focus)
			gtk_root_set_focus(root, NULL);
	}

	/* like WindowManager.addView() in ActivityThread.handleResumeActivity(): a new activity's window is added
	 * only now, so its views are attached to the window (onAttachedToWindow()) after onResume() */
	pages_update(env, page);

	if (!had_focus || old_page == page)
		return;
	GWeakRef *ref = g_object_get_data(G_OBJECT(page), "atl-last-focus");
	if (!ref) {
		gtk_widget_child_focus(page, GTK_DIR_TAB_FORWARD);
		return;
	}
	GtkWidget *last_focus = g_weak_ref_get(ref);
	if (last_focus) {
		if (gtk_widget_is_ancestor(last_focus, page))
			grab_focus_in_place(last_focus);
		g_object_unref(last_focus);
	}
}

/* Dialog.show(): the dialog's window (its decor view) is a page of AtlPages, like AOSP's window of a dialog, which
 * belongs to the window token of its activity and lies in its task above the activity's window: right above the
 * activity's page and the windows of its dialogs shown before, visible with the activity's page, laid out with
 * Window.layoutFloating() (its attributes: a BottomSheetDialog fills the window, an AlertDialog is wrapped and
 * centred). On top it gets the input, the keys and the focus, and its FLAG_DIM_BEHIND dims what is below it. */
void activity_pages_add_dialog(JNIEnv *env, jobject activity, GtkWidget *page, jobject window_jobj)
{
	if (!pages || gtk_widget_get_parent(page) == pages)
		return;
	PageInfo *info = g_new0(PageInfo, 1);
	info->window = (*env)->NewGlobalRef(env, window_jobj);
	info->floating = _GET_BOOL_FIELD(window_jobj, "isFloating");
	info->owner = get_decor_view(env, activity);
	g_object_set_data_full(G_OBJECT(page), "atl-page", info, page_info_free);
	gtk_widget_set_child_visible(page, FALSE);
	gtk_widget_insert_before(page, pages, NULL);
	/* a new window gets the focus: the first focusable view (gtk_window_present() of the former dialog window) */
	pages_show(env, page);
	GtkRoot *root = gtk_widget_get_root(pages);
	GtkWidget *focus = root ? gtk_root_get_focus(root) : NULL;
	if (ATL_PAGES(pages)->top == page && !(focus && gtk_widget_is_ancestor(focus, page)))
		gtk_widget_child_focus(page, GTK_DIR_TAB_FORWARD);
}

/* the dialog's window removed (dismiss(), hide()); the page below gets its focus back in place (pages_show()) */
void activity_pages_remove_dialog(JNIEnv *env, GtkWidget *page)
{
	if (!pages || gtk_widget_get_parent(page) != pages)
		return;
	GtkRoot *root = gtk_widget_get_root(pages);
	GtkWidget *focus = root ? gtk_root_get_focus(root) : NULL;
	gboolean had_focus = focus && gtk_widget_is_ancestor(focus, page);
	if (had_focus)
		gtk_root_set_focus(root, NULL);
	gtk_widget_unparent(page);
	g_object_set_data(G_OBJECT(page), "atl-page", NULL);
	pages_update(env, NULL);
	GtkWidget *top = ATL_PAGES(pages)->top;
	GWeakRef *ref = top ? g_object_get_data(G_OBJECT(top), "atl-last-focus") : NULL;
	GtkWidget *last_focus = had_focus && ref ? g_weak_ref_get(ref) : NULL;
	if (last_focus) {
		if (gtk_widget_is_ancestor(last_focus, top))
			grab_focus_in_place(last_focus);
		g_object_unref(last_focus);
	}
}

gboolean activity_pages_has(GtkWidget *page)
{
	return pages && gtk_widget_get_parent(page) == pages;
}

/* the window that gets the keys: the top page's, a dialog's or the shown activity's (a local reference) */
static jobject key_window_jobj(JNIEnv *env)
{
	GtkWidget *top = activity_pages_top();
	if (top && page_info(top)->owner)
		return (*env)->NewLocalRef(env, page_info(top)->window);
	return _GET_OBJ_FIELD(activity_current, "window", "Landroid/view/Window;");
}

static void activity_focus(JNIEnv *env, jobject activity)
{
	if (_GET_BOOL_FIELD(activity, "finishing"))
		return;
	/* an activity of another process that it started is still on top of it (in that process's window): it is
	 * shown, but stays paused until that one finishes (Activity.startInOtherProcess()) */
	if (_GET_INT_FIELD(activity, "coveringOtherProcesses") > 0) {
		pages_show(env, get_decor_view(env, activity));
		return;
	}

	/* like ActivityThread.handleSendResult(): the results of the activities that finished come before it
	 * is restarted or resumed */
	J__Activity__performDeliverResults(env, activity);
	if ((*env)->ExceptionCheck(env)) {
		(*env)->ExceptionDescribe(env);
		(*env)->ExceptionClear(env);
	}
	if (_GET_BOOL_FIELD(activity, "finishing"))
		return;

	if (!activity_get_bool(env, activity, "started")) { // (one that was only paused is just resumed)
		if (activity_get_bool(env, activity, "stopped"))
			J__Activity__performRestart(env, activity);
		else
			J__Activity__performStart(env, activity);
		if ((*env)->ExceptionCheck(env)) {
			(*env)->ExceptionDescribe(env);
			(*env)->ExceptionClear(env);
		}
		if (_GET_BOOL_FIELD(activity, "finishing"))
			return;
	}

	J__Activity__performResume(env, activity);
	if ((*env)->ExceptionCheck(env)) {
		(*env)->ExceptionDescribe(env);
		(*env)->ExceptionClear(env);
	}
	if (_GET_BOOL_FIELD(activity, "finishing"))
		return;

	/* like ActivityThread.handleResumeActivity(), the window is shown after onResume() and onPostResume(),
	 * unless the activity started another one meanwhile, which is now in front of it */
	if (!activity_backlog || !(*env)->IsSameObject(env, activity_backlog->data, activity))
		return;
	GtkWidget *decor_view = get_decor_view(env, activity);
	GtkWidget *old_page = ATL_PAGES(pages)->top;
	if (old_page && old_page != decor_view && transition_from) {
		/* the activity that opens or closes is translucent or floating: what is below it stays visible and
		 * does not animate, only that window does (see Activity.startWindowTransition()) */
		gboolean translucent = !activity_occludes(env, transition_opening ? activity : transition_from);
		jint duration = J__Activity__startWindowTransition(env, activity, transition_from, transition_opening, translucent,
		                                                   gtk_widget_get_width(pages), gtk_widget_get_height(pages));
		if ((*env)->ExceptionCheck(env)) {
			(*env)->ExceptionDescribe(env);
			(*env)->ExceptionClear(env);
			duration = 0;
		}
		/* opening: all that was visible goes below the new window; closing: the closed window over the revealed ones */
		if (duration > 0 && !(transition_opening && translucent))
			ghost_start(transition_opening ? pages : old_page, transition_opening);
	}
	transition_from = NULL;
	pages_show(env, decor_view);

	J__Activity__onTopResumedActivityChanged(env, activity, true);
	if ((*env)->ExceptionCheck(env)) {
		(*env)->ExceptionDescribe(env);
		(*env)->ExceptionClear(env);
	}

	activity_take_focus(env, activity);
}

static void activity_update_current(JNIEnv *env)
{
	jobject activity_new = activity_backlog ? g_list_first(activity_backlog)->data : NULL;

	if (activity_current != activity_new) {
		jobject activity_old = activity_current;
		if (activity_old)
			activity_pause(env, activity_old, false);
		activity_current = NULL;

		if (activity_new)
			activity_focus(env, activity_new);
		if (activity_old)
			stop_later(env, activity_old);
		if (activity_new && _GET_BOOL_FIELD(activity_new, "finishing"))
			return;

		activity_current = activity_new;
	}

	if (activity_current != NULL) {
		jclass current_activity_class = (*env)->GetObjectClass(env, activity_current);
		jmethodID current_activity_on_back_pressed_method_id = (*env)->GetMethodID(env, current_activity_class, "onBackPressed", "()V");
		if ((*env)->ExceptionCheck(env)) {
			(*env)->ExceptionDescribe(env);
			(*env)->ExceptionClear(env);
		}

		if (g_list_length(activity_backlog) > 1 || starter_below() || _CACHED_METHOD(Activity__onBackPressed) != current_activity_on_back_pressed_method_id) {
			back_button_set_sensitive(true);
		} else {
			back_button_set_sensitive(false);
		}
	}
}

/* The app's window was minimized or suspended (hidden, KWin: minimized), or came back: like leaving the app with
 * the Home button and returning to its task on Android. The shown activity is paused with the user leaving
 * (onUserLeaveHint()) and stopped, unless its params let it enter picture-in-picture by itself
 * (PictureInPictureParams.isAutoEnterEnabled(); TaskFragment.startPausing() with shouldAutoPip). When the
 * window comes back, the activity on top of the back stack is resumed. */
static gboolean window_hidden = FALSE;
/* The window hides because the user closed it (the task is removed, see activity_window_close_request()):
 * not the Home button, so no onUserLeaveHint() and no picture-in-picture, which would open a new window
 * (e.g. Firefox with a fullscreen video) for an app the user just closed */
static gboolean task_removing = FALSE;

static void window_set_hidden(gboolean hidden)
{
	JNIEnv *env = get_jni_env();
	if (hidden == window_hidden)
		return;
	window_hidden = hidden;
	if (hidden && activity_current) {
		jobject activity = activity_current;
		gboolean auto_pip = !task_removing && J__Activity__autoEnterPictureInPicture(env, activity);
		if ((*env)->ExceptionCheck(env)) {
			(*env)->ExceptionDescribe(env);
			(*env)->ExceptionClear(env);
			auto_pip = FALSE;
		}
		if (!auto_pip) {
			activity_pause(env, activity, !task_removing);
			activity_stop(env, activity, true);
		}
	} else if (!hidden) {
		if (activity_current && activity_current == (activity_backlog ? activity_backlog->data : NULL))
			activity_focus(env, activity_current);
		else
			activity_update_current(env);
	}
}

/* the window closed while a foreground service kept the app running (see activity_window_close_request()) */
static gboolean window_closed = FALSE;
static gboolean app_quitting = FALSE;
static int foreground_services = 0;

/* GTK applies a new toplevel state only when it paints the next frame (before-paint), and it does not paint
 * while it waits for the compositor's frame callback for the last one. A compositor does not send frame
 * callbacks to a window it does not show (xdg_toplevel "suspended"): minimized while a frame was on its way,
 * e.g. during a video, GTK never learns that it is hidden. So when the window has not painted for a while,
 * ATL asks for a frame; a window that cannot paint it within WINDOW_STALL_MS waits for the compositor and
 * counts as hidden, until it paints again. */
#define WINDOW_IDLE_MS  500
#define WINDOW_STALL_MS 1000
static gboolean window_stalled = FALSE;
static gboolean window_probing = FALSE;
static guint window_stall_check = 0;
static gint64 window_last_paint = 0;

static void update_window_hidden(GdkToplevel *toplevel)
{
	GdkToplevelState state = gdk_toplevel_get_state(toplevel);
	if (!window_closed)
		window_set_hidden(window_stalled || !!(state & (GDK_TOPLEVEL_STATE_MINIMIZED | GDK_TOPLEVEL_STATE_SUSPENDED)));
}

static void on_window_state_changed(GdkToplevel *toplevel, GParamSpec *pspec, gpointer user_data)
{
	update_window_hidden(toplevel);
}

/* low priority: a frame callback that is already there is handled first */
static gboolean check_window_stalled(gpointer user_data)
{
	GdkSurface *surface = gtk_native_get_surface(GTK_NATIVE(window));
	GdkFrameClock *clock = surface ? gdk_surface_get_frame_clock(surface) : NULL;

	window_stall_check = 0;
	if (!clock)
		return G_SOURCE_REMOVE;
	if (window_probing) {
		window_stalled = TRUE;
		update_window_hidden(GDK_TOPLEVEL(surface));
		return G_SOURCE_REMOVE;
	}
	gint64 idle_ms = (g_get_monotonic_time() - window_last_paint) / 1000;
	if (idle_ms < WINDOW_IDLE_MS) {
		window_stall_check = g_timeout_add_full(G_PRIORITY_LOW, WINDOW_IDLE_MS - idle_ms + 1, check_window_stalled, NULL, NULL);
		return G_SOURCE_REMOVE;
	}
	window_probing = TRUE;
	gdk_frame_clock_request_phase(clock, GDK_FRAME_CLOCK_PHASE_AFTER_PAINT);
	window_stall_check = g_timeout_add_full(G_PRIORITY_LOW, WINDOW_STALL_MS, check_window_stalled, NULL, NULL);
	return G_SOURCE_REMOVE;
}

static void on_frame_clock_after_paint(GdkFrameClock *clock, GdkSurface *surface)
{
	window_last_paint = g_get_monotonic_time();
	if (window_stalled) {
		window_stalled = FALSE;
		update_window_hidden(GDK_TOPLEVEL(surface));
	}
	if (window_probing) { // the window can paint: check again once it paints by itself
		window_probing = FALSE;
		g_clear_handle_id(&window_stall_check, g_source_remove);
	} else if (!window_stall_check) {
		window_stall_check = g_timeout_add_full(G_PRIORITY_LOW, WINDOW_IDLE_MS, check_window_stalled, NULL, NULL);
	}
}

/* The user closed the app's window. Like removing the task of an Android app whose foreground service runs on
 * (its process keeps running, e.g. for the music it plays, see Service.startForeground()), the window hides and
 * the task's activities are destroyed; the window comes back with activity_window_present() (MPRIS Raise), and
 * the app ends once no foreground service is left. */
gboolean activity_window_close_request(void)
{
	if (app_quitting || foreground_services <= 0)
		return FALSE;
	window_closed = TRUE;
	task_removing = TRUE;
	window_set_hidden(TRUE);
	task_removing = FALSE;
	gtk_widget_set_visible(GTK_WIDGET(window), FALSE);
	/* The user removed the task (ActivityTaskSupervisor.removeTask()): its activities finish and are destroyed
	 * (Task.removeActivities(); e.g. Firefox stops its media in onDestroy() when finishing), then
	 * cleanUpRemovedTask(): its started services get onTaskRemoved() with the task's base intent,
	 * android:stopWithTask services stop. Not when the last activity finished (Task.removeIfPossible() does
	 * not clean up services). The process stays while a foreground service runs. */
	if (activity_backlog) {
		JNIEnv *env = get_jni_env();
		for (GList *l = activity_backlog; l != NULL; l = l->next)
			_SET_BOOL_FIELD(l->data, "finishing", JNI_TRUE);
		activity_close_all();
		J__ATLLoadedApp__cleanUpServices(env);
		if ((*env)->ExceptionCheck(env)) {
			(*env)->ExceptionDescribe(env);
			(*env)->ExceptionClear(env);
		}
	}
	return TRUE;
}

void activity_window_present(void)
{
	gtk_window_present(window);
	if (window_closed) {
		window_closed = FALSE;
		window_set_hidden(FALSE);
		/* the task was removed with its activities (see activity_window_close_request()): like the app's
		 * launcher icon, this starts its main activity again */
		if (!activity_backlog) {
			JNIEnv *env = get_jni_env();
			jobject activity = J__Activity__createMainActivity(env, NULL, _INTPTR(window), NULL);
			if ((*env)->ExceptionCheck(env)) {
				(*env)->ExceptionDescribe(env);
				(*env)->ExceptionClear(env);
				activity = NULL;
			}
			if (activity)
				activity_start(env, activity);
		}
	}
}

void activity_app_quit(void)
{
	app_quitting = TRUE;
	gtk_window_close(window);
}

static void close_hidden_window(gpointer user_data)
{
	if (window_closed && foreground_services <= 0)
		gtk_window_close(window);
}

/* Service.startForeground()/stopForeground(): the number of foreground services of the app */
JNIEXPORT void JNICALL Java_android_app_Service_nativeSetForegroundServices(JNIEnv *env, jclass clazz, jint count)
{
	foreground_services = count;
	if (count <= 0 && window_closed)
		g_idle_add_once(close_hidden_window, NULL);
}

/* GTK drops the compositor's close request (GDK_DELETE) for the app's window while a modal dialog of
 * it holds the grab, e.g. the file chooser of ACTION_OPEN_DOCUMENT; only then the event is left
 * unhandled and reaches this handler. On Android, removing the task also removes the picker activity
 * on top, so the request closes the app's window all the same. */
static gboolean on_surface_event(GdkSurface *surface, GdkEvent *event, gpointer user_data)
{
	if (gdk_event_get_event_type(event) != GDK_DELETE)
		return FALSE;
	gtk_window_close(GTK_WINDOW(window));
	return TRUE;
}

void activity_window_ready(void)
{
	JNIEnv *env = get_jni_env();

	for (GList *l = activity_backlog; l != NULL; l = l->next)
		window_focus_changed(env, l->data, true);

	GdkSurface *surface = gtk_native_get_surface(GTK_NATIVE(window));
	if (surface && GDK_IS_TOPLEVEL(surface) && !g_object_get_data(G_OBJECT(surface), "atl-watches-state")) {
		g_signal_connect(surface, "notify::state", G_CALLBACK(on_window_state_changed), NULL);
		g_signal_connect(gdk_surface_get_frame_clock(surface), "after-paint", G_CALLBACK(on_frame_clock_after_paint), surface);
		g_signal_connect(surface, "event", G_CALLBACK(on_surface_event), NULL);
		g_object_set_data(G_OBJECT(surface), "atl-watches-state", GINT_TO_POINTER(1));
	}
}

void activity_ensure_configuration(void)
{
	JNIEnv *env = get_jni_env();
	if (!activity_current)
		return;
	J__Activity__ensureActivityConfiguration(env, activity_current);
	if ((*env)->ExceptionCheck(env)) {
		(*env)->ExceptionDescribe(env);
		(*env)->ExceptionClear(env);
	}
}

/* What Back does once the activity let it go back (Activity.onKeyUp()): the callbacks of the
 * OnBackInvokedDispatcher first, then onBackPressed() (on the root activity Activity's own moves the task
 * to the back, as on Android 12+) */
static void activity_back_invoked(void)
{
	JNIEnv *env = get_jni_env();

	bool handled = J__Activity__dispatchOnBackInvoked(env, activity_current);
	if ((*env)->ExceptionCheck(env)) {
		(*env)->ExceptionDescribe(env);
		(*env)->ExceptionClear(env);
	}
	if (handled)
		return;

	J__Activity__onBackPressed(env, activity_current);
	if ((*env)->ExceptionCheck(env)) {
		(*env)->ExceptionDescribe(env);
		(*env)->ExceptionClear(env);
	}
}

/* View.isInTouchMode() reads the focus visibility of its GTK root. */
JNIEXPORT void JNICALL Java_android_app_Activity_nativeSetInTouchMode(JNIEnv *env, jclass class, jboolean in_touch)
{
	if (!window)
		return;
	GtkWindow *target = g_object_get_data(G_OBJECT(window), "key-window");
	gtk_window_set_focus_visible(target ? target : window, !in_touch);
}

/* Activity.moveTaskToBack(): the app's window is minimized; the shown activity stops when the window is
 * hidden (window_set_hidden()) and resumes when the user brings the window back */
JNIEXPORT void JNICALL Java_android_app_Activity_nativeMoveTaskToFront(JNIEnv *env, jclass class)
{
	if (window != NULL)
		activity_window_present();
}

JNIEXPORT void JNICALL Java_android_app_Activity_nativeMoveTaskToBack(JNIEnv *env, jclass class)
{
	gtk_window_minimize(window);
}

JNIEXPORT void JNICALL Java_android_app_Activity_nativeBackInvoked(JNIEnv *env, jobject this)
{
	if (activity_current && (*env)->IsSameObject(env, this, activity_current))
		activity_back_invoked();
}

/* ---- keys at the app's window: the part of InputDispatcher and ViewRootImpl ----
 * GTK hands a key to the focused widget, the views get it on its way up (WrapperWidget.c). A key that no view
 * consumed reaches the window and goes to the shown activity's Window (Window.dispatchKeyEventFromNative():
 * DecorView, Window.Callback, PhoneWindow, fallback handler) with the repeat count, the long press flag of the
 * first repeat and the time of the down key, as InputDispatcher sends it. Like InputDispatcher, a down key that
 * nobody handled gets the fallback key of the key character map, which then gets the rest of the key with
 * FLAG_FALLBACK: AOSP's Generic.kcm has Ctrl+ESCAPE fall back to MENU (Alt/Meta+ESCAPE to HOME, which ATL
 * has not), and ATL adds the desktop's Escape as BACK, as its title bar promises (the back arrow, Esc and
 * the mouse's back button); a Compose popup that takes only BACK keeps Escape, its window stops it. */
#define ACTION_DOWN           0
#define ACTION_UP             1
#define FLAG_FROM_SYSTEM      0x8
#define FLAG_VIRTUAL_HARD_KEY 0x40
#define FLAG_LONG_PRESS       0x80
#define FLAG_FALLBACK         0x400
#define SOURCE_KEYBOARD       0x101
#define VIRTUAL_KEYBOARD      -1
#define KEYCODE_BACK          4
#define KEYCODE_MENU          82
#define KEYCODE_ESCAPE        111
#define META_ALT_ON           (1 << 1)
#define META_CTRL_ON          (1 << 12)
#define META_META_ON          (1 << 16)

#define SOURCE_MOUSE 0x2002
#define SOURCE_TOUCHSCREEN 0x1002

/* A floating window is touch-modal (no FLAG_NOT_TOUCH_MODAL): on AOSP it gets the touches outside of it as well,
 * with coordinates outside of its frame, which the windows behind it never see. Its decor view hands them to the
 * activity (Activity.dispatchTouchEvent()), whose onTouchEvent() finishes it if it closes on a touch outside
 * (Window.shouldCloseOnTouch(); windowCloseOnTouchOutside of the dialog themes). Here these are the presses and
 * releases on AtlPages next to the floating top page (the pages below take no input). */
static gboolean on_touch_outside(GtkEventControllerLegacy *controller, GdkEvent *event, gpointer user_data)
{
	GdkEventType type = gdk_event_get_event_type(event);
	int action;
	if (type == GDK_BUTTON_PRESS || type == GDK_TOUCH_BEGIN)
		action = ACTION_DOWN;
	else if (type == GDK_BUTTON_RELEASE || type == GDK_TOUCH_END)
		action = ACTION_UP;
	else
		return FALSE;
	GtkWidget *page = activity_pages_top();
	if (!page || !(page_info(page)->floating || page_info(page)->owner) || !WRAPPER_IS_WIDGET(page))
		return FALSE;
	GtkNative *native = gtk_widget_get_native(page);
	double x, y, nx, ny;
	if (!native || !gdk_event_get_position(event, &x, &y))
		return FALSE;
	gtk_native_get_surface_transform(native, &nx, &ny);
	graphene_point_t point;
	if (!gtk_widget_compute_point(GTK_WIDGET(native), page, &GRAPHENE_POINT_INIT(x - nx, y - ny), &point))
		return FALSE;
	if (point.x >= 0 && point.y >= 0 && point.x < gtk_widget_get_width(page) && point.y < gtk_widget_get_height(page))
		return FALSE;
	JNIEnv *env = get_jni_env();
	jobject decor = WRAPPER_WIDGET(page)->jobj;
	jobject motion_event = J_new__MotionEvent__single(env, type == GDK_TOUCH_BEGIN || type == GDK_TOUCH_END ? SOURCE_TOUCHSCREEN : SOURCE_MOUSE,
	                                                  action, (jlong)gdk_event_get_time(event), point.x, point.y, x - nx, y - ny);
	(*env)->CallBooleanMethod(env, decor, _METHOD(_CLASS(decor), "dispatchTouchEvent", "(Landroid/view/MotionEvent;)Z"), motion_event);
	if ((*env)->ExceptionCheck(env)) {
		(*env)->ExceptionDescribe(env);
		(*env)->ExceptionClear(env);
	}
	(*env)->DeleteLocalRef(env, motion_event);
	return TRUE;
}

static gboolean dispatch_window_key(JNIEnv *env, int action, int code, int repeat, int meta, int scancode, int flags, int unicode, jlong down_time)
{
	if (!activity_current)
		return FALSE;
	jobject window_jobj = key_window_jobj(env);
	jlong now = g_get_monotonic_time() / 1000;
	J__InputTrace__key(env, code, action);
	jobject event = J_new__KeyEvent__full(env, down_time ? down_time : now, now, action, code, repeat, meta,
	                                      VIRTUAL_KEYBOARD, scancode, flags, SOURCE_KEYBOARD);
	_SET_INT_FIELD(event, "unicodeValue", unicode);
	gboolean ret = J__Window__dispatchKeyEventFromNative(env, window_jobj, event);
	if ((*env)->ExceptionCheck(env)) {
		(*env)->ExceptionDescribe(env);
		(*env)->ExceptionClear(env);
		ret = FALSE;
	}
	(*env)->DeleteLocalRef(env, event);
	(*env)->DeleteLocalRef(env, window_jobj);
	return ret;
}

/* the key that is down: GDK key code, repeat count, down time, fallback key code (0: none) */
static guint key_down = 0;
static int key_repeat = 0;
static jlong key_down_time = 0;
static int key_fallback = 0;

static gboolean on_window_key_pressed(GtkEventControllerKey *controller, guint keyval, guint keycode, GdkModifierType state, gpointer user_data)
{
	JNIEnv *env = get_jni_env();
	int code = atl_android_key_code(controller, keyval, keycode);
	int meta = atl_android_meta_state(state);
	int unicode = atl_android_unicode_char(keyval);
	if (keycode == key_down) {
		key_repeat++;
	} else {
		key_down = keycode;
		key_repeat = 0;
		key_down_time = g_get_monotonic_time() / 1000;
		key_fallback = 0;
	}
	int flags = FLAG_FROM_SYSTEM | (key_repeat == 1 ? FLAG_LONG_PRESS : 0);
	if (key_fallback)
		return dispatch_window_key(env, ACTION_DOWN, key_fallback, key_repeat, meta, keycode - 8, flags | FLAG_FALLBACK, 0, key_down_time);
	gboolean handled = dispatch_window_key(env, ACTION_DOWN, code, key_repeat, meta, keycode - 8, flags, unicode, key_down_time);
	if (!handled && key_repeat == 0 && code == KEYCODE_ESCAPE && !(meta & (META_ALT_ON | META_META_ON))) {
		key_fallback = (meta & META_CTRL_ON) ? KEYCODE_MENU : KEYCODE_BACK;
		handled = dispatch_window_key(env, ACTION_DOWN, key_fallback, 0, meta, keycode - 8, flags | FLAG_FALLBACK, 0, key_down_time);
	}
	return handled;
}

static void on_window_key_released(GtkEventControllerKey *controller, guint keyval, guint keycode, GdkModifierType state, gpointer user_data)
{
	JNIEnv *env = get_jni_env();
	int meta = atl_android_meta_state(state);
	int fallback = keycode == key_down ? key_fallback : 0;
	jlong down_time = keycode == key_down ? key_down_time : 0;
	if (keycode == key_down)
		key_down = 0;
	if (fallback)
		dispatch_window_key(env, ACTION_UP, fallback, 0, meta, keycode - 8, FLAG_FROM_SYSTEM | FLAG_FALLBACK, 0, down_time);
	else
		dispatch_window_key(env, ACTION_UP, atl_android_key_code(controller, keyval, keycode), 0, meta, keycode - 8,
		                    FLAG_FROM_SYSTEM, atl_android_unicode_char(keyval), down_time);
}

void activity_window_add_key_controller(GtkWindow *window)
{
	GtkEventController *controller = gtk_event_controller_key_new();
	g_signal_connect(controller, "key-pressed", G_CALLBACK(on_window_key_pressed), NULL);
	g_signal_connect(controller, "key-released", G_CALLBACK(on_window_key_released), NULL);
	gtk_widget_add_controller(GTK_WIDGET(window), controller);
}

/* The back button of the title bar, the navigation bar and the mouse: like the back button of SystemUI's
 * navigation bar (KeyButtonView), a KEYCODE_BACK key from the system, down and up */
void current_activity_back_pressed(void)
{
	JNIEnv *env = get_jni_env();
	jlong now = g_get_monotonic_time() / 1000;
	dispatch_window_key(env, ACTION_DOWN, KEYCODE_BACK, 0, 0, 0, FLAG_FROM_SYSTEM | FLAG_VIRTUAL_HARD_KEY, 0, now);
	dispatch_window_key(env, ACTION_UP, KEYCODE_BACK, 0, 0, 0, FLAG_FROM_SYSTEM | FLAG_VIRTUAL_HARD_KEY, 0, now);
}

/* ---- keys of the input devices that ATL reads itself (com.android.server.input.InputReader: game controllers) ----
 * They take the way of a keyboard key (see above), as InputDispatcher sends the keys of all devices to the focused
 * window: the focused view, the wrappers above it that take keys (wrapper_widget_add_key_controller(): their views
 * have a dispatchKeyEvent() or onKeyDown() of their own), then the window, which is the shown activity's Window
 * (dispatchKeyEventFromNative()) or the dialog that has the keyboard focus (atl_window_set_key_window()). While
 * the app's window is not the active one, no window of the app has the focus and nothing gets the key. */
int activity_dispatch_device_key(JNIEnv *env, jobject event)
{
	if (!window || !activity_current)
		return -1;
	GtkWindow *target = g_object_get_data(G_OBJECT(window), "key-window");
	if (!target)
		target = window;
	if (!gtk_window_is_active(target))
		return -1;

	gboolean first = TRUE;
	for (GtkWidget *widget = gtk_root_get_focus(GTK_ROOT(target)); widget; widget = gtk_widget_get_parent(widget)) {
		if (!WRAPPER_IS_WIDGET(widget))
			continue;
		WrapperWidget *wrapper = WRAPPER_WIDGET(widget);
		gboolean takes_keys = first || (g_object_get_data(G_OBJECT(wrapper), "key-controller")
		                                && !g_object_get_data(G_OBJECT(wrapper), "key-focus-only"));
		first = FALSE;
		if (!takes_keys)
			continue;
		gboolean handled = J__View__dispatchKeyEvent(env, wrapper->jobj, event);
		if ((*env)->ExceptionCheck(env)) {
			(*env)->ExceptionDescribe(env);
			(*env)->ExceptionClear(env);
			handled = FALSE;
		}
		if (handled)
			return TRUE;
	}

	gboolean handled;
	if (target == window) {
		jobject window_jobj = key_window_jobj(env);
		handled = J__Window__dispatchKeyEventFromNative(env, window_jobj, event);
		(*env)->DeleteLocalRef(env, window_jobj);
	} else {
		jobject dialog = dialog_get_jobj(target);
		if (!dialog)
			return FALSE;
		handled = (*env)->CallBooleanMethod(env, dialog, _METHOD(_CLASS(dialog), "dispatchKeyEvent", "(Landroid/view/KeyEvent;)Z"), event);
		(*env)->DeleteLocalRef(env, dialog);
	}
	if ((*env)->ExceptionCheck(env)) {
		(*env)->ExceptionDescribe(env);
		(*env)->ExceptionClear(env);
		handled = FALSE;
	}
	return handled;
}

/* KEYCODE_HOME of those devices: AOSP's PhoneWindowManager keeps HOME from the apps and, on its up key, starts the
 * home screen (handleHomeButton(), launchHomeFromHotKey()): the shown activity is told the user leaves it
 * (onUserLeaveHint(), as when the home activity starts on a user action) and stops behind the home screen. ATL has
 * no home screen; for the app's window that is minimizing it (as moveTaskToBack()), which stops the shown activity
 * (window_set_hidden()). Only while a window of the app has the focus: HOME of another window is not the app's. */
void activity_go_home(JNIEnv *env)
{
	if (!window || !activity_current)
		return;
	GtkWindow *target = g_object_get_data(G_OBJECT(window), "key-window");
	if (!gtk_window_is_active(target ? target : window))
		return;
	J__Activity__performUserLeaving(env, activity_current);
	if ((*env)->ExceptionCheck(env)) {
		(*env)->ExceptionDescribe(env);
		(*env)->ExceptionClear(env);
	}
	gtk_window_minimize(window);
}

/* the generic motion events of those devices (joysticks): like ViewRootImpl, to the focused window's
 * DecorView through its Window.Callback (Activity.dispatchGenericMotionEvent()) */
int activity_dispatch_device_motion(JNIEnv *env, jobject event)
{
	if (!window || !activity_current)
		return -1;
	GtkWindow *target = g_object_get_data(G_OBJECT(window), "key-window");
	if (!target)
		target = window;
	if (!gtk_window_is_active(target))
		return -1;
	jobject callback;
	if (target == window) {
		jobject window_jobj = key_window_jobj(env);
		callback = (*env)->CallObjectMethod(env, window_jobj, _METHOD(_CLASS(window_jobj), "getCallback", "()Landroid/view/Window$Callback;"));
		(*env)->DeleteLocalRef(env, window_jobj);
	} else {
		callback = dialog_get_jobj(target);
	}
	if (!callback)
		return FALSE;
	gboolean handled = (*env)->CallBooleanMethod(env, callback, _METHOD(_CLASS(callback), "dispatchGenericMotionEvent", "(Landroid/view/MotionEvent;)Z"), event);
	if ((*env)->ExceptionCheck(env)) {
		(*env)->ExceptionDescribe(env);
		(*env)->ExceptionClear(env);
		handled = FALSE;
	}
	(*env)->DeleteLocalRef(env, callback);
	return handled;
}

int activity_count(void)
{
	return g_list_length(activity_backlog);
}

/* (with the one in the pinned task) */
JNIEXPORT jint JNICALL Java_android_app_Activity_nativeActivityCount(JNIEnv *env, jclass class)
{
	return activity_count() + (pinned_activity ? 1 : 0);
}

/* xdg-foreign: the handle of this process's window, under which the window of another process of the app
 * opens (ATLProcess.startActivity()). It is exported once, on the main thread, and the compositor answers
 * asynchronously; the call that starts the activity waits for it on another thread. */
static GMutex export_lock;
static GCond export_cond;
static gboolean export_pending = FALSE;
static char *exported_handle = NULL;

static void on_window_exported(GdkToplevel *toplevel, const char *handle, gpointer user_data)
{
	g_mutex_lock(&export_lock);
	g_free(exported_handle);
	exported_handle = g_strdup(handle);
	export_pending = FALSE;
	g_cond_broadcast(&export_cond);
	g_mutex_unlock(&export_lock);
}

JNIEXPORT void JNICALL Java_android_app_Activity_nativeExportWindow(JNIEnv *env, jclass class)
{
	GdkSurface *surface = gtk_native_get_surface(GTK_NATIVE(window));
	g_mutex_lock(&export_lock);
	if (!exported_handle && !export_pending && surface && GDK_IS_WAYLAND_TOPLEVEL(surface))
		export_pending = gdk_wayland_toplevel_export_handle(GDK_TOPLEVEL(surface), on_window_exported, NULL, NULL);
	g_mutex_unlock(&export_lock);
}

JNIEXPORT jstring JNICALL Java_android_app_Activity_nativeWaitWindowHandle(JNIEnv *env, jclass class, jint timeout_ms)
{
	gint64 end = g_get_monotonic_time() + timeout_ms * G_TIME_SPAN_MILLISECOND;
	g_mutex_lock(&export_lock);
	while (export_pending && g_cond_wait_until(&export_cond, &export_lock, end))
		;
	jstring handle = exported_handle ? _JSTRING(exported_handle) : NULL;
	g_mutex_unlock(&export_lock);
	return handle;
}

static gboolean window_ready_when_sized(gpointer user_data)
{
	if (gtk_widget_get_width(GTK_WIDGET(window)) == 0)
		return G_SOURCE_CONTINUE;
	activity_window_ready();
	return G_SOURCE_REMOVE;
}

/* an activity that another process of the app started comes up in this process's window: in the main process
 * the window comes forward; in another process its window opens, transient for and modal to the window of
 * the starter (parent_handle), like the activity on top of the starter's in its task on Android */
static char *starter_handle = NULL;
static char *child_app_id = NULL;

/* the window of another process (starter_below()): shown transient for the starter's window */
static void child_window_show(void)
{
	GdkSurface *surface = gtk_native_get_surface(GTK_NATIVE(window));
	if (!gtk_widget_get_visible(GTK_WIDGET(window)) && starter_handle && GDK_IS_WAYLAND_TOPLEVEL(surface))
		gdk_wayland_toplevel_set_transient_for_exported(GDK_TOPLEVEL(surface), starter_handle);
	gtk_window_present(window);
	/* like main.c, the package name as application ID for the window's icon (GTK sets its own when it maps) */
	if (child_app_id && GDK_IS_WAYLAND_TOPLEVEL(surface))
		gdk_wayland_toplevel_set_application_id(GDK_TOPLEVEL(surface), child_app_id);
}

JNIEXPORT void JNICALL Java_android_app_Activity_nativeShowWindowFor(JNIEnv *env, jclass class, jstring parent_handle, jstring app_id)
{
	if (!starter_below()) {
		activity_window_present();
		return;
	}
	if (!gtk_widget_get_realized(GTK_WIDGET(window))) {
		gtk_window_set_modal(window, TRUE);
		gtk_widget_realize(GTK_WIDGET(window));
		update_config_for_window(window);
		g_timeout_add(10, window_ready_when_sized, NULL);
	}
	if (!gtk_widget_get_visible(GTK_WIDGET(window))) {
		g_free(starter_handle);
		starter_handle = parent_handle ? g_strdup(_CSTRING(parent_handle)) : NULL;
	}
	if (!child_app_id)
		child_app_id = g_strdup(_CSTRING(app_id));
	child_window_show();
}

static char *java_string(JNIEnv *env, jobject object)
{
	if (!object)
		return NULL;
	jmethodID to_string = (*env)->GetMethodID(env, _CLASS(object), "toString", "()Ljava/lang/String;");
	jstring string = (*env)->CallObjectMethod(env, object, to_string);
	if ((*env)->ExceptionCheck(env)) {
		(*env)->ExceptionDescribe(env);
		(*env)->ExceptionClear(env);
		return NULL;
	}
	if (!string)
		return NULL;
	const char *chars = (*env)->GetStringUTFChars(env, string, NULL);
	char *copy = g_strdup(chars);
	(*env)->ReleaseStringUTFChars(env, string, chars);
	(*env)->DeleteLocalRef(env, string);
	return copy;
}

/* the title of the activity at index (0 is the shown one), else the simple name of its class */
char *activity_title(int index)
{
	JNIEnv *env = get_jni_env();
	jobject activity = g_list_nth_data(activity_backlog, index);
	if (!activity)
		return NULL;
	jmethodID get_title = (*env)->GetMethodID(env, _CLASS(activity), "getTitle", "()Ljava/lang/CharSequence;");
	jobject title_object = (*env)->CallObjectMethod(env, activity, get_title);
	if ((*env)->ExceptionCheck(env)) {
		(*env)->ExceptionDescribe(env);
		(*env)->ExceptionClear(env);
		title_object = NULL;
	}
	char *title = java_string(env, title_object);
	if (title_object)
		(*env)->DeleteLocalRef(env, title_object);
	if (title && *title)
		return title;
	g_free(title);
	return activity_class_name(index);
}

/* the simple name of the class of the activity at index (0 is the shown one) */
char *activity_class_name(int index)
{
	JNIEnv *env = get_jni_env();
	jobject activity = g_list_nth_data(activity_backlog, index);
	if (!activity)
		return NULL;
	jclass class_class = (*env)->FindClass(env, "java/lang/Class");
	jmethodID simple_name = (*env)->GetMethodID(env, class_class, "getSimpleName", "()Ljava/lang/String;");
	jobject name = (*env)->CallObjectMethod(env, _CLASS(activity), simple_name);
	if ((*env)->ExceptionCheck(env)) {
		(*env)->ExceptionDescribe(env);
		(*env)->ExceptionClear(env);
		return NULL;
	}
	char *class_name = java_string(env, name);
	(*env)->DeleteLocalRef(env, name);
	return class_name;
}

/* whether the back stack holds the same activity at index and at other */
gboolean activity_same(int index, int other)
{
	JNIEnv *env = get_jni_env();
	jobject a = g_list_nth_data(activity_backlog, index);
	jobject b = g_list_nth_data(activity_backlog, other);
	return a && b && (*env)->IsSameObject(env, a, b);
}

/* the activity at index comes to the front, the others stay below it in their order (like
 * FLAG_ACTIVITY_REORDER_TO_FRONT): the shown one is paused and stopped, the chosen one restarted and resumed */
void activity_bring_to_front(int index)
{
	JNIEnv *env = get_jni_env();
	GList *l = g_list_nth(activity_backlog, index);
	if (!l || l == activity_backlog)
		return;
	activity_backlog = g_list_remove_link(activity_backlog, l);
	activity_backlog = g_list_concat(l, activity_backlog);
	transition_from = activity_current;
	transition_opening = TRUE;
	activity_update_current(env);
	transition_from = NULL;
}

void activity_go_to_start(void)
{
	JNIEnv *env = get_jni_env();
	if (!activity_current)
		return;
	J__Activity__navigateToStart(env, activity_current);
	if ((*env)->ExceptionCheck(env)) {
		(*env)->ExceptionDescribe(env);
		(*env)->ExceptionClear(env);
	}
}

/* ---- picture-in-picture: the pinned task of ActivityTaskManagerService ----
 *
 * Activity.enterPictureInPictureMode() moves the activity out of the back stack into a pinned task, which is a
 * small undecorated window of its own here (AOSP: a floating window above all others, which a Wayland client
 * cannot ask for; xdg-toplevel has no "keep above"). Its size is the default size of AOSP's WM Shell
 * (PipSizeSpecHandler.SizeSpecDefaultImpl.getDefaultSize()) for the aspect ratio of the params; the activity
 * below comes back in the app's window. Like AOSP's PiP menu (PipMenuView), the pinned window takes all
 * pointer input itself: a click shows the menu with the actions of the params (RemoteAction, sent with their
 * PendingIntent), expand and close, a drag moves the window. Expand (also Escape, the back button of a mouse
 * and the back key: they go back to the app) returns the activity to the top of the back stack, close
 * (also the window's close request) finishes it, as the dismissed pinned task finishes its activity. */
static GtkWidget *pinned_window;
static GtkWidget *pinned_menu;
static int pinned_width, pinned_height;

/* PipSizeSpecHandler.SizeSpecDefaultImpl.getDefaultSize() with the values of AOSP's config.xml (WM Shell):
 * config_pictureInPictureDefaultSizePercent 0.23, config_pictureInPictureAspectRatioLimitForMinSize 1.777778
 * and default_minimal_size_pip_resizable_task 108dp (a dp is a GTK pixel in ATL) */
static void pinned_task_default_size(float aspect_ratio, int *width, int *height)
{
	const float default_size_percent = 0.23f;
	const float max_aspect_ratio_for_min_size = 1.777778f;
	const float min_aspect_ratio_for_min_size = 1.f / max_aspect_ratio_for_min_size;
	const int min_edge_size = 108;
	GdkRectangle display = {0, 0, 1280, 800};
	GdkSurface *surface = gtk_native_get_surface(GTK_NATIVE(window));
	GdkMonitor *monitor = surface ? gdk_display_get_monitor_at_surface(gdk_surface_get_display(surface), surface) : NULL;
	if (monitor)
		gdk_monitor_get_geometry(monitor, &display);
	const int smallest_display_size = MIN(display.width, display.height);
	const int min_size = (int)MAX(min_edge_size, smallest_display_size * default_size_percent);
	if (aspect_ratio <= min_aspect_ratio_for_min_size || aspect_ratio > max_aspect_ratio_for_min_size) {
		// Beyond these points, we can just use the min size as the shorter edge
		if (aspect_ratio <= 1) {
			*width = min_size;
			*height = lroundf(*width / aspect_ratio);
		} else {
			*height = min_size;
			*width = lroundf(*height * aspect_ratio);
		}
	} else {
		// Within these points, ensure that the bounds fit within the radius of the limits at the points
		const float width_at_max_aspect_ratio_for_min_size = max_aspect_ratio_for_min_size * min_size;
		const float radius = hypotf(width_at_max_aspect_ratio_for_min_size, min_size);
		*height = (int)lround(sqrt((radius * radius) / (aspect_ratio * aspect_ratio + 1)));
		*width = lroundf(*height * aspect_ratio);
	}
}

/* the activity leaves the pinned task: its page (returned with a reference) leaves the pinned window, which goes away */
static jobject pinned_task_take(GtkWidget **page_out)
{
	jobject activity = pinned_activity;
	pinned_activity = NULL;
	GtkWidget *overlay = gtk_window_get_child(GTK_WINDOW(pinned_window));
	GtkWidget *page = g_object_ref(gtk_overlay_get_child(GTK_OVERLAY(overlay)));
	gtk_overlay_set_child(GTK_OVERLAY(overlay), NULL);
	gtk_widget_set_can_target(page, TRUE);
	gtk_window_destroy(GTK_WINDOW(pinned_window));
	pinned_window = NULL;
	pinned_menu = NULL;
	pinned_width = pinned_height = 0;
	*page_out = page;
	return activity;
}

static void pinned_task_changed(JNIEnv *env, jobject activity, int width, int height)
{
	J__Activity__pinnedTaskChanged(env, activity, width, height);
	if ((*env)->ExceptionCheck(env)) {
		(*env)->ExceptionDescribe(env);
		(*env)->ExceptionClear(env);
	}
}

/* PipTaskOrganizer.exitPip(): back to the top of the back stack, in the app's window */
static void pinned_task_expand(void)
{
	JNIEnv *env = get_jni_env();
	if (!pinned_activity)
		return;
	GtkWidget *page;
	jobject activity = pinned_task_take(&page);
	pages_add(env, activity, page);
	g_object_unref(page);
	pinned_task_changed(env, activity, 0, 0);
	activity_backlog = g_list_prepend(activity_backlog, activity);
	if (starter_below()) { // the window of another process comes back over the starter's
		J__Activity__coversStarter(env, activity, true);
		if ((*env)->ExceptionCheck(env)) {
			(*env)->ExceptionDescribe(env);
			(*env)->ExceptionClear(env);
		}
		child_window_show();
	} else {
		activity_window_present();
	}
	activity_update_current(env);
}

/* the activity of the pinned task finished: it is stopped and destroyed with the pinned window */
static void pinned_task_finish(JNIEnv *env)
{
	GtkWidget *page;
	jobject activity = pinned_task_take(&page);
	activity_close(env, activity);
	g_object_unref(page);
	_UNREF(activity);
}

/* PipTaskOrganizer.removePip(): the activity leaves picture-in-picture, then the removed pinned task
 * finishes it (it is stopped and destroyed, see pinned_task_finish()) */
static void pinned_task_dismiss(void)
{
	JNIEnv *env = get_jni_env();
	if (!pinned_activity)
		return;
	jobject activity = (*env)->NewLocalRef(env, pinned_activity);
	pinned_task_changed(env, activity, 0, 0);
	J__Activity__finish(env, activity);
	if ((*env)->ExceptionCheck(env)) {
		(*env)->ExceptionDescribe(env);
		(*env)->ExceptionClear(env);
	}
	(*env)->DeleteLocalRef(env, activity);
}

static gboolean on_pinned_close_request(GtkWindow *self, gpointer user_data)
{
	pinned_task_dismiss();
	return TRUE;
}

static gboolean on_pinned_key_released(GtkEventControllerKey *controller, guint keyval, guint keycode, GdkModifierType state, gpointer user_data)
{
	if (keyval == GDK_KEY_Escape || keyval == GDK_KEY_Back)
		g_idle_add_once((GSourceOnceFunc)pinned_task_expand, NULL);
	return FALSE;
}

static void on_pinned_mouse_back(gpointer user_data)
{
	g_idle_add_once((GSourceOnceFunc)pinned_task_expand, NULL);
}

static void on_pinned_action_clicked(GtkButton *button, gpointer user_data)
{
	JNIEnv *env = get_jni_env();
	if (!pinned_activity)
		return;
	J__Activity__performPictureInPictureAction(env, pinned_activity, GPOINTER_TO_INT(user_data));
	if ((*env)->ExceptionCheck(env)) {
		(*env)->ExceptionDescribe(env);
		(*env)->ExceptionClear(env);
	}
}

/* PipMenuView.updateActionViews(): a button for each action of the params, then expand and close */
static void pinned_menu_update(JNIEnv *env)
{
	GtkWidget *child;
	while ((child = gtk_widget_get_first_child(pinned_menu)))
		gtk_box_remove(GTK_BOX(pinned_menu), child);
	jobjectArray titles = J__Activity__getPictureInPictureActionTitles(env, pinned_activity);
	jlongArray icons = J__Activity__getPictureInPictureActionIcons(env, pinned_activity);
	jbooleanArray enabled = J__Activity__getPictureInPictureActionsEnabled(env, pinned_activity);
	if ((*env)->ExceptionCheck(env)) {
		(*env)->ExceptionDescribe(env);
		(*env)->ExceptionClear(env);
		return;
	}
	jsize count = titles ? (*env)->GetArrayLength(env, titles) : 0;
	jlong *icon_ptrs = count ? (*env)->GetLongArrayElements(env, icons, NULL) : NULL;
	jboolean *enabled_flags = count ? (*env)->GetBooleanArrayElements(env, enabled, NULL) : NULL;
	for (jsize i = 0; i < count; i++) {
		jstring title_jstr = (*env)->GetObjectArrayElement(env, titles, i);
		const char *title = title_jstr ? (*env)->GetStringUTFChars(env, title_jstr, NULL) : NULL;
		GtkWidget *button = gtk_button_new();
		if (icon_ptrs[i]) {
			GtkWidget *image = gtk_image_new_from_paintable(GDK_PAINTABLE(_PTR(icon_ptrs[i])));
			gtk_image_set_pixel_size(GTK_IMAGE(image), 20); // pip_action_inner_size
			gtk_button_set_child(GTK_BUTTON(button), image);
		} else if (title) {
			gtk_button_set_label(GTK_BUTTON(button), title);
		}
		if (title) {
			gtk_widget_set_tooltip_text(button, title);
			(*env)->ReleaseStringUTFChars(env, title_jstr, title);
		}
		gtk_widget_set_sensitive(button, enabled_flags[i]);
		gtk_widget_set_hexpand(button, TRUE);
		g_signal_connect(button, "clicked", G_CALLBACK(on_pinned_action_clicked), GINT_TO_POINTER(i));
		gtk_box_append(GTK_BOX(pinned_menu), button);
		if (title_jstr)
			(*env)->DeleteLocalRef(env, title_jstr);
	}
	if (icon_ptrs)
		(*env)->ReleaseLongArrayElements(env, icons, icon_ptrs, JNI_ABORT);
	if (enabled_flags)
		(*env)->ReleaseBooleanArrayElements(env, enabled, enabled_flags, JNI_ABORT);
	GtkWidget *expand = gtk_button_new_from_icon_name("window-maximize-symbolic");
	char *text = atl_framework_string(env, pinned_activity, "expand_button_content_description_collapsed");
	gtk_widget_set_tooltip_text(expand, text);
	g_free(text);
	gtk_widget_set_hexpand(expand, TRUE);
	g_signal_connect_swapped(expand, "clicked", G_CALLBACK(on_pinned_mouse_back), NULL);
	gtk_box_append(GTK_BOX(pinned_menu), expand);
	GtkWidget *close = gtk_button_new_from_icon_name("window-close-symbolic");
	text = atl_framework_string(env, pinned_activity, "close_button_text");
	gtk_widget_set_tooltip_text(close, text);
	g_free(text);
	g_signal_connect_swapped(close, "clicked", G_CALLBACK(pinned_task_dismiss), NULL);
	gtk_box_append(GTK_BOX(pinned_menu), close);
}

/* a click shows or hides the menu (PipTouchHandler: a tap shows it), a drag moves the window */
static void on_pinned_pressed(GtkGestureClick *gesture, int n_press, double x, double y, gpointer user_data)
{
	gtk_widget_set_visible(pinned_menu, !gtk_widget_get_visible(pinned_menu));
}

/* a drag beyond the drag threshold moves the window (the compositor moves it), a click shows the menu */
static void on_pinned_drag_update(GtkGestureDrag *gesture, double offset_x, double offset_y, gpointer user_data)
{
	double x, y;
	if (!gtk_drag_check_threshold(pinned_window, 0, 0, (int)offset_x, (int)offset_y))
		return;
	GdkSurface *surface = gtk_native_get_surface(GTK_NATIVE(pinned_window));
	GdkEvent *event = gtk_event_controller_get_current_event(GTK_EVENT_CONTROLLER(gesture));
	if (!surface || !event || !GDK_IS_TOPLEVEL(surface) || !gtk_gesture_drag_get_start_point(gesture, &x, &y))
		return;
	gtk_gesture_set_state(GTK_GESTURE(gesture), GTK_EVENT_SEQUENCE_CLAIMED);
	gdk_toplevel_begin_move(GDK_TOPLEVEL(surface), gdk_event_get_device(event),
	                        gtk_gesture_single_get_current_button(GTK_GESTURE_SINGLE(gesture)), x + offset_x, y + offset_y,
	                        gdk_event_get_time(event));
	gtk_event_controller_reset(GTK_EVENT_CONTROLLER(gesture));
}

static void pinned_window_new(JNIEnv *env, GtkWidget *page)
{
	pinned_window = gtk_window_new();
	gtk_window_set_application(GTK_WINDOW(pinned_window), gtk_window_get_application(window));
	gtk_window_set_title(GTK_WINDOW(pinned_window), gtk_window_get_title(window));
	gtk_window_set_decorated(GTK_WINDOW(pinned_window), FALSE);
	gtk_window_set_default_size(GTK_WINDOW(pinned_window), pinned_width, pinned_height);
	g_signal_connect(pinned_window, "close-request", G_CALLBACK(on_pinned_close_request), NULL);
	atl_window_android_mouse_back(GTK_WINDOW(pinned_window), G_CALLBACK(on_pinned_mouse_back), NULL);
	GtkEventController *keys = gtk_event_controller_key_new();
	g_signal_connect(keys, "key-released", G_CALLBACK(on_pinned_key_released), NULL);
	gtk_widget_add_controller(pinned_window, keys);

	GtkWidget *overlay = gtk_overlay_new();
	/* the app gets no input in the pinned task, the menu takes it */
	gtk_widget_set_can_target(page, FALSE);
	gtk_overlay_set_child(GTK_OVERLAY(overlay), page);
	GtkGesture *click = gtk_gesture_click_new();
	g_signal_connect(click, "released", G_CALLBACK(on_pinned_pressed), NULL);
	gtk_widget_add_controller(overlay, GTK_EVENT_CONTROLLER(click));
	GtkGesture *drag = gtk_gesture_drag_new();
	g_signal_connect(drag, "drag-update", G_CALLBACK(on_pinned_drag_update), NULL);
	gtk_widget_add_controller(overlay, GTK_EVENT_CONTROLLER(drag));
	/* like PipMenuView: a dark scrim over the video (pip_menu_background 54 % black) with white icons */
	static gboolean css_added = FALSE;
	if (!css_added) {
		GtkCssProvider *css = gtk_css_provider_new();
		gtk_css_provider_load_from_string(css, ".atl-pip-menu { background: rgba(0, 0, 0, 0.54); padding: 4px; }"
		                                       ".atl-pip-menu button { background: none; border: none; box-shadow: none;"
		                                       " color: white; min-width: 40px; min-height: 40px; }"
		                                       ".atl-pip-menu button:hover { background: rgba(255, 255, 255, 0.12); }");
		gtk_style_context_add_provider_for_display(gtk_widget_get_display(pinned_window), GTK_STYLE_PROVIDER(css), GTK_STYLE_PROVIDER_PRIORITY_APPLICATION);
		g_object_unref(css);
		css_added = TRUE;
	}
	pinned_menu = gtk_box_new(GTK_ORIENTATION_HORIZONTAL, 0);
	gtk_widget_add_css_class(pinned_menu, "atl-pip-menu");
	gtk_widget_set_halign(pinned_menu, GTK_ALIGN_FILL);
	gtk_widget_set_valign(pinned_menu, GTK_ALIGN_END);
	gtk_widget_set_visible(pinned_menu, FALSE);
	gtk_overlay_add_overlay(GTK_OVERLAY(overlay), pinned_menu);
	gtk_window_set_child(GTK_WINDOW(pinned_window), overlay);
	pinned_menu_update(env);
	gtk_window_present(GTK_WINDOW(pinned_window));
}

/* the transition into the pinned task, after enterPictureInPictureMode() returned (as from the system server) */
static void pinned_task_entered(gpointer user_data)
{
	JNIEnv *env = get_jni_env();
	if (!pinned_activity)
		return;
	pinned_task_changed(env, pinned_activity, pinned_width, pinned_height);
	/* in the window of another process, the pinned activity was the only one: like its task on Android, which
	 * leaves only the pinned task, the window goes and the starter's activity below it is resumed */
	if (starter_below() && !activity_backlog) {
		gtk_widget_set_visible(GTK_WIDGET(window), FALSE);
		J__Activity__coversStarter(env, pinned_activity, false);
		if ((*env)->ExceptionCheck(env)) {
			(*env)->ExceptionDescribe(env);
			(*env)->ExceptionClear(env);
		}
		return;
	}
	if (!window_hidden) {
		activity_update_current(env);
	} else if (activity_current && (*env)->IsSameObject(env, activity_current, pinned_activity)) {
		/* entered by itself when the user left the app: the app's window stays hidden, the pinned activity is paused */
		activity_pause(env, activity_current, false);
		activity_current = NULL;
	}
}

JNIEXPORT jboolean JNICALL Java_android_app_Activity_nativeEnterPictureInPicture(JNIEnv *env, jobject this, jfloat aspect_ratio)
{
	if (pinned_activity && (*env)->IsSameObject(env, this, pinned_activity))
		return JNI_TRUE;
	GList *l;
	for (l = activity_backlog; l != NULL; l = l->next)
		if ((*env)->IsSameObject(env, this, l->data))
			break;
	if (!l)
		return JNI_FALSE;
	/* there is one pinned task: the activity that was in it before is removed with it */
	if (pinned_activity)
		pinned_task_dismiss();
	pinned_activity = l->data;
	activity_backlog = g_list_delete_link(activity_backlog, l);
	GtkWidget *page = get_decor_view(env, this);
	g_object_ref(page);
	gtk_widget_unparent(page);
	pages_update(env, NULL);
	pinned_task_default_size(aspect_ratio, &pinned_width, &pinned_height);
	pinned_window_new(env, page);
	g_object_unref(page);
	g_idle_add_once(pinned_task_entered, NULL);
	return JNI_TRUE;
}

/* setPictureInPictureParams() while pinned: new size and actions */
JNIEXPORT void JNICALL Java_android_app_Activity_nativeUpdatePictureInPicture(JNIEnv *env, jobject this, jfloat aspect_ratio)
{
	if (!pinned_activity || !(*env)->IsSameObject(env, this, pinned_activity))
		return;
	pinned_menu_update(env);
	int width, height;
	pinned_task_default_size(aspect_ratio, &width, &height);
	if (width == pinned_width && height == pinned_height)
		return;
	pinned_width = width;
	pinned_height = height;
	gtk_window_set_default_size(GTK_WINDOW(pinned_window), width, height);
	pinned_task_changed(env, this, width, height);
}

void activity_close_all(void)
{
	GList *activities, *l;
	JNIEnv *env = get_jni_env();
	// local backup of the backlog
	activities = activity_backlog;
	// deactivate all activities
	activity_backlog = NULL;
	if (activity_current) {
		activity_pause(env, activity_current, false);
		activity_current = NULL;
	}
	if (pinned_activity)
		pinned_task_finish(env);
	// destroy all activities
	for (l = activities; l != NULL; l = l->next) {
		activity_close(env, l->data);
		_UNREF(l->data);
	}
	g_list_free(activities);
}

static gboolean delayed_close_window(gpointer window)
{
	if (activity_backlog == NULL && GTK_IS_WINDOW(window))
		gtk_window_close(GTK_WINDOW(window));
	return G_SOURCE_REMOVE;
}

#define FLAG_ACTIVITY_NO_USER_ACTION 0x00040000

static bool is_user_leaving(JNIEnv *env, jobject intent)
{
	return !intent || !((*env)->CallIntMethod(env, intent, _METHOD(_CLASS(intent), "getFlags", "()I")) & FLAG_ACTIVITY_NO_USER_ACTION);
}

void activity_start(JNIEnv *env, jobject activity_object)
{
	jobject activity_old = activity_current;
	transition_from = activity_current;
	transition_opening = TRUE;
	if (activity_old) { // (unless it was paused before the new activity was created)
		jobject intent = _GET_OBJ_FIELD(activity_object, "intent", "Landroid/content/Intent;");
		activity_pause(env, activity_old, is_user_leaving(env, intent));
		stop_later(env, activity_old);
	}
	activity_current = NULL;
	/* -- run the activity's onCreate -- */
	J__Activity__performCreate(env, activity_object, NULL);
	if ((*env)->ExceptionCheck(env)) {
		(*env)->ExceptionDescribe(env);
		(*env)->ExceptionClear(env);
	}

	if (_GET_BOOL_FIELD(activity_object, "finishing")) { // finish() was called before the activity was created
		transition_from = NULL;
		return;
	}

	activity_backlog = g_list_prepend(activity_backlog, _REF(activity_object));
	/* the decor view is added to AtlPages when the activity is shown (pages_show()) */
	activity_update_current(env);
	transition_from = NULL;
}

JNIEXPORT void JNICALL Java_android_app_Activity_nativeFinish(JNIEnv *env, jobject this, jlong window)
{
	GList *l;
	jobject removed_activity = NULL;
	if (pinned_activity && (*env)->IsSameObject(env, this, pinned_activity)) {
		pinned_task_finish(env);
		/* the last activity of the window of another process: see app_exit() */
		if (starter_below() && !activity_backlog && window)
			g_idle_add(delayed_close_window, _PTR(window));
		return;
	}
	for (l = activity_backlog; l != NULL; l = l->next) {
		if ((*env)->IsSameObject(env, this, l->data)) {
			removed_activity = l->data;
			activity_backlog = g_list_delete_link(activity_backlog, l);
			break;
		}
	}
	transition_from = removed_activity;
	transition_opening = FALSE;
	activity_update_current(env);
	transition_from = NULL;
	if (removed_activity) {
		activity_close(env, removed_activity);
		_UNREF(removed_activity);
	}
	if (activity_backlog == NULL && window)
		g_idle_add(delayed_close_window, _PTR(window));
}

JNIEXPORT void JNICALL Java_android_app_Activity_nativeStartActivity(JNIEnv *env, jclass class, jobject activity)
{
	activity_start(env, activity);
}

/* like AOSP, the activity that is left is paused before the next one is created */
JNIEXPORT void JNICALL Java_android_app_Activity_nativePauseCurrentActivity(JNIEnv *env, jclass class, jobject intent)
{
	if (activity_current)
		activity_pause(env, activity_current, is_user_leaving(env, intent));
}

/* like nativePauseCurrentActivity(), and returns the paused activity */
JNIEXPORT jobject JNICALL Java_android_app_Activity_nativeCoverCurrentActivity(JNIEnv *env, jclass class, jobject intent)
{
	Java_android_app_Activity_nativePauseCurrentActivity(env, class, intent);
	return activity_current;
}

/* the next activity could not be created: the one that was paused for it comes back */
JNIEXPORT void JNICALL Java_android_app_Activity_nativeResumeCurrentActivity(JNIEnv *env, jclass class)
{
	if (activity_current && _GET_BOOL_FIELD(activity_current, "paused"))
		activity_focus(env, activity_current);
}

/* Activity.recreate(): the new instance takes the place of this one in the back stack and is
 * created from the state this one saved after being stopped, and gets what it retained with
 * retainNonConfigurationInstances() (AndroidX keeps its ViewModels there). The start follows when it
 * is focused, then onRestoreInstanceState() and onPostCreate() (see Activity.performStart()). */
JNIEXPORT void JNICALL Java_android_app_Activity_nativeRecreate(JNIEnv *env, jobject this)
{
	GList *l;
	for (l = activity_backlog; l != NULL; l = l->next) {
		if ((*env)->IsSameObject(env, this, l->data))
			break;
	}
	if (!l || _GET_BOOL_FIELD(this, "finishing"))
		return;
	jobject old_activity = l->data;

	if (activity_current && (*env)->IsSameObject(env, activity_current, old_activity)) {
		activity_pause(env, activity_current, false);
		activity_current = NULL;
	}
	activity_stop(env, old_activity, true);

	jobject saved_state = (*env)->GetObjectField(env, old_activity, _FIELD_ID(_CACHED_CLASS(Activity), "savedState", "Landroid/os/Bundle;"));
	jobject retained = J__Activity__retainNonConfigurationInstances(env, old_activity);
	if ((*env)->ExceptionCheck(env)) {
		(*env)->ExceptionDescribe(env);
		(*env)->ExceptionClear(env);
		retained = NULL;
	}
	/* as on AOSP, the old instance is destroyed before the new one is created: apps that keep their
	 * pages outside the activity (JW Library) tear them down in onDestroy() and set them up again in
	 * onCreate() */
	activity_close(env, old_activity);

	jobject activity = J__Activity__createRelaunched(env, old_activity, retained);
	if ((*env)->ExceptionCheck(env)) {
		(*env)->ExceptionDescribe(env);
		(*env)->ExceptionClear(env);
		activity = NULL;
	}
	if (!activity) {
		activity_backlog = g_list_delete_link(activity_backlog, l);
		_UNREF(old_activity);
		activity_update_current(env);
		return;
	}

	J__Activity__performCreate(env, activity, saved_state);
	if ((*env)->ExceptionCheck(env)) {
		(*env)->ExceptionDescribe(env);
		(*env)->ExceptionClear(env);
	}
	if (_GET_BOOL_FIELD(activity, "finishing")) { // finish() was called while it was created
		activity_backlog = g_list_delete_link(activity_backlog, l);
	} else {
		l->data = _REF(activity);
	}
	_UNREF(old_activity);
	activity_update_current(env);
	pages_update(env, NULL); // one that is visible below the top gets its new window (Activity.makeVisible())
}

static gboolean task_clearing_has(JNIEnv *env, jobject activity);

JNIEXPORT jboolean JNICALL Java_android_app_Activity_nativeResumeActivity(JNIEnv *env, jclass class, jclass activity_class, jobject intent)
{
	GList *l;
	GList *activities_to_close = NULL;
	jboolean found = JNI_FALSE;
	for (l = activity_backlog; l != NULL; l = l->next) {
		if ((*env)->IsSameObject(env, activity_class, _CLASS(l->data)) && !task_clearing_has(env, l->data)) {
			if (l != activity_backlog) {
				activities_to_close = activity_backlog;
				activity_backlog = l;
				l->prev->next = NULL;
				l->prev = NULL;
			}

			/* -- run the activity's onNewIntent -- */
			J__Activity__performNewIntent(env, l->data, intent);
			if ((*env)->ExceptionCheck(env)) {
				(*env)->ExceptionDescribe(env);
				(*env)->ExceptionClear(env);
			}
			found = JNI_TRUE;
			break;
		}
	}
	transition_from = activity_current;
	transition_opening = FALSE;
	activity_update_current(env);
	transition_from = NULL;

	for (l = activities_to_close; l != NULL; l = l->next) {
		activity_close(env, l->data);
		_UNREF(l->data);
	}
	g_list_free(activities_to_close);

	return found;
}

/* FLAG_ACTIVITY_CLEAR_TASK: the activities of the task before the start (nativeClearTaskMark()) finish once the
 * new root is up (nativeClearTaskFinish(), posted after the start: a launcher activity that is a trampoline
 * starts the real one from its onCreate() and finishes); meanwhile none of them is reused for singleTask or
 * FLAG_ACTIVITY_CLEAR_TOP, and the back stack is never empty (that would close the window) */
static GList *task_clearing = NULL;

static gboolean task_clearing_has(JNIEnv *env, jobject activity)
{
	for (GList *l = task_clearing; l != NULL; l = l->next)
		if ((*env)->IsSameObject(env, l->data, activity))
			return TRUE;
	return FALSE;
}

JNIEXPORT void JNICALL Java_android_app_Activity_nativeClearTaskMark(JNIEnv *env, jclass class)
{
	for (GList *l = activity_backlog; l != NULL; l = l->next)
		if (!task_clearing_has(env, l->data))
			task_clearing = g_list_append(task_clearing, _REF(l->data));
}

JNIEXPORT void JNICALL Java_android_app_Activity_nativeClearTaskFinish(JNIEnv *env, jclass class, jboolean finish)
{
	GList *clearing = task_clearing;
	task_clearing = NULL;
	for (GList *l = clearing; l != NULL; l = l->next) {
		if (finish)
			(*env)->CallVoidMethod(env, l->data, (*env)->GetMethodID(env, _CLASS(l->data), "finish", "()V"));
		if ((*env)->ExceptionCheck(env)) {
			(*env)->ExceptionDescribe(env);
			(*env)->ExceptionClear(env);
		}
		_UNREF(l->data);
	}
	g_list_free(clearing);
}

/* Activity.finishAndRemoveTask(): every activity of the task finishes, the one that asked last; when the back
 * stack is empty, the window closes (nativeFinish()). An activity in picture-in-picture is the only one of
 * its pinned task */
JNIEXPORT void JNICALL Java_android_app_Activity_nativeFinishTask(JNIEnv *env, jobject this)
{
	jmethodID finish = (*env)->GetMethodID(env, _CLASS(this), "finish", "()V");
	GList *others = NULL;
	if (!(pinned_activity && (*env)->IsSameObject(env, this, pinned_activity))) {
		for (GList *l = activity_backlog; l != NULL; l = l->next)
			if (!(*env)->IsSameObject(env, this, l->data))
				others = g_list_prepend(others, _REF(l->data));
	}
	for (GList *l = others; l != NULL; l = l->next) {
		(*env)->CallVoidMethod(env, l->data, (*env)->GetMethodID(env, _CLASS(l->data), "finish", "()V"));
		if ((*env)->ExceptionCheck(env)) {
			(*env)->ExceptionDescribe(env);
			(*env)->ExceptionClear(env);
		}
		_UNREF(l->data);
	}
	g_list_free(others);
	(*env)->CallVoidMethod(env, this, finish);
}

JNIEXPORT void JNICALL Java_android_app_Activity_nativeOpenURI(JNIEnv *env, jclass class, jstring uriString)
{
	static XdpPortal *portal = NULL;
	static gboolean have_portal = TRUE;
	if (!portal && have_portal) {
		/* xdp_portal_new() aborts the process when there is no session bus or portal */
		GError *error = NULL;
		portal = xdp_portal_initable_new(&error);
		if (!portal) {
			fprintf(stderr, "nativeOpenURI: no desktop portal (%s), opening links with the default application\n", error->message);
			g_error_free(error);
			have_portal = FALSE;
		}
	}

	const char *uri = (*env)->GetStringUTFChars(env, uriString, NULL);
	if (portal) {
		xdp_portal_open_uri(portal, NULL, uri, XDP_OPEN_URI_FLAG_NONE, NULL, NULL, NULL);
	} else {
		GError *error = NULL;
		if (!g_app_info_launch_default_for_uri(uri, NULL, &error)) {
			fprintf(stderr, "nativeOpenURI: cannot open %s: %s\n", uri, error->message);
			g_error_free(error);
		}
	}
	(*env)->ReleaseStringUTFChars(env, uriString, uri);
}

extern GtkWindow *window; // TODO: get this in a better way

#define RESULT_OK       -1
#define RESULT_CANCELED 0

/* the files a dialog returned as a String[] of their URIs; NULL for none */
static jobjectArray file_uris(JNIEnv *env, GListModel *files)
{
	if (!files)
		return NULL;
	guint n = g_list_model_get_n_items(files);
	jobjectArray uris = (*env)->NewObjectArray(env, n, (*env)->FindClass(env, "java/lang/String"), NULL);
	for (guint i = 0; i < n; i++) {
		GFile *file = g_list_model_get_item(files, i);
		char *uri = g_file_get_uri(file);
		(*env)->SetObjectArrayElement(env, uris, i, _JSTRING(uri));
		g_free(uri);
		g_object_unref(file);
	}
	return uris;
}

/* a single file as a list, so both kinds of dialog answer alike */
static GListModel *file_list(GFile *file)
{
	if (!file)
		return NULL;
	GListStore *store = g_list_store_new(G_TYPE_FILE);
	g_list_store_append(store, file);
	g_object_unref(file);
	return G_LIST_MODEL(store);
}

/* one filter for the MIME types the app accepts (DocumentsUI's State.acceptMimes); none for all files */
static void set_mime_filter(JNIEnv *env, GtkFileDialog *dialog, jobjectArray mime_types, const char *name)
{
	if (!mime_types)
		return;
	GtkFileFilter *filter = gtk_file_filter_new();
	GString *names = g_string_new(NULL);
	jsize n = (*env)->GetArrayLength(env, mime_types);
	for (jsize i = 0; i < n; i++) {
		jstring type_jstring = (*env)->GetObjectArrayElement(env, mime_types, i);
		const char *type = (*env)->GetStringUTFChars(env, type_jstring, NULL);
		gtk_file_filter_add_mime_type(filter, type);
		g_string_append_printf(names, "%s%s", i ? ", " : "", type);
		(*env)->ReleaseStringUTFChars(env, type_jstring, type);
		(*env)->DeleteLocalRef(env, type_jstring);
	}
	gtk_file_filter_set_name(filter, name ? name : names->str);
	g_string_free(names, TRUE);
	GListStore *filters = g_list_store_new(GTK_TYPE_FILE_FILTER);
	g_list_store_append(filters, filter);
	gtk_file_dialog_set_filters(dialog, G_LIST_MODEL(filters));
	gtk_file_dialog_set_default_filter(dialog, filter);
	g_object_unref(filters);
	g_object_unref(filter);
}

struct filechooser_callback_data {
	jobject activity;
	jint request_code;
	jint action;
	jboolean multiple;
};

static void file_dialog_callback(GObject *source_object, GAsyncResult *res, gpointer data)
{
	struct filechooser_callback_data *d = data;
	GtkFileDialog *dialog = GTK_FILE_DIALOG(source_object);
	JNIEnv *env = get_jni_env();
	GListModel *files;

	if (d->action == 0 && d->multiple)
		files = gtk_file_dialog_open_multiple_finish(dialog, res, NULL);
	else if (d->action == 0)
		files = file_list(gtk_file_dialog_open_finish(dialog, res, NULL));
	else if (d->action == 1)
		files = file_list(gtk_file_dialog_save_finish(dialog, res, NULL));
	else
		files = file_list(gtk_file_dialog_select_folder_finish(dialog, res, NULL));

	jobjectArray uris = file_uris(env, files);
	if (files)
		g_object_unref(files);
	J__Activity__fileChooserResultCallback(env, d->activity, d->request_code, uris);
	if ((*env)->ExceptionCheck(env)) {
		(*env)->ExceptionDescribe(env);
		(*env)->ExceptionClear(env);
	}
	_UNREF(d->activity);
	free(d);
}

/* action: 0 open, 1 save, 2 select a folder (the GtkFileChooserAction values); mime_types: null for all files */
JNIEXPORT void JNICALL Java_android_app_Activity_nativeFileChooser(JNIEnv *env, jobject this, jint action, jobjectArray mime_types, jstring filename_jstring, jstring folder_jstring, jboolean multiple, jint request_code)
{
	/* GTK's own titles and buttons for these dialogs, in the user's language */
	static const char *const titles[] = {"Pick a File", "Save a File", "Select a Folder"};
	static const char *const accept_labels[] = {"_Open", "_Save", "_Select"};
	GtkFileDialog *dialog = gtk_file_dialog_new();
	gtk_file_dialog_set_title(dialog, atl_gtk_text(action == 0 && multiple ? "Pick Files" : titles[action]));
	gtk_file_dialog_set_accept_label(dialog, atl_gtk_text(accept_labels[action]));

	if (action != 2)
		set_mime_filter(env, dialog, mime_types, NULL);
	if (filename_jstring) {
		const char *filename = (*env)->GetStringUTFChars(env, filename_jstring, NULL);
		gtk_file_dialog_set_initial_name(dialog, filename);
		(*env)->ReleaseStringUTFChars(env, filename_jstring, filename);
	}
	if (folder_jstring) {
		const char *folder_path = (*env)->GetStringUTFChars(env, folder_jstring, NULL);
		GFile *folder = g_file_new_for_path(folder_path);
		gtk_file_dialog_set_initial_folder(dialog, folder);
		g_object_unref(folder);
		(*env)->ReleaseStringUTFChars(env, folder_jstring, folder_path);
	}

	struct filechooser_callback_data *callback_data = malloc(sizeof(struct filechooser_callback_data));
	callback_data->activity = _REF(this);
	callback_data->request_code = request_code;
	callback_data->action = action;
	callback_data->multiple = multiple;
	if (action == 0 && multiple)
		gtk_file_dialog_open_multiple(dialog, window, NULL, file_dialog_callback, callback_data);
	else if (action == 0)
		gtk_file_dialog_open(dialog, window, NULL, file_dialog_callback, callback_data);
	else if (action == 1)
		gtk_file_dialog_save(dialog, window, NULL, file_dialog_callback, callback_data);
	else
		gtk_file_dialog_select_folder(dialog, window, NULL, file_dialog_callback, callback_data);
	g_object_unref(dialog);
}

/* MediaStore.ACTION_PICK_IMAGES: the GTK file dialog stands in for the photo picker of MediaProvider */
struct pick_images_callback_data {
	jobject activity;
	jint request_code;
	jint max_items;
};

static void pick_images_callback(GObject *source_object, GAsyncResult *res, gpointer data)
{
	struct pick_images_callback_data *d = data;
	GtkFileDialog *dialog = GTK_FILE_DIALOG(source_object);
	JNIEnv *env = get_jni_env();
	GListModel *files;

	if (d->max_items > 1)
		files = gtk_file_dialog_open_multiple_finish(dialog, res, NULL);
	else
		files = file_list(gtk_file_dialog_open_finish(dialog, res, NULL));
	jobjectArray uris = file_uris(env, files);
	if (files)
		g_object_unref(files);
	J__Activity__pickImagesResultCallback(env, d->activity, d->request_code, d->max_items, uris);
	if ((*env)->ExceptionCheck(env)) {
		(*env)->ExceptionDescribe(env);
		(*env)->ExceptionClear(env);
	}
	_UNREF(d->activity);
	free(d);
}

/* mime_types: null for all images and videos (MimeFilterUtils.getMimeTypeFilters()) */
JNIEXPORT void JNICALL Java_android_app_Activity_nativePickImages(JNIEnv *env, jobject this, jobjectArray mime_types, jint max_items, jint request_code)
{
	GtkFileDialog *dialog = gtk_file_dialog_new();
	gtk_file_dialog_set_title(dialog, atl_gtk_text(max_items > 1 ? "Pick Files" : "Pick a File"));
	gtk_file_dialog_set_accept_label(dialog, atl_gtk_text("_Open"));

	GtkFileFilter *filter = gtk_file_filter_new();
	if (mime_types) {
		jsize n = (*env)->GetArrayLength(env, mime_types);
		for (jsize i = 0; i < n; i++) {
			jstring type_jstring = (*env)->GetObjectArrayElement(env, mime_types, i);
			const char *type = (*env)->GetStringUTFChars(env, type_jstring, NULL);
			gtk_file_filter_add_mime_type(filter, type);
			(*env)->ReleaseStringUTFChars(env, type_jstring, type);
			(*env)->DeleteLocalRef(env, type_jstring);
		}
	} else {
		gtk_file_filter_add_mime_type(filter, "image/*");
		gtk_file_filter_add_mime_type(filter, "video/*");
	}
	gtk_file_filter_set_name(filter, "Photos and videos");
	gtk_file_dialog_set_default_filter(dialog, filter);
	g_object_unref(filter);

	struct pick_images_callback_data *callback_data = malloc(sizeof(struct pick_images_callback_data));
	callback_data->activity = _REF(this);
	callback_data->request_code = request_code;
	callback_data->max_items = max_items;
	if (max_items > 1)
		gtk_file_dialog_open_multiple(dialog, window, NULL, pick_images_callback, callback_data);
	else
		gtk_file_dialog_open(dialog, window, NULL, pick_images_callback, callback_data);
	g_object_unref(dialog);
}

JNIEXPORT jboolean JNICALL Java_android_app_Activity_native_1isInMultiWindowMode(JNIEnv *env, jobject this)
{
	return !gtk_window_is_maximized(window);
}

JNIEXPORT jboolean JNICALL Java_android_app_Activity_isTaskRoot(JNIEnv *env, jobject this)
{
	/* in another process of the app the starter's activity is below in the same task (starter_below()) */
	if (starter_below())
		return JNI_FALSE;
	jobject root_activity = activity_backlog ? g_list_last(activity_backlog)->data : NULL;
	// NULL means that we are currently creating the root activity, so no other activity can exist yet
	return root_activity == NULL || (*env)->IsSameObject(env, this, root_activity);
}
