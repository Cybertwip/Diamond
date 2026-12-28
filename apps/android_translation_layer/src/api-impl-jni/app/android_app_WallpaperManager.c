// SPDX-License-Identifier: GPL-3.0-only
#include <gio/gio.h>
#include <libportal/portal.h>

#include "../util.h"
#include "../generated_headers/android_app_WallpaperManager.h"

typedef struct {
	GFile *file;
	jobject accepted;
	jmethodID run;
} WallpaperRequest;

/* xdp_portal_new can terminate the process on hosts without a desktop session.
 * A running session bus alone does not imply a wallpaper implementation. */
JNIEXPORT jboolean JNICALL Java_android_app_WallpaperManager_nativeSupported(JNIEnv *env, jclass clazz)
{
	g_autoptr(GDBusConnection) bus = g_bus_get_sync(G_BUS_TYPE_SESSION, NULL, NULL);
	if (!bus)
		return JNI_FALSE;
	g_autoptr(GVariant) version = g_dbus_connection_call_sync(bus, "org.freedesktop.portal.Desktop",
		"/org/freedesktop/portal/desktop", "org.freedesktop.DBus.Properties", "Get",
		g_variant_new("(ss)", "org.freedesktop.portal.Wallpaper", "version"),
		G_VARIANT_TYPE("(v)"), G_DBUS_CALL_FLAGS_NONE, 500, NULL, NULL);
	return version != NULL;
}

static void wallpaper_ready_cb(GObject *source, GAsyncResult *res, gpointer data)
{
	WallpaperRequest *request = data;
	JNIEnv *env = get_jni_env();
	gboolean accepted = xdp_portal_set_wallpaper_finish(XDP_PORTAL(source), res, NULL);
	g_file_delete(request->file, NULL, NULL);
	g_object_unref(request->file);
	if (accepted)
		(*env)->CallVoidMethod(env, request->accepted, request->run);
	(*env)->DeleteGlobalRef(env, request->accepted);
	g_free(request);
}

JNIEXPORT jboolean JNICALL Java_android_app_WallpaperManager_nativeOffer(JNIEnv *env, jclass clazz, jbyteArray png,
                                                                        jint which, jobject accepted)
{
	if (!png || !accepted || which < 1 || which > 3)
		return JNI_FALSE;
	jclass callback = (*env)->GetObjectClass(env, accepted);
	if (!callback)
		return JNI_FALSE;
	jmethodID run = (*env)->GetMethodID(env, callback, "run", "()V");
	if (!run)
		return JNI_FALSE;
	g_autoptr(GError) error = NULL;
	XdpPortal *portal = xdp_portal_initable_new(&error);
	if (!portal)
		return JNI_FALSE;
	GFileIOStream *stream = NULL;
	GFile *file = g_file_new_tmp("diamond-wallpaper-XXXXXX.png", &stream, NULL);
	if (!file) {
		g_object_unref(portal);
		return JNI_FALSE;
	}

	jsize length = (*env)->GetArrayLength(env, png);
	jbyte *bytes = (*env)->GetByteArrayElements(env, png, NULL);
	gboolean ok = bytes && g_output_stream_write_all(g_io_stream_get_output_stream(G_IO_STREAM(stream)),
	                                                bytes, length, NULL, NULL, NULL);
	if (bytes)
		(*env)->ReleaseByteArrayElements(env, png, bytes, JNI_ABORT);
	ok = g_io_stream_close(G_IO_STREAM(stream), NULL, NULL) && ok;
	g_object_unref(stream);
	jobject ref = ok ? (*env)->NewGlobalRef(env, accepted) : NULL;
	if (!ref) {
		g_file_delete(file, NULL, NULL);
		g_object_unref(file);
		g_object_unref(portal);
		return JNI_FALSE;
	}
	WallpaperRequest *request = g_new(WallpaperRequest, 1);
	*request = (WallpaperRequest){file, ref, run};
	g_autofree char *uri = g_file_get_uri(file);
	/* The portal assigns the same bits as FLAG_SYSTEM and FLAG_LOCK. */
	xdp_portal_set_wallpaper(portal, NULL, uri, (XdpWallpaperFlags)which, NULL, wallpaper_ready_cb, request);
	g_object_unref(portal);
	return JNI_TRUE;
}
