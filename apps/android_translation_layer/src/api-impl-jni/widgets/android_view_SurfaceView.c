#include <gtk/gtk.h>

#include "../defines.h"
#include "../util.h"

#include "WrapperWidget.h"
#include "marshal.h"

#include "../generated_headers/android_view_SurfaceView.h"
#include "android_view_SurfaceView.h"

G_DEFINE_TYPE(SurfaceViewWidget, surface_view_widget, GTK_TYPE_WIDGET)
G_LOCK_DEFINE_STATIC(canvas_posts);

static void surface_view_widget_init(SurfaceViewWidget *surface_view_widget)
{
}

// resize signal copied from GtkDrawingArea
enum {
	RESIZE,
	LAST_SIGNAL
};

static guint signals[LAST_SIGNAL] = {
	0,
};

// Java SurfaceControl children are independent producers. Keep their wrapper (and
// therefore their EGL target) realized even when the layer is temporarily hidden.
struct child_layer {
	float x, y;
	int width, height, z;
};

static struct child_layer *layer_info(GtkWidget *widget)
{
	return g_object_get_data(G_OBJECT(widget), "atl-child-layer");
}

static void surface_view_widget_size_allocate(GtkWidget *widget, int width, int height, int baseline)
{
	g_atomic_int_set(&SURFACE_VIEW_WIDGET(widget)->width, width);
	g_atomic_int_set(&SURFACE_VIEW_WIDGET(widget)->height, height);
	g_signal_emit(widget, signals[RESIZE], 0, width, height);
	for (GtkWidget *child = gtk_widget_get_first_child(widget); child; child = gtk_widget_get_next_sibling(child)) {
		struct child_layer *layer = layer_info(child);
		if (layer) {
			GskTransform *offset = gsk_transform_translate(NULL, &GRAPHENE_POINT_INIT(layer->x, layer->y));
			gtk_widget_allocate(child, layer->width ? layer->width : width, layer->height ? layer->height : height,
			                    -1, offset);
		} else {
			gtk_widget_size_allocate(child, &(GtkAllocation){.width = width, .height = height}, baseline);
		}
	}
}

/* a layer of an ASurfaceControl tree (AOSP: the layer SurfaceFlinger composes): the part src of the buffer, flipped and
 * rotated by the transform, fills dst, cut to clip, with alpha; the frame's window coordinates scaled to the widget */
static void snapshot_layer(GdkSnapshot *snapshot, const struct surface_view_layer *layer, float scale_x, float scale_y)
{
	const struct atl_surface_layer *g = &layer->geometry;
	if (g->src[2] <= 0 || g->src[3] <= 0 || g->dst[2] <= 0 || g->dst[3] <= 0)
		return;
	gtk_snapshot_push_clip(snapshot, &GRAPHENE_RECT_INIT(g->clip[0] * scale_x, g->clip[1] * scale_y, g->clip[2] * scale_x, g->clip[3] * scale_y));
	if (g->alpha < 1)
		gtk_snapshot_push_opacity(snapshot, g->alpha);
	gtk_snapshot_save(snapshot);
	/* dst as the unit square */
	gtk_snapshot_translate(snapshot, &GRAPHENE_POINT_INIT(g->dst[0] * scale_x, g->dst[1] * scale_y));
	gtk_snapshot_scale(snapshot, g->dst[2] * scale_x, g->dst[3] * scale_y);
	/* the buffer's transform in it: points go through the flips first, then the rotation (ANativeWindowTransform) */
	if (g->transform & ATL_SURFACE_TRANSFORM_ROT_90) {
		gtk_snapshot_translate(snapshot, &GRAPHENE_POINT_INIT(1, 0));
		gtk_snapshot_rotate(snapshot, 90);
	}
	if (g->transform & ATL_SURFACE_TRANSFORM_FLIP_H) {
		gtk_snapshot_translate(snapshot, &GRAPHENE_POINT_INIT(1, 0));
		gtk_snapshot_scale(snapshot, -1, 1);
	}
	if (g->transform & ATL_SURFACE_TRANSFORM_FLIP_V) {
		gtk_snapshot_translate(snapshot, &GRAPHENE_POINT_INIT(0, 1));
		gtk_snapshot_scale(snapshot, 1, -1);
	}
	/* the unit square as src of the buffer */
	gtk_snapshot_scale(snapshot, 1 / g->src[2], 1 / g->src[3]);
	gtk_snapshot_translate(snapshot, &GRAPHENE_POINT_INIT(-g->src[0], -g->src[1]));
	gtk_snapshot_push_clip(snapshot, &GRAPHENE_RECT_INIT(g->src[0], g->src[1], g->src[2], g->src[3]));
	gtk_snapshot_append_texture(snapshot, layer->texture, &GRAPHENE_RECT_INIT(0, 0, gdk_texture_get_width(layer->texture), gdk_texture_get_height(layer->texture)));
	gtk_snapshot_pop(snapshot);
	gtk_snapshot_restore(snapshot);
	if (g->alpha < 1)
		gtk_snapshot_pop(snapshot);
	gtk_snapshot_pop(snapshot);
}

