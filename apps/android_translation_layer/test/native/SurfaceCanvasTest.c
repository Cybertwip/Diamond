// SPDX-License-Identifier: GPL-3.0-only
// Link with the translation layer and run under Xvfb. No Java application is required.
#include <jni.h>
#include "widgets/android_view_SurfaceView.h"
#include "generated_headers/android_view_SurfaceView.h"

static void post(GtkWidget *offload, int width)
{
	GtkSnapshot *snapshot = gtk_snapshot_new();
	if (width)
		gtk_snapshot_append_color(snapshot, &(GdkRGBA){0, 0, 1, 1}, &GRAPHENE_RECT_INIT(0, 0, width, 12));
	Java_android_view_SurfaceView_native_1postSnapshot(NULL, NULL,
	                                                 (jlong)(intptr_t)offload, (jlong)(intptr_t)snapshot);
}

static gpointer producer(gpointer offload)
{
	for (int i = 1; i <= 128; i++) post(offload, i);
	return NULL;
}

static void drain(SurfaceViewWidget *view)
{
	for (int i = 0; view->scheduled_canvas && i < 100; i++)
		g_main_context_iteration(NULL, FALSE);
	g_assert_false(view->scheduled_canvas);
	g_assert_null(view->pending_node);
}

int main(void)
{
	gtk_init();
	SurfaceViewWidget *view = g_object_new(surface_view_widget_get_type(), NULL);
	GtkWidget *offload = g_object_ref_sink(gtk_graphics_offload_new(GTK_WIDGET(view)));
	g_object_set_data(G_OBJECT(offload), "atl-surface-view-widget", view);
	Java_android_view_SurfaceView_nativeSetBufferSize(NULL, NULL, (jlong)(intptr_t)offload, 128, 96);
	g_assert_cmpint(g_atomic_int_get(&view->buffer_width), ==, 128);
	g_assert_cmpint(g_atomic_int_get(&view->buffer_height), ==, 96);
	g_thread_join(g_thread_new("producer", producer, offload));
	g_assert_true(view->scheduled_canvas);
	g_assert_null(view->current_node);
	drain(view);
	graphene_rect_t bounds;
	g_assert_nonnull(view->current_node);
	gsk_render_node_get_bounds(view->current_node, &bounds);
	g_assert_cmpfloat(bounds.size.width, ==, 128);
	Java_android_view_SurfaceView_nativeSetBufferSize(NULL, NULL, (jlong)(intptr_t)offload, 0, 0);
	g_assert_cmpint(g_atomic_int_get(&view->buffer_width), ==, 0);
	g_assert_cmpint(g_atomic_int_get(&view->buffer_height), ==, 0);
	post(offload, 0);
	drain(view);
	g_assert_null(view->current_node);

	post(offload, 31);
	GBytes *pixels = g_bytes_new_static("\x00\x00\xff\xff", 4);
	GdkTexture *texture = gdk_memory_texture_new(1, 1, GDK_MEMORY_R8G8B8A8, pixels, 4);
	g_bytes_unref(pixels);
	surface_view_widget_set_texture(view, texture, FALSE);
	drain(view);
	g_assert_null(view->current_node);
	g_assert_true(view->texture == texture);
	post(offload, 30);
	drain(view);
	g_assert_null(view->texture);
	g_assert_nonnull(view->current_node);
	post(offload, 42);
	g_object_ref(view);
	g_object_unref(offload);
	drain(view);
	g_object_unref(view);
	g_print("Surface canvas checks passed\n");
	return 0;
}
