// SPDX-License-Identifier: GPL-3.0-only
// Link with libandroid and the translation layer. Run with an X11 display and Mesa.
#include "native_window.h"
#include "widgets/android_view_SurfaceView.h"

/* A view before attachment to a GtkNative has no GDK GL context. The
 * guest EGL context can still draw, including multiple swaps per idle. */
int main(void)
{
	gtk_init();
	EGLDisplay display = eglGetDisplay(EGL_DEFAULT_DISPLAY);
	g_assert_true(eglInitialize(display, NULL, NULL));
	EGLConfig config;
	EGLint count;
	EGLint attrs[] = {EGL_SURFACE_TYPE, EGL_PBUFFER_BIT, EGL_RENDERABLE_TYPE, EGL_OPENGL_ES2_BIT,
	                  EGL_RED_SIZE, 8, EGL_GREEN_SIZE, 8, EGL_BLUE_SIZE, 8, EGL_ALPHA_SIZE, 8, EGL_NONE};
	g_assert_true(eglChooseConfig(display, attrs, &config, 1, &count));
	g_assert_cmpint(count, ==, 1);
	EGLint version[] = {EGL_CONTEXT_CLIENT_VERSION, 2, EGL_NONE};
	EGLContext context = eglCreateContext(display, config, EGL_NO_CONTEXT, version);
	g_assert_nonnull(context);
	SurfaceViewWidget *view = g_object_ref_sink(g_object_new(surface_view_widget_get_type(), NULL));
	view->width = 4;
	view->height = 3;
	struct ANativeWindow window = {
		.refcount = 1, .width = view->width, .height = view->height,
		.remote_fd = -1, .surface_view_widget = GTK_WIDGET(view)
	};
	EGLSurface surface = bionic_eglCreateWindowSurface(display, config, &window, NULL);
	g_assert_nonnull(surface);
	g_assert_true(bionic_eglMakeCurrent(display, surface, surface, context));
	for (int i = 0; i < 8; ++i) {
		glClearColor(1, 0, 0, 1);
		glClear(GL_COLOR_BUFFER_BIT);
		g_assert_true(bionic_eglSwapBuffers(display, surface));
		glClearColor(0, 1, 0, 1);
		glClear(GL_COLOR_BUFFER_BIT);
		g_assert_true(bionic_eglSwapBuffers(display, surface));
		while (g_main_context_iteration(NULL, FALSE)) {}
		g_assert_nonnull(view->texture);
		g_assert_cmpint(gdk_texture_get_width(view->texture), ==, 4);
		g_assert_cmpint(gdk_texture_get_height(view->texture), ==, 3);
		g_assert_true(view->needs_flip);
		guint32 pixels[12];
		gdk_texture_download(view->texture, (guchar *)pixels, 4 * sizeof *pixels);
		for (int k = 0; k < 12; ++k)
			g_assert_cmphex(pixels[k], ==, 0xff00ff00);
	}
	g_assert_true(bionic_eglDestroySurface(display, surface));
	while (g_main_context_iteration(NULL, FALSE)) {}
	g_assert_null(view->frame_callback_data);
	g_assert_cmpint(window.refcount, ==, 1);
	g_object_unref(view);
	eglMakeCurrent(display, EGL_NO_SURFACE, EGL_NO_SURFACE, EGL_NO_CONTEXT);
	eglDestroyContext(display, context);
	eglTerminate(display);
	g_print("EGL presentation tests passed\n");
	return 0;
}