static void snapshot_children(GtkWidget *parent, GtkSnapshot *snapshot, gboolean above)
{
	if (!gtk_widget_get_first_child(parent)) return;
	gtk_snapshot_push_clip(snapshot, &GRAPHENE_RECT_INIT(0, 0, gtk_widget_get_width(parent), gtk_widget_get_height(parent)));
	for (GtkWidget *child = gtk_widget_get_first_child(parent); child; child = gtk_widget_get_next_sibling(child)) {
		struct child_layer *layer = layer_info(child);
		if (layer && (layer->z >= 0) == above)
			gtk_widget_snapshot_child(parent, child, snapshot);
	}
	gtk_snapshot_pop(snapshot);
}

static void surface_view_widget_snapshot(GtkWidget *widget, GdkSnapshot *snapshot)
{
	SurfaceViewWidget *surface_view_widget = SURFACE_VIEW_WIDGET(widget);
	snapshot_children(widget, snapshot, FALSE);
	if (surface_view_widget->layers && surface_view_widget->frame_width > 0 && surface_view_widget->frame_height > 0) {
		float scale_x = (float)gtk_widget_get_width(widget) / surface_view_widget->frame_width;
		float scale_y = (float)gtk_widget_get_height(widget) / surface_view_widget->frame_height;
		gtk_snapshot_push_clip(snapshot, &GRAPHENE_RECT_INIT(0, 0, gtk_widget_get_width(widget), gtk_widget_get_height(widget)));
		for (guint i = 0; i < surface_view_widget->layers->len; i++)
			snapshot_layer(snapshot, &g_array_index(surface_view_widget->layers, struct surface_view_layer, i), scale_x, scale_y);
		gtk_snapshot_pop(snapshot);
	}
	if (surface_view_widget->current_node) {
		gtk_snapshot_push_clip(snapshot, &GRAPHENE_RECT_INIT(0, 0, gtk_widget_get_width(widget), gtk_widget_get_height(widget)));
		int width = g_atomic_int_get(&surface_view_widget->buffer_width);
		int height = g_atomic_int_get(&surface_view_widget->buffer_height);
		if (width > 0 && height > 0) {
			gtk_snapshot_save(snapshot);
			gtk_snapshot_scale(snapshot, (float)gtk_widget_get_width(widget) / width, (float)gtk_widget_get_height(widget) / height);
		}
		gtk_snapshot_append_node(snapshot, surface_view_widget->current_node);
		if (width > 0 && height > 0) gtk_snapshot_restore(snapshot);
		gtk_snapshot_pop(snapshot);
	}
#if (GTK_MAJOR_VERSION >= 4 && GTK_MINOR_VERSION >= 22)
	/* with direct EGL, only punch a hole when nothing (e.g. MediaCodec) gave us a texture to draw */
	if (getenv("ATL_DIRECT_EGL") && !surface_view_widget->texture && !surface_view_widget->layers && !surface_view_widget->current_node) {
		graphene_rect_t bounds = GRAPHENE_RECT_INIT(0, 0, gtk_widget_get_width(widget), gtk_widget_get_height(widget));
		/* the exact color doesn't really matter with GSK_PORTER_DUFF_CLEAR */
		GskRenderNode *hole = gsk_color_node_new(&(GdkRGBA){0, 0, 0, 0}, &bounds);
		GskRenderNode *mask = gsk_color_node_new(&(GdkRGBA){1, 1, 1, 1}, &bounds);
		GskRenderNode *holepunch = gsk_composite_node_new(hole, mask, GSK_PORTER_DUFF_CLEAR);
		gtk_snapshot_append_node(snapshot, holepunch);
		gsk_render_node_unref(holepunch);
		gsk_render_node_unref(mask);
		gsk_render_node_unref(hole);
		return;
	}
#endif
	if (surface_view_widget->texture) {
		graphene_rect_t bounds = GRAPHENE_RECT_INIT(0, 0, gtk_widget_get_width(widget), gtk_widget_get_height(widget));
		if (surface_view_widget->needs_flip) {
			gtk_snapshot_save(snapshot);
			gtk_snapshot_translate(snapshot, &GRAPHENE_POINT_INIT(0, gtk_widget_get_height(widget)));
			gtk_snapshot_scale(snapshot, 1, -1);
		}
		if (surface_view_widget->crop) {
			/* the texture's aspect ratio kept, centered, cut at the widget's bounds */
			int width = gdk_texture_get_width(surface_view_widget->texture);
			int height = gdk_texture_get_height(surface_view_widget->texture);
			float scale = MAX(bounds.size.width / width, bounds.size.height / height);
			gtk_snapshot_push_clip(snapshot, &bounds);
			gtk_snapshot_append_texture(snapshot, surface_view_widget->texture, &GRAPHENE_RECT_INIT((bounds.size.width - width * scale) / 2, (bounds.size.height - height * scale) / 2, width * scale, height * scale));
			gtk_snapshot_pop(snapshot);
		} else {
			gtk_snapshot_append_texture(snapshot, surface_view_widget->texture, &bounds);
		}
		if (surface_view_widget->needs_flip)
			gtk_snapshot_restore(snapshot);
	}
	snapshot_children(widget, snapshot, TRUE);
	if (surface_view_widget->frame_callback) {
		surface_view_widget->frame_callback(surface_view_widget);
		surface_view_widget->frame_callback = NULL;
	}
}

static void surface_view_widget_dispose(GObject *object)
{
	SurfaceViewWidget *surface_view_widget = SURFACE_VIEW_WIDGET(object);
	GtkWidget *child = gtk_widget_get_first_child(GTK_WIDGET(object));
	while (child) {
		GtkWidget *next = gtk_widget_get_next_sibling(child);
		if (layer_info(child)) gtk_widget_unparent(child);
		child = next;
	}
	if (surface_view_widget->texture) {
		g_object_unref(surface_view_widget->texture);
		surface_view_widget->texture = NULL;
	}
	g_clear_pointer(&surface_view_widget->layers, g_array_unref);
	g_clear_pointer(&surface_view_widget->current_node, gsk_render_node_unref);
	g_clear_pointer(&surface_view_widget->pending_node, gsk_render_node_unref);
	G_OBJECT_CLASS(surface_view_widget_parent_class)->dispose(object);
}

static void surface_view_widget_class_init(SurfaceViewWidgetClass *class)
{
	GtkWidgetClass *widget_class = GTK_WIDGET_CLASS(class);

	// resize signal copied from GtkDrawingArea
	widget_class->size_allocate = surface_view_widget_size_allocate;
	widget_class->snapshot = surface_view_widget_snapshot;
	G_OBJECT_CLASS(class)->dispose = surface_view_widget_dispose;

	signals[RESIZE] =
	    g_signal_new("resize",
	                 G_TYPE_FROM_CLASS(class),
	                 G_SIGNAL_RUN_LAST,
	                 G_STRUCT_OFFSET(GtkDrawingAreaClass, resize),
	                 NULL, NULL,
	                 g_cclosure_user_marshal_VOID__INT_INT,
	                 G_TYPE_NONE, 2, G_TYPE_INT, G_TYPE_INT);
	g_signal_set_va_marshaller(signals[RESIZE],
	                           G_TYPE_FROM_CLASS(class),
	                           g_cclosure_user_marshal_VOID__INT_INTv);
}

SurfaceViewWidget *surface_view_widget_of(GtkWidget *view_widget)
{
	return g_object_get_data(G_OBJECT(view_widget), "atl-surface-view-widget");
}

GtkWidget *surface_view_widget_new(void)
{
	return g_object_new(surface_view_widget_get_type(), NULL);
}

void surface_view_widget_set_layers(SurfaceViewWidget *surface_view_widget, GArray *layers, int frame_width, int frame_height)
{
	g_clear_pointer(&surface_view_widget->layers, g_array_unref);
	surface_view_widget->layers = layers;
	surface_view_widget->frame_width = frame_width;
	surface_view_widget->frame_height = frame_height;
	gtk_widget_queue_draw(GTK_WIDGET(surface_view_widget));
}

static void invalidate_frame(SurfaceViewWidget *surface_view_widget)
{
	gtk_widget_queue_draw(GTK_WIDGET(surface_view_widget));
	GtkWidget *container = gtk_widget_get_parent(GTK_WIDGET(surface_view_widget));
	if (container) container = gtk_widget_get_parent(container);
	if (container && layer_info(container)) {
		GtkWidget *parent = gtk_widget_get_parent(container);
		if (parent) invalidate_frame(SURFACE_VIEW_WIDGET(parent));
	}
	/* A parent drawn from Java (Compose's AndroidViewHolder) keeps what it recorded of this widget until
	 * the view tree tells it otherwise; on Android the surface is composited on its own instead */
	GtkWidget *offload = gtk_widget_get_parent(GTK_WIDGET(surface_view_widget));
	GtkWidget *wrapper = offload ? gtk_widget_get_parent(offload) : NULL;
	if (WRAPPER_IS_WIDGET(wrapper)) {
		JNIEnv *env = get_jni_env();
		jobject view = (*env)->NewLocalRef(env, WRAPPER_WIDGET(wrapper)->jobj);
		if (view) {
			J__View__propagateInvalidation(env, view);
			(*env)->DeleteLocalRef(env, view);
		}
	}
}

JNIEXPORT void JNICALL Java_android_view_SurfaceView_nativeUpdateLayer(JNIEnv *env, jclass clazz, jlong widget,
                                                                      jlong parent, jfloat x, jfloat y,
                                                                      jint width, jint height, jint z, jfloat opacity)
{
	GtkWidget *child = gtk_widget_get_parent(GTK_WIDGET(_PTR(widget)));
	GtkWidget *target = parent ? GTK_WIDGET(surface_view_widget_of(_PTR(parent))) : NULL;
	if (!child || (target && gtk_widget_is_ancestor(target, child))) return;
	GtkWidget *old = gtk_widget_get_parent(child);
	struct child_layer *info = layer_info(child);
	if (old && !info) return; // Never take ownership of an application's regular View.
	if (old && old != target) {
		gtk_widget_unparent(child);
		invalidate_frame(SURFACE_VIEW_WIDGET(old));
	}
	if (!target) {
		g_object_set_data(G_OBJECT(child), "atl-child-layer", NULL);
		return;
	}
	if (!info) {
		info = g_new0(struct child_layer, 1);
		g_object_set_data_full(G_OBJECT(child), "atl-child-layer", info, g_free);
		gtk_widget_set_can_target(child, FALSE);
	}
	gboolean reorder = old != target || info->z != z;
	*info = (struct child_layer){x, y, width, height, z};
	if (reorder) {
		GtkWidget *next = gtk_widget_get_first_child(target);
		while (next && (!layer_info(next) || layer_info(next)->z <= z))
			next = gtk_widget_get_next_sibling(next);
		gtk_widget_insert_before(child, target, next);
	}
	gtk_widget_set_opacity(child, opacity);
	gtk_widget_queue_allocate(target);
	invalidate_frame(SURFACE_VIEW_WIDGET(target));
}

void surface_view_widget_set_texture(SurfaceViewWidget *view, GdkTexture *texture, gboolean needs_flip)
{
	/* A texture posted after a canvas wins even when its idle callback is still pending. */
	G_LOCK(canvas_posts);
	GskRenderNode *stale = g_steal_pointer(&view->pending_node);
	view->pending_canvas = FALSE;
	G_UNLOCK(canvas_posts);
	g_clear_pointer(&stale, gsk_render_node_unref);
	g_clear_pointer(&view->current_node, gsk_render_node_unref);
	g_clear_object(&view->texture);
	view->texture = texture;
	view->needs_flip = needs_flip;
	invalidate_frame(view);
}

// ---

/* The callbacks reach the SurfaceView through the weak reference of its wrapper: a global reference
 * here would keep the view, and with it its activity, alive forever (the widget only goes away
 * when the view is garbage collected). The idle sources hold a reference on the widget. */
struct jni_callback_data {
	gboolean created;
	gint width;
	gint height;
};

static jobject surface_view_get_view(JNIEnv *env, GtkWidget *dummy)
{
	GtkWidget *wrapper = gtk_widget_get_parent(gtk_widget_get_parent(dummy)); // dummy -> graphics offload -> wrapper
	return WRAPPER_IS_WIDGET(wrapper) ? (*env)->NewLocalRef(env, WRAPPER_WIDGET(wrapper)->jobj) : NULL;
}

/* AOSP SurfaceView.updateSurface(): there is no surface before the view has a frame; it is created
 * once the view is laid out, and surfaceCreated() is followed right away by surfaceChanged() with
 * the size; surfaceChanged() comes again only when the size changes. Creating the surface before
 * the widget has a size would make ANativeWindow_fromSurface() run the main loop until it has one,
 * i.e. run the app's other callbacks from within surfaceCreated(). */
static gboolean update_surface(GtkWidget *dummy)
{
	struct jni_callback_data *d = g_object_get_data(G_OBJECT(dummy), "atl-callback-data");
	int width = gtk_widget_get_width(dummy);
	int height = gtk_widget_get_height(dummy);
	if (!gtk_widget_get_realized(dummy) || width == 0)
		return G_SOURCE_REMOVE;

	JNIEnv *env = get_jni_env();
	jobject view = surface_view_get_view(env, dummy);
	if (view) {
		if (!d->created) {
			d->created = TRUE;
			J__SurfaceView__surfaceCreated(env, view);
		}
		if (d->width != width || d->height != height) {
			d->width = width;
			d->height = height;
			J__SurfaceView__surfaceChanged(env, view, 1 /*RGBA_8888*/, width, height);
		}
		(*env)->DeleteLocalRef(env, view);
	}

	return G_SOURCE_REMOVE;
}

static void on_resize(GtkWidget *self, gint width, gint height, struct jni_callback_data *d)
{
	g_idle_add_full(G_PRIORITY_HIGH_IDLE + 20, G_SOURCE_FUNC(update_surface), g_object_ref(self), g_object_unref);
}

static void on_realize(GtkWidget *self, struct jni_callback_data *d)
{
	g_atomic_int_set(&SURFACE_VIEW_WIDGET(self)->realized, TRUE);
	g_idle_add_full(G_PRIORITY_HIGH_IDLE + 20, G_SOURCE_FUNC(update_surface), g_object_ref(self), g_object_unref);
}

/* a new realize creates the surface again, as before */
static void on_unrealize(GtkWidget *self, struct jni_callback_data *d)
{
	g_atomic_int_set(&SURFACE_VIEW_WIDGET(self)->realized, FALSE);
	g_atomic_int_set(&SURFACE_VIEW_WIDGET(self)->width, 0);
	g_atomic_int_set(&SURFACE_VIEW_WIDGET(self)->height, 0);
	d->created = FALSE;
	d->width = d->height = 0;
}

JNIEXPORT jlong JNICALL Java_android_view_SurfaceView_native_1constructor(JNIEnv *env, jobject this, jobject context, jobject attrs)
{
	GtkWidget *wrapper = g_object_ref_sink(wrapper_widget_new());
	GtkWidget *dummy = surface_view_widget_new();
	gtk_widget_set_name(dummy, "dummy widget for SurfaceView");
	GtkWidget *graphics_offload = gtk_graphics_offload_new(dummy);
	g_object_set_data(G_OBJECT(graphics_offload), "atl-surface-view-widget", dummy);
	wrapper_widget_set_child(WRAPPER_WIDGET(wrapper), graphics_offload);
	wrapper_widget_set_jobject(WRAPPER_WIDGET(wrapper), env, this);
	gtk_widget_set_hexpand(wrapper, true);
	gtk_widget_set_vexpand(wrapper, true);

	struct jni_callback_data *callback_data = g_new0(struct jni_callback_data, 1);
	g_object_set_data_full(G_OBJECT(dummy), "atl-callback-data", callback_data, g_free);

	g_signal_connect(dummy, "resize", G_CALLBACK(on_resize), callback_data);
	g_signal_connect(dummy, "realize", G_CALLBACK(on_realize), callback_data);
	g_signal_connect(dummy, "unrealize", G_CALLBACK(on_unrealize), callback_data);

	return _INTPTR(graphics_offload);
}

JNIEXPORT jlong JNICALL Java_android_view_SurfaceView_native_1createSnapshot(JNIEnv *env, jclass class)
{
	return _INTPTR(gtk_snapshot_new());
}

JNIEXPORT void JNICALL Java_android_view_SurfaceView_nativeSetBufferSize(JNIEnv *env, jclass class, jlong widget, jint width, jint height)
{
	SurfaceViewWidget *view = widget ? surface_view_widget_of(_PTR(widget)) : NULL;
	if (!view) return;
	g_atomic_int_set(&view->buffer_width, width);
	g_atomic_int_set(&view->buffer_height, height);
	gtk_widget_queue_draw(GTK_WIDGET(view));
}

/* Render through the window's existing GSK renderer. Never create a renderer
 * or read the widget hierarchy on the application's rendering thread. */
static gboolean present_canvas(gpointer data)
{
	SurfaceViewWidget *view = data;
	G_LOCK(canvas_posts);
	GskRenderNode *node = g_steal_pointer(&view->pending_node);
	gboolean pending = view->pending_canvas;
	view->pending_canvas = view->scheduled_canvas = FALSE;
	G_UNLOCK(canvas_posts);
	if (pending) {
		g_clear_object(&view->texture);
		g_clear_pointer(&view->current_node, gsk_render_node_unref);
		view->current_node = node; // an empty snapshot clears the previous frame
		invalidate_frame(view);
	}
	return G_SOURCE_REMOVE;
}

JNIEXPORT void JNICALL Java_android_view_SurfaceView_native_1postSnapshot(JNIEnv *env, jclass class, jlong surface_view, jlong snapshot_ptr)
{
	GskRenderNode *node = gtk_snapshot_free_to_node(_PTR(snapshot_ptr));
	SurfaceViewWidget *view = surface_view ? surface_view_widget_of(_PTR(surface_view)) : NULL;
	if (!view) {
		g_clear_pointer(&node, gsk_render_node_unref);
		return;
	}
	G_LOCK(canvas_posts);
	GskRenderNode *stale = view->pending_node;
	view->pending_node = node;
	view->pending_canvas = TRUE;
	gboolean schedule = !view->scheduled_canvas;
	view->scheduled_canvas = TRUE;
	G_UNLOCK(canvas_posts);
	g_clear_pointer(&stale, gsk_render_node_unref);
	if (schedule)
		g_idle_add_full(G_PRIORITY_HIGH_IDLE, present_canvas, g_object_ref(view), g_object_unref);
}
