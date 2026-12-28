#include <math.h>
#include <string.h>
#include <gio/gunixinputstream.h>
#include <gio/gunixsocketaddress.h>
#include <glib/gstdio.h>
#include <gtk/gtk.h>
#include <webkit/webkit.h>

#include <androidfw/androidfw_c_api.h>

#include "../defines.h"
#include "../util.h"

#include "../AssetInputStream.h"
#include "WrapperWidget.h"

#include "../generated_headers/android_view_View.h"
#include "../generated_headers/android_webkit_CookieManager.h"
#include "../generated_headers/android_webkit_WebView.h"

extern GThread *main_thread_id;

/* A local reference to the Java WebView, or NULL if it has been garbage collected: the WrapperWidget only
 * holds a weak reference, and WebKit can still deliver events for the page until the wrapper is released
 * on the main thread after View.finalize(). */
static jobject webview_jobject(JNIEnv *env, WrapperWidget *wrapper)
{
	return (*env)->NewLocalRef(env, wrapper->jobj);
}

/* the wrapper of the WebView a WebKitWebView belongs to: its parent, or while the page is shown in fullscreen
 * (native_enterFullscreen()) the WebView's wrapper it was taken from */
static GtkWidget *web_view_wrapper(GtkWidget *web_view)
{
	GtkWidget *wrapper = g_object_get_data(G_OBJECT(web_view), "atl-fullscreen-from");
	return wrapper ? wrapper : gtk_widget_get_parent(web_view);
}

static void asset_uri_scheme_request_cb(WebKitURISchemeRequest *request, gpointer user_data)
{
	const gchar *path = webkit_uri_scheme_request_get_path(request);
	if (path == NULL)
		return;
	/* android-asset:/// stands in for file:/// (see WebView.loadUrl()). Only file:///android_asset/
	 * is backed by the APK. Anything else, e.g. an absolute path resolved against an asset base URL,
	 * is a local file, as on Android. */
	if (!g_str_has_prefix(path, "/assets/")) {
		g_autofree gchar *file_uri = g_strconcat("file://", path, NULL);
		g_autoptr(GFile) file = g_file_new_for_uri(file_uri);
		g_autoptr(GError) error = NULL;
		g_autoptr(GFileInputStream) stream = g_file_read(file, NULL, &error);
		g_autoptr(GFileInfo) info = stream ? g_file_input_stream_query_info(stream, G_FILE_ATTRIBUTE_STANDARD_SIZE, NULL, &error) : NULL;
		if (info)
			webkit_uri_scheme_request_finish(request, G_INPUT_STREAM(stream), g_file_info_get_size(info), NULL);
		else
			webkit_uri_scheme_request_finish_error(request, error);
		return;
	}
	path += 1; // remove the leading '/'
	GtkWidget *parent = web_view_wrapper(GTK_WIDGET(webkit_uri_scheme_request_get_web_view(request)));
	if (!WRAPPER_IS_WIDGET(parent)) { // the WebView was destroyed
		GError *error = g_error_new(G_IO_ERROR, G_IO_ERROR_CANCELLED, "WebView destroyed");
		webkit_uri_scheme_request_finish_error(request, error);
		g_error_free(error);
		return;
	}
	JNIEnv *env = get_jni_env();
	jobject this = webview_jobject(env, WRAPPER_WIDGET(parent));
	if (!this) {
		GError *error = g_error_new(G_IO_ERROR, G_IO_ERROR_CANCELLED, "WebView garbage collected");
		webkit_uri_scheme_request_finish_error(request, error);
		g_error_free(error);
		return;
	}
	jobject asset_manager_obj = J__WebView__internalGetAssetManager(env, this);
	(*env)->DeleteLocalRef(env, this);
	struct AssetManager *asset_manager = _PTR(_GET_LONG_FIELD(asset_manager_obj, "mObject"));
	struct Asset *asset = AssetManager_openNonAsset(asset_manager, path, ACCESS_STREAMING);
	if (asset == NULL) {
		// like the Android WebView: a missing asset is a failed load, not a crash
		android_log_printf(ANDROID_LOG_WARN, "WebView", "asset not found: %s\n", path);
		GError *error = g_error_new(G_IO_ERROR, G_IO_ERROR_NOT_FOUND, "asset not found: %s", path);
		webkit_uri_scheme_request_finish_error(request, error);
		g_error_free(error);
		return;
	}
	GInputStream *stream = asset_input_stream_new(asset);
	webkit_uri_scheme_request_finish(request, stream, Asset_getLength(asset), NULL);
	g_object_unref(stream);
}

/* The Java bridge (addJavascriptInterface()): a call from the page is a synchronous XMLHttpRequest to this
 * scheme, which is how a page can wait for a native answer in WebKitGTK (script message handlers only
 * reply with a promise). The WebView calls the Java method on a background thread (Chromium's bridge does
 * as well) and hands the answer back through native_finishJavaBridgeCall(), so the main loop keeps running
 * while the page waits. */
#define JAVA_BRIDGE_SCHEME "atl-javabridge"

static void java_bridge_reply(WebKitURISchemeRequest *request, const char *answer)
{
	gsize length = strlen(answer);
	GInputStream *stream = g_memory_input_stream_new_from_data(g_strdup(answer), length, g_free);
	WebKitURISchemeResponse *response = webkit_uri_scheme_response_new(stream, length);
	SoupMessageHeaders *headers = soup_message_headers_new(SOUP_MESSAGE_HEADERS_RESPONSE);
	soup_message_headers_append(headers, "Access-Control-Allow-Origin", "*");
	webkit_uri_scheme_response_set_content_type(response, "text/plain; charset=utf-8");
	webkit_uri_scheme_response_set_http_headers(response, headers);
	webkit_uri_scheme_request_finish_with_response(request, response);
	g_object_unref(response);
	g_object_unref(stream);
}

static void java_bridge_request_cb(WebKitURISchemeRequest *request, gpointer user_data)
{
	WebKitWebView *web_view = webkit_uri_scheme_request_get_web_view(request);
	GtkWidget *parent = web_view ? web_view_wrapper(GTK_WIDGET(web_view)) : NULL;
	JNIEnv *env = get_jni_env();
	jobject this = WRAPPER_IS_WIDGET(parent) ? webview_jobject(env, WRAPPER_WIDGET(parent)) : NULL;
	GInputStream *body = webkit_uri_scheme_request_get_http_body(request);
	if (!this || !body) {
		java_bridge_reply(request, "eJava object is gone");
		return;
	}
	GString *message = g_string_new(NULL);
	char buffer[4096];
	gssize count;
	while ((count = g_input_stream_read(body, buffer, sizeof(buffer), NULL, NULL)) > 0)
		g_string_append_len(message, buffer, count);
	J__WebView__internalJavaBridgeCall(env, this, _INTPTR(g_object_ref(request)), _JSTRING(message->str));
	if ((*env)->ExceptionCheck(env)) {
		(*env)->ExceptionDescribe(env);
		(*env)->ExceptionClear(env);
	}
	(*env)->DeleteLocalRef(env, this);
	g_string_free(message, TRUE);
}

struct java_bridge_answer {
	WebKitURISchemeRequest *request;
	char *answer;
};

static gboolean java_bridge_answer_cb(gpointer user_data)
{
	struct java_bridge_answer *answer = user_data;
	java_bridge_reply(answer->request, answer->answer);
	g_object_unref(answer->request);
	g_free(answer->answer);
	g_free(answer);
	return G_SOURCE_REMOVE;
}

JNIEXPORT void JNICALL Java_android_webkit_WebView_native_1finishJavaBridgeCall(JNIEnv *env, jobject this, jlong request, jstring answer)
{
	struct java_bridge_answer *data = g_new(struct java_bridge_answer, 1);
	const char *text = _CSTRING(answer);
	data->request = _PTR(request);
	data->answer = g_strdup(text);
	(*env)->ReleaseStringUTFChars(env, answer, text);
	g_idle_add(java_bridge_answer_cb, data); // the answer is given on the main thread
}

/* WebViewClient.shouldInterceptRequest(): ATL's web process extension (src/webext/atl_webext.c) asks over a socket
 * before each subresource request; the answer is WebView.internalShouldInterceptRequest(), called on the socket's
 * thread (Android calls shouldInterceptRequest() off the UI thread too). A response is kept until WebKit fetches
 * it from the atl-intercept: scheme, at the URL's counterpart there: <scheme>://<host>/<path> becomes
 * atl-intercept://<scheme>.<host>/<path>, so that what the response refers to relatively (a stylesheet's fonts, a
 * module's imports) resolves to atl-intercept: URLs of the same site, for which the scheme asks the app itself */
#define INTERCEPT_SCHEME "atl-intercept"
static GMutex intercept_lock;
static GHashTable *intercept_pages;     // page id -> weak global reference to the Java WebView
static GHashTable *intercept_responses; // atl-intercept: URL -> GBytes, as internalShouldInterceptRequest() returned it
static char *intercept_socket_path;

// the atl-intercept: URL of an http(s) URL, and back (NULL for any other URL)
static char *intercept_uri(const char *uri)
{
	const char *rest = strstr(uri, "://");
	return rest ? g_strdup_printf(INTERCEPT_SCHEME "://%.*s.%s", (int)(rest - uri), uri, rest + 3) : NULL;
}

static char *intercept_original_uri(const char *uri)
{
	const char *host = g_str_has_prefix(uri, INTERCEPT_SCHEME "://") ? uri + strlen(INTERCEPT_SCHEME "://") : NULL;
	const char *dot = host ? strchr(host, '.') : NULL;
	if (!dot || !((dot - host == 4 && !strncmp(host, "http", 4)) || (dot - host == 5 && !strncmp(host, "https", 5))))
		return NULL;
	return g_strdup_printf("%.*s://%s", (int)(dot - host), host, dot + 1);
}

// the app's answer for a subresource, NULL to load it from the network; the calling thread is attached to the VM
static GBytes *intercept_ask(JNIEnv *env, guint64 page_id, const char *uri, const char *method, const char *headers)
{
	(*env)->PushLocalFrame(env, 16);
	g_mutex_lock(&intercept_lock);
	jweak weak = g_hash_table_lookup(intercept_pages, GUINT_TO_POINTER(page_id));
	jobject this = weak ? (*env)->NewLocalRef(env, weak) : NULL;
	g_mutex_unlock(&intercept_lock);
	jbyteArray response = this ? J__WebView__internalShouldInterceptRequest(env, this, _JSTRING(uri), _JSTRING(method), _JSTRING(headers), JNI_FALSE) : NULL;
	if ((*env)->ExceptionCheck(env)) {
		(*env)->ExceptionDescribe(env);
		(*env)->ExceptionClear(env);
		response = NULL;
	}
	GBytes *bytes = NULL;
	if (response) {
		jsize length = (*env)->GetArrayLength(env, response);
		jbyte *data = (*env)->GetByteArrayElements(env, response, NULL);
		bytes = g_bytes_new(data, length);
		(*env)->ReleaseByteArrayElements(env, response, data, JNI_ABORT);
	}
	(*env)->PopLocalFrame(env, NULL);
	return bytes;
}

static void intercept_set_page(JNIEnv *env, WebKitWebView *webview, jobject this)
{
	g_mutex_lock(&intercept_lock);
	jweak old = g_hash_table_lookup(intercept_pages, GUINT_TO_POINTER(webkit_web_view_get_page_id(webview)));
	if (old)
		(*env)->DeleteWeakGlobalRef(env, old);
	g_hash_table_insert(intercept_pages, GUINT_TO_POINTER(webkit_web_view_get_page_id(webview)), (*env)->NewWeakGlobalRef(env, this));
	g_mutex_unlock(&intercept_lock);
}

static gboolean frame_scripts_reply(JNIEnv *env, const char *request, GOutputStream *out)
{
	(*env)->PushLocalFrame(env, 16);
	char **field = g_strsplit(request, "\t", 3);
	jobjectArray scripts = NULL;
	if (g_strv_length(field) == 3) {
		g_mutex_lock(&intercept_lock);
		jweak weak = g_hash_table_lookup(intercept_pages, GUINT_TO_POINTER(g_ascii_strtoull(field[0], NULL, 10)));
		jobject this = weak ? (*env)->NewLocalRef(env, weak) : NULL;
		g_mutex_unlock(&intercept_lock);
		scripts = this ? J__WebView__internalFrameScripts(env, this, _JSTRING(field[1]), field[2][0] == '1') : NULL;
		if ((*env)->ExceptionCheck(env)) {
			(*env)->ExceptionDescribe(env);
			(*env)->ExceptionClear(env);
			scripts = NULL;
		}
	}
	g_strfreev(field);
	g_autoptr(GString) reply = g_string_new(NULL);
	jsize count = scripts ? (*env)->GetArrayLength(env, scripts) : 0;
	g_string_append_printf(reply, "%d\n", count);
	for (jsize i = 0; i < count; i++) {
		jstring script = (*env)->GetObjectArrayElement(env, scripts, i);
		const char *chars = script ? (*env)->GetStringUTFChars(env, script, NULL) : NULL;
		g_string_append_printf(reply, "%zu\n%s", chars ? strlen(chars) : 0, chars ? chars : "");
		if (chars)
			(*env)->ReleaseStringUTFChars(env, script, chars);
	}
	(*env)->PopLocalFrame(env, NULL);
	return g_output_stream_write_all(out, reply->str, reply->len, NULL, NULL, NULL);
}

static gboolean intercept_connection_cb(GThreadedSocketService *service, GSocketConnection *connection, GObject *source, gpointer user_data)
{
	JNIEnv *env;
	(*jvm)->AttachCurrentThread(jvm, (void **)&env, NULL);
	g_autoptr(GDataInputStream) in = g_data_input_stream_new(g_io_stream_get_input_stream(G_IO_STREAM(connection)));
	GOutputStream *out = g_io_stream_get_output_stream(G_IO_STREAM(connection));
	char *line;
	while ((line = g_data_input_stream_read_line(in, NULL, NULL, NULL))) {
		/* "S\t<page id>\t<origin>\t<1 main frame/0>": the frame's scripts (see internalFrameScripts()), answered by
		 * "<count>\n" and count times "<length>\n<bytes>" */
		if (g_str_has_prefix(line, "S\t")) {
			gboolean ok = frame_scripts_reply(env, line + 2, out);
			g_free(line);
			if (!ok)
				break;
			continue;
		}
		g_autofree char *reply = NULL; // the thread stays attached: intercept_ask() frees its local references
		char **field = g_strsplit(line, "\t", 4);
		if (g_strv_length(field) == 4) {
			GBytes *bytes = intercept_ask(env, g_ascii_strtoull(field[0], NULL, 10), field[2], field[1], field[3]);
			if (bytes) {
				reply = intercept_uri(field[2]);
				g_mutex_lock(&intercept_lock);
				g_hash_table_replace(intercept_responses, g_strdup(reply), bytes);
				g_mutex_unlock(&intercept_lock);
			}
		}
		g_strfreev(field);
		g_free(line);
		g_autofree char *answer = g_strconcat(reply ? reply : "", "\n", NULL);
		if (!g_output_stream_write_all(out, answer, strlen(answer), NULL, NULL, NULL))
			break;
	}
	(*jvm)->DetachCurrentThread(jvm);
	return TRUE;
}

/* the response, as WebView.internalShouldInterceptRequest() wrote it: status code, reason phrase, content type
 * and "Name: value" header lines, an empty line, the data. Gives the lines of the head and the data. */
static char **intercept_parse(GBytes *bytes, GBytes **body)
{
	gsize size;
	const char *data = g_bytes_get_data(bytes, &size);
	// the end of the head: the empty line after the three fixed lines (whose third, the type, may be empty)
	const char *end = data;
	for (int i = 0; i < 3 && end; i++)
		end = memchr(end, '\n', size - (end - data)), end = end ? end + 1 : NULL;
	end = end ? g_strstr_len(end - 1, size - (end - 1 - data), "\n\n") : NULL;
	gsize head_length = end ? end - data : 0;
	g_autofree char *head = g_strndup(data, head_length);
	*body = g_bytes_new_from_bytes(bytes, end ? head_length + 2 : size, end ? size - head_length - 2 : 0);
	return g_strsplit(head, "\n", -1);
}

static void intercept_respond(WebKitURISchemeRequest *request, GBytes *bytes)
{
	if (!bytes) {
		g_autoptr(GError) error = g_error_new(G_IO_ERROR, G_IO_ERROR_NOT_FOUND, "no intercepted response");
		webkit_uri_scheme_request_finish_error(request, error);
		return;
	}
	g_autoptr(GBytes) body = NULL;
	char **line = intercept_parse(bytes, &body);
	g_bytes_unref(bytes);
	g_autoptr(GInputStream) stream = g_memory_input_stream_new_from_bytes(body);
	g_autoptr(WebKitURISchemeResponse) response = webkit_uri_scheme_response_new(stream, g_bytes_get_size(body));
	if (g_strv_length(line) >= 3) {
		webkit_uri_scheme_response_set_status(response, atoi(line[0]), line[1]);
		if (line[2][0])
			webkit_uri_scheme_response_set_content_type(response, line[2]);
		SoupMessageHeaders *headers = soup_message_headers_new(SOUP_MESSAGE_HEADERS_RESPONSE);
		for (char **header = line + 3; *header; header++) {
			char *colon = strchr(*header, ':');
			if (colon) {
				*colon = '\0';
				soup_message_headers_append(headers, *header, g_strstrip(colon + 1));
			}
		}
		/* on Android the response belongs to the URL the page asked for; here the scheme is another origin, which
		 * the page's fetch() and XMLHttpRequest may read only with this */
		if (!soup_message_headers_get_one(headers, "Access-Control-Allow-Origin"))
			soup_message_headers_append(headers, "Access-Control-Allow-Origin", "*");
		webkit_uri_scheme_response_set_http_headers(response, headers);
	}
	g_strfreev(line);
	webkit_uri_scheme_request_finish_with_response(request, response);
}

static void append_request_header(const char *name, const char *value, gpointer headers)
{
	g_string_append_printf(headers, "%s: %s\x1f", name, value);
}

/* an atl-intercept: URL that no answer of the app is kept for, e.g. one resolved relative to an intercepted
 * response: the app is asked for its http(s) URL, on a thread of its own */
struct intercept_question {
	WebKitURISchemeRequest *request;
	guint64 page_id;
	char *uri;
	char *method;
	GString *headers;
};

static void intercept_question_free(struct intercept_question *question)
{
	g_object_unref(question->request);
	g_free(question->uri);
	g_free(question->method);
	g_string_free(question->headers, TRUE);
	g_free(question);
}

static void intercept_ask_thread(GTask *task, gpointer source, gpointer task_data, GCancellable *cancellable)
{
	struct intercept_question *question = task_data;
	JNIEnv *env;
	(*jvm)->AttachCurrentThread(jvm, (void **)&env, NULL);
	GBytes *bytes = intercept_ask(env, question->page_id, question->uri, question->method, question->headers->str);
	(*jvm)->DetachCurrentThread(jvm);
	g_task_return_pointer(task, bytes, (GDestroyNotify)g_bytes_unref);
}

static void intercept_asked(GObject *source, GAsyncResult *result, gpointer user_data)
{
	struct intercept_question *question = g_task_get_task_data(G_TASK(result));
	intercept_respond(question->request, g_task_propagate_pointer(G_TASK(result), NULL));
}

// WebKit's handler of the atl-intercept: scheme
static void intercept_request_cb(WebKitURISchemeRequest *request, gpointer user_data)
{
	gpointer key, bytes = NULL;
	g_mutex_lock(&intercept_lock);
	if (g_hash_table_steal_extended(intercept_responses, webkit_uri_scheme_request_get_uri(request), &key, &bytes))
		g_free(key);
	g_mutex_unlock(&intercept_lock);
	if (bytes) {
		intercept_respond(request, bytes);
		return;
	}
	g_autofree char *uri = intercept_original_uri(webkit_uri_scheme_request_get_uri(request));
	if (!uri) {
		intercept_respond(request, NULL);
		return;
	}
	struct intercept_question *question = g_new0(struct intercept_question, 1);
	question->request = g_object_ref(request);
	question->page_id = webkit_web_view_get_page_id(webkit_uri_scheme_request_get_web_view(request));
	question->uri = g_steal_pointer(&uri);
	question->method = g_strdup(webkit_uri_scheme_request_get_http_method(request) ?: "GET");
	question->headers = g_string_new(NULL);
	if (webkit_uri_scheme_request_get_http_headers(request))
		soup_message_headers_foreach(webkit_uri_scheme_request_get_http_headers(request), append_request_header, question->headers);
	GTask *task = g_task_new(NULL, NULL, intercept_asked, NULL);
	g_task_set_task_data(task, question, (GDestroyNotify)intercept_question_free);
	g_task_run_in_thread(task, intercept_ask_thread);
	g_object_unref(task);
}

static void intercept_remove_socket(void)
{
	g_unlink(intercept_socket_path);
	g_autofree char *dir = g_path_get_dirname(intercept_socket_path);
	g_rmdir(dir);
}

/* before the web process starts: it loads the extension with the socket's path */
static void intercept_setup(WebKitWebContext *web_context)
{
	intercept_pages = g_hash_table_new(NULL, NULL);
	intercept_responses = g_hash_table_new_full(g_str_hash, g_str_equal, g_free, (GDestroyNotify)g_bytes_unref);
	/* in the app's own cache directory: the Flatpak portal exposes only the app's directories to the web
	 * process's sandbox */
	g_autofree char *dir = g_strdup_printf("%s/atl-webext-%d", g_get_user_cache_dir(), getpid());
	g_mkdir_with_parents(dir, 0700);
	intercept_socket_path = g_build_filename(dir, "s", NULL);
	g_unlink(intercept_socket_path);
	g_autoptr(GSocketAddress) address = g_unix_socket_address_new(intercept_socket_path);
	GSocketService *service = g_threaded_socket_service_new(-1);
	g_autoptr(GError) error = NULL;
	if (!g_socket_listener_add_address(G_SOCKET_LISTENER(service), address, G_SOCKET_TYPE_STREAM, G_SOCKET_PROTOCOL_DEFAULT, NULL, NULL, &error)) {
		g_warning("WebView: no shouldInterceptRequest(): %s", error->message);
		g_object_unref(service);
		return;
	}
	atexit(intercept_remove_socket);
	g_signal_connect(service, "run", G_CALLBACK(intercept_connection_cb), NULL);
	g_socket_service_start(service);
	webkit_web_context_add_path_to_sandbox(web_context, dir, FALSE);
	char *webext_dir = atl_install_path(ATL_WEBEXT_DIR);
	webkit_web_context_set_web_process_extensions_directory(web_context, webext_dir);
	g_free(webext_dir);
	webkit_web_context_set_web_process_extensions_initialization_user_data(web_context, g_variant_new_string(intercept_socket_path));
	webkit_web_context_register_uri_scheme(web_context, INTERCEPT_SCHEME, intercept_request_cb, NULL, NULL);
	webkit_security_manager_register_uri_scheme_as_cors_enabled(webkit_web_context_get_security_manager(web_context), INTERCEPT_SCHEME);
	webkit_security_manager_register_uri_scheme_as_secure(webkit_web_context_get_security_manager(web_context), INTERCEPT_SCHEME);
}

/* The part of WebKit's back-forward list that is this WebView's history (WebView.canGoBackOrForward()): a parked
 * WebKitWebView (park_web_view()) still has the pages of the View it served before, and WebKit can't remove entries
 * for WebView.clearHistory(). "atl-history-floor" is the oldest entry the View may go back to (with
 * "atl-history-floor-excl" set: the first one after it), "atl-history-ceiling" the newest one it may go forward to,
 * NULL for no limit. */
static void history_set_floor(WebKitWebView *web_view, WebKitBackForwardListItem *item, gboolean exclusive)
{
	g_object_set_data_full(G_OBJECT(web_view), "atl-history-floor", item ? g_object_ref(item) : NULL, item ? g_object_unref : NULL);
	g_object_set_data(G_OBJECT(web_view), "atl-history-floor-excl", GINT_TO_POINTER(exclusive));
}

static void history_set_ceiling(WebKitWebView *web_view, WebKitBackForwardListItem *item)
{
	g_object_set_data_full(G_OBJECT(web_view), "atl-history-ceiling", item ? g_object_ref(item) : NULL, item ? g_object_unref : NULL);
}

static WebKitBackForwardListItem *history_current(WebKitWebView *web_view)
{
	WebKitBackForwardList *list = webkit_web_view_get_back_forward_list(web_view);
	WebKitBackForwardListItem *current = webkit_back_forward_list_get_current_item(list);
	if (current == g_object_get_data(G_OBJECT(web_view), "atl-history-floor") &&
	    g_object_get_data(G_OBJECT(web_view), "atl-history-floor-excl"))
		return NULL;
	return current;
}

/* Scan once in each direction for a snapshot. A single-step query only
 * examines the requested distance. Never negate a caller's INT_MIN. */
static gint history_extent(WebKitWebView *view, gint direction, gint maximum)
{
	WebKitBackForwardList *list = webkit_web_view_get_back_forward_list(view);
	WebKitBackForwardListItem *limit = g_object_get_data(G_OBJECT(view), direction < 0 ? "atl-history-floor" : "atl-history-ceiling");
	gboolean exclusive = direction < 0 && g_object_get_data(G_OBJECT(view), "atl-history-floor-excl");
	WebKitBackForwardListItem *item = history_current(view);
	gint count = 0;
	while (item && item != limit && count < maximum) {
		item = webkit_back_forward_list_get_nth_item(list, direction * (count + 1));
		if (!item || (item == limit && exclusive))
			break;
		count++;
	}
	return count;
}

static WebKitBackForwardListItem *history_target(WebKitWebView *view, gint steps)
{
	WebKitBackForwardListItem *current = history_current(view);
	if (!current || steps == 0)
		return current;
	WebKitBackForwardList *list = webkit_web_view_get_back_forward_list(view);
	if (steps == G_MININT || (guint)ABS(steps) >= webkit_back_forward_list_get_length(list))
		return NULL;
	if (g_object_get_data(G_OBJECT(view), steps < 0 ? "atl-history-floor" : "atl-history-ceiling") &&
	    history_extent(view, steps < 0 ? -1 : 1, ABS(steps)) != ABS(steps))
		return NULL;
	return webkit_back_forward_list_get_nth_item(list, steps);
}

/* WebView.postUrl(): "atl-post" is how far the POST got, "atl-post-script" the script that submits the form */
enum { POST_NONE, POST_REQUESTED, POST_FORM_PAGE, POST_SUBMITTED };

static void post_set_stage(WebKitWebView *web_view, int stage)
{
	WebKitUserScript *script = g_object_get_data(G_OBJECT(web_view), "atl-post-script");
	if (stage != POST_REQUESTED && stage != POST_FORM_PAGE && script) {
		webkit_user_content_manager_remove_script(webkit_web_view_get_user_content_manager(web_view), script);
		g_object_set_data(G_OBJECT(web_view), "atl-post-script", NULL);
	}
	g_object_set_data(G_OBJECT(web_view), "atl-post", GINT_TO_POINTER(stage));
}

/* A load of the app (loadUrl(), loadData*(), reload(), postUrl()): Chromium (AwContentBrowserClient::
 * ShouldOverrideUrlLoading()) does not offer application-initiated navigations to shouldOverrideUrlLoading()
 * unless they are a redirect. WebKit's navigation action does not say who started it, so the app's load is marked
 * until its own policy decision (or its start, if WebKit asks none) */
static void app_load_begin(WebKitWebView *web_view)
{
	g_object_set_data(G_OBJECT(web_view), "atl-main-frame-load", NULL);
	g_object_set_data(G_OBJECT(web_view), "atl-reload", NULL);
	g_object_set_data(G_OBJECT(web_view), "atl-app-load", GINT_TO_POINTER(1));
	g_object_set_data(G_OBJECT(web_view), "atl-data-pending", NULL);
}

static gboolean app_load_take(WebKitWebView *web_view)
{
	gboolean app_load = GPOINTER_TO_INT(g_object_get_data(G_OBJECT(web_view), "atl-app-load"));
	g_object_set_data(G_OBJECT(web_view), "atl-app-load", NULL);
	return app_load;
}

static void cancel_pending_load(WebKitWebView *view)
{
	g_object_set_data(G_OBJECT(view), "atl-main-frame-load", NULL);
	g_object_set_data(G_OBJECT(view), "atl-reload", NULL);
	g_object_set_data(G_OBJECT(view), "atl-data-pending", NULL);
	post_set_stage(view, POST_NONE);
	app_load_take(view);
}

/* The app's load of a main frame document: as Chromium does for any request, the app's WebViewClient is asked first
 * (shouldInterceptRequest() with isForMainFrame(), on a thread of its own) and its response is shown with the URL
 * as the document's own, so the page keeps the app's origin (e.g. https://localhost of Capacitor and
 * WebViewAssetLoader apps); without a response the URL is loaded as usual. WebKit takes the main document only as
 * data with a type and charset: the status and headers of the app's response are not the page's. */
struct main_frame_load {
	WebKitWebView *web_view;
	WebKitURIRequest *request;
	jobject this; // global reference
	char *method;
	char *headers;
	GBytes *response;
};

static void main_frame_load_free(struct main_frame_load *load)
{
	JNIEnv *env = get_jni_env();
	(*env)->DeleteGlobalRef(env, load->this);
	g_object_unref(load->web_view);
	g_object_unref(load->request);
	g_free(load->method);
	g_free(load->headers);
	if (load->response)
		g_bytes_unref(load->response);
	g_free(load);
}

static void main_frame_ask(GTask *task, gpointer source, gpointer task_data, GCancellable *cancellable)
{
	struct main_frame_load *load = task_data;
	JNIEnv *env;
	(*jvm)->AttachCurrentThread(jvm, (void **)&env, NULL);
	(*env)->PushLocalFrame(env, 16);
	jbyteArray response = J__WebView__internalShouldInterceptRequest(env, load->this, _JSTRING(webkit_uri_request_get_uri(load->request)), _JSTRING(load->method), _JSTRING(load->headers), JNI_TRUE);
	if ((*env)->ExceptionCheck(env)) {
		(*env)->ExceptionDescribe(env);
		(*env)->ExceptionClear(env);
		response = NULL;
	}
	if (response) {
		jsize length = (*env)->GetArrayLength(env, response);
		jbyte *bytes = (*env)->GetByteArrayElements(env, response, NULL);
		load->response = g_bytes_new(bytes, length);
		(*env)->ReleaseByteArrayElements(env, response, bytes, JNI_ABORT);
	}
	(*env)->PopLocalFrame(env, NULL);
	(*jvm)->DetachCurrentThread(jvm);
	g_task_return_boolean(task, TRUE);
}

static void main_frame_answered(GObject *source, GAsyncResult *result, gpointer user_data)
{
	struct main_frame_load *load = g_task_get_task_data(G_TASK(result));
	// The task owns load until this callback returns. A stop, replacement
	// navigation or recycled widget invalidates the borrowed pointer.
	if (g_object_get_data(G_OBJECT(load->web_view), "atl-main-frame-load") != load)
		return;
	app_load_begin(load->web_view);
	if (!load->response) {
		webkit_web_view_load_request(load->web_view, load->request);
		return;
	}
	g_autoptr(GBytes) body = NULL;
	char **line = intercept_parse(load->response, &body);
	// the type line is "<mime type>[; charset=<encoding>]", see internalShouldInterceptRequest()
	g_autofree char *mime_type = NULL;
	g_autofree char *charset = NULL;
	if (g_strv_length(line) >= 3 && line[2][0]) {
		char *parameters = strchr(line[2], ';');
		mime_type = g_strstrip(g_strndup(line[2], parameters ? parameters - line[2] : strlen(line[2])));
		char *charset_start = parameters ? strstr(parameters, "charset=") : NULL;
		if (charset_start)
			charset = g_strstrip(g_strdup(charset_start + strlen("charset=")));
	}
	g_strfreev(line);
	webkit_web_view_load_bytes(load->web_view, body, mime_type ? mime_type : "text/html", charset, webkit_uri_request_get_uri(load->request));
}

static void load_request(JNIEnv *env, jobject this, WebKitWebView *web_view, WebKitURIRequest *request)
{
	cancel_pending_load(web_view);
	const char *uri = webkit_uri_request_get_uri(request);
	if (!intercept_pages || !(g_str_has_prefix(uri, "http:") || g_str_has_prefix(uri, "https:"))) {
		app_load_begin(web_view);
		webkit_web_view_load_request(web_view, request);
		return;
	}
	struct main_frame_load *load = g_new0(struct main_frame_load, 1);
	load->web_view = g_object_ref(web_view);
	load->request = g_object_ref(request);
	load->this = (*env)->NewGlobalRef(env, this);
	load->method = g_strdup(webkit_uri_request_get_http_method(request) ?: "GET");
	GString *headers = g_string_new(NULL);
	if (webkit_uri_request_get_http_headers(request))
		soup_message_headers_foreach(webkit_uri_request_get_http_headers(request), append_request_header, headers);
	load->headers = g_string_free(headers, FALSE);
	g_object_set_data(G_OBJECT(web_view), "atl-main-frame-load", load);
	GTask *task = g_task_new(NULL, NULL, main_frame_answered, NULL);
	g_task_set_task_data(task, load, (GDestroyNotify)main_frame_load_free);
	g_task_run_in_thread(task, main_frame_ask);
	g_object_unref(task);
}

/* The page of WebView.loadDataWithBaseURL() (not a data: base URL): Chromium's history entry has the data (a data:
 * URL, NavigationEntry DataURLAsString), so reload() shows it again. WebKit's data load has no history entry
 * (WebPageProxy::loadData(): SessionHistoryVisibility::Hidden, DocumentLoader::urlForHistory()) and reload()
 * loads the base URL (FrameLoader::reload() has no substitute data). So the data of the page shown is kept with the
 * WebKitWebView ("atl-data", from the commit of its load to the commit of the next one); "atl-data-pending" is
 * the one of the app's load until it commits. */
struct data_load {
	GBytes *data;
	char *mime_type;
	char *base_url;
	char *history_url; // Chromium's virtual URL: WebView.getUrl()
	char *entry_url; // Chromium's NavigationEntry URL: WebView.getOriginalUrl()
	char *uri; // WebKit's URI of the page once committed
};

static void data_load_free(struct data_load *load)
{
	g_bytes_unref(load->data);
	g_free(load->mime_type);
	g_free(load->base_url);
	g_free(load->history_url);
	g_free(load->entry_url);
	g_free(load->uri);
	g_free(load);
}

static struct data_load *data_load_copy(struct data_load *load)
{
	struct data_load *copy = g_new(struct data_load, 1);
	*copy = (struct data_load){g_bytes_ref(load->data), g_strdup(load->mime_type), g_strdup(load->base_url), g_strdup(load->history_url), g_strdup(load->entry_url), NULL};
	return copy;
}

// the data of the page shown, NULL if it is not one of loadDataWithBaseURL()
static struct data_load *data_load_shown(WebKitWebView *web_view)
{
	return g_object_get_data(G_OBJECT(web_view), "atl-data");
}

// the app's load (app_load_begin()), and with a data load: its data until it commits
static void data_load_start(WebKitWebView *web_view, struct data_load *load)
{
	g_object_set_data_full(G_OBJECT(web_view), "atl-data-pending", load, load ? (GDestroyNotify)data_load_free : NULL);
	if (load)
		webkit_web_view_load_bytes(web_view, load->data, load->mime_type, "utf-8", load->base_url);
}

static void dispatch_load_event(WebKitWebView *web_view, WebKitLoadEvent load_event, gboolean same_document)
{
	WrapperWidget *wrapper = WRAPPER_WIDGET(web_view_wrapper(GTK_WIDGET(web_view)));
	if (!wrapper)
		return;
	// the app's load started without a policy decision (e.g. loadData*()): later navigations are the page's
	if (load_event == WEBKIT_LOAD_STARTED)
		app_load_take(web_view);
	// the page committed is the data load's, or another one (see struct data_load)
	if (load_event == WEBKIT_LOAD_COMMITTED) {
		struct data_load *pending = g_object_steal_data(G_OBJECT(web_view), "atl-data-pending");
		if (pending)
			pending->uri = g_strdup(webkit_web_view_get_uri(web_view));
		g_object_set_data_full(G_OBJECT(web_view), "atl-data", pending, pending ? (GDestroyNotify)data_load_free : NULL);
	}
	JNIEnv *env = get_jni_env();
	jobject this = webview_jobject(env, wrapper);
	if (!this)
		return;
	// a new web process (process swap) may have given the page another id
	if (load_event == WEBKIT_LOAD_COMMITTED)
		intercept_set_page(env, web_view, this);
	/* a new entry replaced the forward entries that clearHistory() left in WebKit's list (NavigationController
	 * PruneAllButLastCommitted() drops them on Android) */
	if (load_event == WEBKIT_LOAD_COMMITTED && webkit_back_forward_list_get_current_item(webkit_web_view_get_back_forward_list(web_view)) != g_object_get_data(G_OBJECT(web_view), "atl-history-ceiling"))
		history_set_ceiling(web_view, NULL);
	/* WebView.postUrl(): one load for the app (onPageStarted() of the form page, the rest from the POST) */
	int post = GPOINTER_TO_INT(g_object_get_data(G_OBJECT(web_view), "atl-post"));
	gboolean hidden = (post == POST_REQUESTED || post == POST_FORM_PAGE) ? load_event != WEBKIT_LOAD_STARTED : post == POST_SUBMITTED;
	// the form page may still finish after the submission was decided; the POST's own load starts after that
	if (post == POST_SUBMITTED && load_event == WEBKIT_LOAD_STARTED)
		post_set_stage(web_view, POST_NONE);
	if (!hidden) {
		const char *uri = webkit_web_view_get_uri(web_view);
		struct data_load *load = data_load_shown(web_view);
		if (load && !g_strcmp0(uri, load->uri))
			uri = load->history_url;
		jstring url = uri ? _JSTRING(uri) : NULL;
		if (load_event == WEBKIT_LOAD_COMMITTED || same_document) {
			gboolean reload = !same_document && g_object_steal_data(G_OBJECT(web_view), "atl-reload") != NULL;
			J__WebView__internalUpdateVisitedHistory(env, this, url, reload);
		}
		if (!(*env)->ExceptionCheck(env) && load_event != WEBKIT_LOAD_COMMITTED)
			J__WebView__internalLoadChanged(env, this, load_event, url);
		if (url)
			(*env)->DeleteLocalRef(env, url);
	}
	(*env)->DeleteLocalRef(env, this);
}

static void web_view_load_changed(WebKitWebView *web_view, WebKitLoadEvent load_event, gpointer user_data)
{
	dispatch_load_event(web_view, load_event, FALSE);
}

/* same-document navigations (e.g. only the fragment changed) don't emit load-changed, but Android still calls onPageFinished */
static void web_view_uri_changed(WebKitWebView *web_view, GParamSpec *pspec, gpointer user_data)
{
	if (!webkit_web_view_is_loading(web_view) && history_current(web_view))
		dispatch_load_event(web_view, WEBKIT_LOAD_FINISHED, TRUE);
}

static void web_view_title_changed(WebKitWebView *view, GParamSpec *pspec, WrapperWidget *wrapper)
{
	const char *title = webkit_web_view_get_title(view);
	if (!title || g_object_get_data(G_OBJECT(view), "atl-post"))
		return;
	JNIEnv *env = get_jni_env();
	jobject this = webview_jobject(env, wrapper);
	if (!this)
		return;
	jstring value = _JSTRING(title);
	J__WebView__internalTitleChanged(env, this, value);
	(*env)->DeleteLocalRef(env, value);
	(*env)->DeleteLocalRef(env, this);
}

static void notify_renderer(WrapperWidget *wrapper, jint event)
{
	JNIEnv *env = get_jni_env();
	if ((*env)->PushLocalFrame(env, 4) != JNI_OK)
		return;
	jobject this = webview_jobject(env, wrapper);
	if (this) {
		jclass cls = (*env)->GetObjectClass(env, this);
		jmethodID method = (*env)->GetMethodID(env, cls, "internalRendererEvent", "(I)V");
		if (method)
			(*env)->CallVoidMethod(env, this, method, event);
	}
	(*env)->PopLocalFrame(env, NULL);
}

static void renderer_responsiveness_changed(WebKitWebView *view, GParamSpec *pspec, WrapperWidget *wrapper)
{
	notify_renderer(wrapper, webkit_web_view_get_is_web_process_responsive(view) ? 1 : 2);
}

static void renderer_terminated(WebKitWebView *view, WebKitWebProcessTerminationReason reason, WrapperWidget *wrapper)
{
	notify_renderer(wrapper, reason == WEBKIT_WEB_PROCESS_CRASHED ? 4 : 3);
}

JNIEXPORT jboolean JNICALL Java_android_webkit_WebView_native_1terminateRenderer(JNIEnv *env, jclass cls, jlong widget)
{
	WebKitWebView *view = _PTR(widget);
	if (!WEBKIT_IS_WEB_VIEW(view) || g_object_get_data(G_OBJECT(view), "atl-parked"))
		return JNI_FALSE;
	webkit_web_view_terminate_web_process(view);
	return JNI_TRUE;
}

static void web_view_favicon_changed(WebKitWebView *view, GParamSpec *pspec, WrapperWidget *wrapper)
{
	GdkTexture *texture = webkit_web_view_get_favicon(view);
	const char *uri = webkit_web_view_get_uri(view);
	if (!texture || !uri || g_object_get_data(G_OBJECT(view), "atl-post"))
		return;
	// Page-controlled icons must not cause an unbounded encode/decode on the UI thread.
	if (gdk_texture_get_width(texture) > 512 || gdk_texture_get_height(texture) > 512)
		return;
	JNIEnv *env = get_jni_env();
	if ((*env)->PushLocalFrame(env, 4) != JNI_OK)
		return;
	jobject this = webview_jobject(env, wrapper);
	if (this) {
		jclass cls = (*env)->GetObjectClass(env, this);
		jmethodID deliver = (*env)->GetMethodID(env, cls, "internalFaviconChanged", "(Ljava/lang/String;[B)V");
		g_autoptr(GBytes) png = gdk_texture_save_to_png_bytes(texture);
		if (deliver && png) {
			gsize len = 0;
			const jbyte *bytes = g_bytes_get_data(png, &len);
			jbyteArray data = (*env)->NewByteArray(env, len);
			if (data) {
				(*env)->SetByteArrayRegion(env, data, 0, len, bytes);
				(*env)->CallVoidMethod(env, this, deliver, _JSTRING(uri), data);
			}
		}
	}
	(*env)->PopLocalFrame(env, NULL);
}

// A WebChromeClient may retain its result and complete it asynchronously.
// Give Java an opaque id, never a WebKit pointer. The table is GTK-thread only.
struct pending_dialog {
	WebKitWebView *view;
	WebKitScriptDialog *dialog;
};
static GHashTable *dialogs;
static guint next_dialog;

static void dialog_view_gone(gpointer key, GObject *view)
{
	struct pending_dialog *pending = g_hash_table_lookup(dialogs, key);
	if (pending) {
		g_hash_table_remove(dialogs, key);
		webkit_script_dialog_unref(pending->dialog);
		g_free(pending);
	}
}

static jstring webview_utf8_string(JNIEnv *env, const char *value)
{
	if (!value)
		return NULL;
	glong length;
	g_autofree gunichar2 *chars = g_utf8_to_utf16(value, -1, NULL, &length, NULL);
	return chars ? (*env)->NewString(env, chars, length) : NULL;
}

static gboolean script_dialog_cb(WebKitWebView *view, WebKitScriptDialog *dialog, WrapperWidget *wrapper)
{
	JNIEnv *env = get_jni_env();
	if ((*env)->PushLocalFrame(env, 8) != JNI_OK)
		return FALSE;
	jobject this = webview_jobject(env, wrapper);
	gboolean handled = FALSE;
	if (this) {
		jclass cls = (*env)->GetObjectClass(env, this);
		jmethodID deliver = (*env)->GetMethodID(env, cls, "internalScriptDialog",
		                                       "(JILjava/lang/String;Ljava/lang/String;Ljava/lang/String;)Z");
		if (deliver) {
			if (!dialogs)
				dialogs = g_hash_table_new(g_direct_hash, g_direct_equal);
			do { next_dialog++; } while (!next_dialog || g_hash_table_contains(dialogs, GUINT_TO_POINTER(next_dialog)));
			guint id = next_dialog;
			WebKitScriptDialogType kind = webkit_script_dialog_get_dialog_type(dialog);
			jstring url = webview_utf8_string(env, webkit_web_view_get_uri(view));
			jstring message = webview_utf8_string(env, webkit_script_dialog_get_message(dialog));
			jstring initial = kind == WEBKIT_SCRIPT_DIALOG_PROMPT ?
			                  webview_utf8_string(env, webkit_script_dialog_prompt_get_default_text(dialog)) : NULL;
			handled = (*env)->CallBooleanMethod(env, this, deliver, (jlong)id, (jint)kind, url, message, initial);
			if (handled && !(*env)->ExceptionCheck(env) && !g_object_get_data(G_OBJECT(view), "atl-parked")) {
				struct pending_dialog *pending = g_new(struct pending_dialog, 1);
				pending->view = view;
				pending->dialog = webkit_script_dialog_ref(dialog);
				g_hash_table_insert(dialogs, GUINT_TO_POINTER(id), pending);
				g_object_weak_ref(G_OBJECT(view), dialog_view_gone, GUINT_TO_POINTER(id));
			}
		}
	}
	(*env)->PopLocalFrame(env, NULL);
	return handled;
}

static void finish_script_dialog(JNIEnv *env, jlong id, jboolean confirmed, jstring value)
{
	gpointer key = GUINT_TO_POINTER((guint)id);
	struct pending_dialog *pending = dialogs ? g_hash_table_lookup(dialogs, key) : NULL;
	if (!pending)
		return;
	g_hash_table_remove(dialogs, key);
	g_object_weak_unref(G_OBJECT(pending->view), dialog_view_gone, key);
	WebKitScriptDialog *dialog = pending->dialog;
	WebKitScriptDialogType kind = webkit_script_dialog_get_dialog_type(dialog);
	if (kind == WEBKIT_SCRIPT_DIALOG_CONFIRM || kind == WEBKIT_SCRIPT_DIALOG_BEFORE_UNLOAD_CONFIRM)
		webkit_script_dialog_confirm_set_confirmed(dialog, confirmed);
	else if (kind == WEBKIT_SCRIPT_DIALOG_PROMPT && confirmed && value) {
		const jchar *chars = (*env)->GetStringChars(env, value, NULL);
		if (chars) {
			g_autofree gchar *utf8 = g_utf16_to_utf8(chars, (*env)->GetStringLength(env, value), NULL, NULL, NULL);
			(*env)->ReleaseStringChars(env, value, chars);
			if (utf8)
				webkit_script_dialog_prompt_set_text(dialog, utf8);
		}
	}
	webkit_script_dialog_close(dialog);
	webkit_script_dialog_unref(dialog);
	g_free(pending);
}

JNIEXPORT void JNICALL Java_android_webkit_WebView_native_1finishScriptDialog(JNIEnv *env, jclass cls, jlong id, jboolean confirmed, jstring value)
{
	finish_script_dialog(env, id, confirmed, value);
}

/* Android's WebView has no context menu of its own: a right click only reaches the page (contextmenu
 * event). Keep WebKit's menu where Android shows its text actions instead (editable text, a selection). */
static gboolean context_menu_cb(WebKitWebView *web_view, WebKitContextMenu *context_menu, WebKitHitTestResult *hit_test_result, gpointer user_data)
{
	return !webkit_hit_test_result_context_is_editable(hit_test_result) && !webkit_hit_test_result_context_is_selection(hit_test_result);
}

/* WebView.getHitTestResult(): Chromium keeps the data of the last hit test (AwContents.mPossiblyStaleHitTestData),
 * here that is the element under the pointer */
static void mouse_target_changed_cb(WebKitWebView *web_view, WebKitHitTestResult *hit_test_result, guint modifiers, WrapperWidget *wrapper)
{
	JNIEnv *env = get_jni_env();
	jobject this = webview_jobject(env, wrapper);
	if (!this)
		return;
	const char *link = webkit_hit_test_result_context_is_link(hit_test_result) ? webkit_hit_test_result_get_link_uri(hit_test_result) : NULL;
	const char *label = link ? webkit_hit_test_result_get_link_label(hit_test_result) : NULL;
	const char *image = webkit_hit_test_result_context_is_image(hit_test_result) ? webkit_hit_test_result_get_image_uri(hit_test_result) : NULL;
	jstring jlink = link ? _JSTRING(link) : NULL;
	jstring jlabel = label ? _JSTRING(label) : NULL;
	jstring jimage = image ? _JSTRING(image) : NULL;
	J__WebView__internalHitTest(env, this, jlink, jlabel, jimage, !!webkit_hit_test_result_context_is_editable(hit_test_result));
	if ((*env)->ExceptionCheck(env)) {
		(*env)->ExceptionDescribe(env);
		(*env)->ExceptionClear(env);
	}
	if (jlink)
		(*env)->DeleteLocalRef(env, jlink);
	if (jlabel)
		(*env)->DeleteLocalRef(env, jlabel);
	if (jimage)
		(*env)->DeleteLocalRef(env, jimage);
	(*env)->DeleteLocalRef(env, this);
}

// WebView.FindListener: the result of findAllAsync()/findNext()
static void find_result(WrapperWidget *wrapper, guint match_count)
{
	JNIEnv *env = get_jni_env();
	jobject this = webview_jobject(env, wrapper);
	if (!this)
		return;
	J__WebView__internalFindResult(env, this, match_count);
	if ((*env)->ExceptionCheck(env)) {
		(*env)->ExceptionDescribe(env);
		(*env)->ExceptionClear(env);
	}
	(*env)->DeleteLocalRef(env, this);
}

static void found_text_cb(WebKitFindController *find_controller, guint match_count, WrapperWidget *wrapper)
{
	find_result(wrapper, match_count);
}

static void failed_to_find_text_cb(WebKitFindController *find_controller, WrapperWidget *wrapper)
{
	find_result(wrapper, 0);
}

static gboolean decide_policy(WebKitWebView *web_view, WebKitPolicyDecision *decision, WebKitPolicyDecisionType type, WrapperWidget *wrapper)
{
	if (type == WEBKIT_POLICY_DECISION_TYPE_NAVIGATION_ACTION) {
		WebKitNavigationPolicyDecision *nav = WEBKIT_NAVIGATION_POLICY_DECISION(decision);
		WebKitNavigationAction *action = webkit_navigation_policy_decision_get_navigation_action(nav);
		WebKitURIRequest *request = webkit_navigation_action_get_request(action);
		const gchar *uri = webkit_uri_request_get_uri(request);
		WebKitNavigationType navigation = webkit_navigation_action_get_navigation_type(action);
		if (navigation == WEBKIT_NAVIGATION_TYPE_RELOAD)
			g_object_set_data(G_OBJECT(web_view), "atl-reload", GINT_TO_POINTER(1));
		gboolean gesture = webkit_navigation_action_is_user_gesture(action);
		if (gesture)
			g_object_set_data(G_OBJECT(web_view), "atl-main-frame-load", NULL);
		/* goBack()/goForward() of the app: Chromium does not ask shouldOverrideUrlLoading() for history
		 * navigations (PAGE_TRANSITION_FORWARD_BACK) */
		if (navigation == WEBKIT_NAVIGATION_TYPE_BACK_FORWARD) {
			g_object_set_data(G_OBJECT(web_view), "atl-main-frame-load", NULL);
			g_object_set_data(G_OBJECT(web_view), "atl-reload", NULL);
			webkit_policy_decision_use(decision);
			return TRUE;
		}
		/* WebView.postUrl(): the form page was the app's load, its submission is the POST of that same load; any
		 * other navigation ends the postUrl() */
		int post = GPOINTER_TO_INT(g_object_get_data(G_OBJECT(web_view), "atl-post"));
		if (post && webkit_navigation_action_get_navigation_type(action) == WEBKIT_NAVIGATION_TYPE_FORM_SUBMITTED) {
			post_set_stage(web_view, POST_SUBMITTED);
			webkit_policy_decision_use(decision);
			return TRUE;
		}
		post_set_stage(web_view, post == POST_REQUESTED ? POST_FORM_PAGE : POST_NONE);

		/* AwContentBrowserClient::ShouldOverrideUrlLoading(): only GETs can be overridden, and the app's own
		 * navigations only when they are a redirect */
		gboolean redirect = webkit_navigation_action_is_redirect(action);
		gboolean app_load = !redirect && app_load_take(web_view);
		const gchar *method = webkit_uri_request_get_http_method(request);
		if (app_load || (method && strcmp(method, "GET") != 0)) {
			webkit_policy_decision_use(decision);
			return TRUE;
		}

		JNIEnv *env = get_jni_env();
		jobject this = webview_jobject(env, wrapper);
		// a page without its WebView doesn't navigate anywhere
		jstring url = uri ? _JSTRING(uri) : NULL;
		jboolean result = this ? J__WebView__internalShouldOverrideUrlLoading(env, this, url, redirect, gesture) : JNI_TRUE;
		if (url)
			(*env)->DeleteLocalRef(env, url);
		if (this)
			(*env)->DeleteLocalRef(env, this);
		if (result) {
			g_object_set_data(G_OBJECT(web_view), "atl-reload", NULL);
			post_set_stage(web_view, POST_NONE);
			webkit_policy_decision_ignore(decision);
		} else
			webkit_policy_decision_use(decision);
		return result;
	}
	/* a response WebKit can't show, or one to be saved (Content-Disposition: attachment), is a download: as in
	 * Chromium it goes to the app's DownloadListener (WebView.setDownloadListener()) and isn't loaded */
	if (type == WEBKIT_POLICY_DECISION_TYPE_RESPONSE) {
		WebKitResponsePolicyDecision *response_decision = WEBKIT_RESPONSE_POLICY_DECISION(decision);
		WebKitURIResponse *response = webkit_response_policy_decision_get_response(response_decision);
		SoupMessageHeaders *headers = webkit_uri_response_get_http_headers(response);
		const char *disposition = headers ? soup_message_headers_get_one(headers, "Content-Disposition") : NULL;
		if (webkit_response_policy_decision_is_mime_type_supported(response_decision) && !(disposition && g_ascii_strncasecmp(disposition, "attachment", strlen("attachment")) == 0))
			return FALSE;
		JNIEnv *env = get_jni_env();
		jobject this = webview_jobject(env, wrapper);
		if (this) {
			J__WebView__internalDownloadStart(env, this, _JSTRING(webkit_uri_response_get_uri(response)), disposition ? _JSTRING(disposition) : NULL, _JSTRING(webkit_uri_response_get_mime_type(response)), webkit_uri_response_get_content_length(response));
			(*env)->DeleteLocalRef(env, this);
		}
		webkit_policy_decision_ignore(decision);
		return TRUE;
	}
	return FALSE;
}

/* messages from the JavaScript side of addJavascriptInterface() and from the console forwarding script */
static void script_message_cb(WebKitUserContentManager *manager, JSCValue *value, WrapperWidget *wrapper)
{
	JNIEnv *env = get_jni_env();
	jobject this = webview_jobject(env, wrapper);
	if (!this)
		return;
	char *message = jsc_value_to_string(value);
	J__WebView__internalJsMessage(env, this, _JSTRING(message));
	if ((*env)->ExceptionCheck(env)) {
		(*env)->ExceptionDescribe(env);
		(*env)->ExceptionClear(env);
	}
	(*env)->DeleteLocalRef(env, this);
	g_free(message);
}

struct evaluate_js_data {
	WrapperWidget *wrapper;
	jobject callback;
};

static void evaluate_js_cb(GObject *source, GAsyncResult *result, gpointer user_data)
{
	struct evaluate_js_data *data = user_data;
	GError *error = NULL;
	char *json = NULL;
	JSCValue *value = webkit_web_view_evaluate_javascript_finish(WEBKIT_WEB_VIEW(source), result, &error);
	if (error) {
		fprintf(stderr, "WebView.evaluateJavascript(): %s\n", error->message);
		g_error_free(error);
	} else if (value) {
		json = jsc_value_to_json(value, 0);
		g_object_unref(value);
	}
	if (data->callback) {
		JNIEnv *env = get_jni_env();
		// the WebView was destroyed meanwhile: like on Android, the callback is dropped
		jobject this = webview_jobject(env, data->wrapper);
		if (this && web_view_wrapper(GTK_WIDGET(source)) == GTK_WIDGET(data->wrapper)) {
			jstring result = webview_utf8_string(env, json ? json : "null");
			if (result) {
				J__WebView__internalJsResult(env, this, data->callback, result);
				(*env)->DeleteLocalRef(env, result);
			}
			if ((*env)->ExceptionCheck(env)) {
				(*env)->ExceptionDescribe(env);
				(*env)->ExceptionClear(env);
			}
		}
		if (this)
			(*env)->DeleteLocalRef(env, this);
		(*env)->DeleteGlobalRef(env, data->callback);
	}
	g_free(json);
	g_object_unref(data->wrapper);
	g_free(data);
}

/* A WebView that is destroyed or garbage collected gives up its page, but WebKit does not close it: WebKitGTK
 * 2.54 aborts the web process when it closes a page whose compositing thread stops before it has dropped its
 * buffer release timer (AcceleratedSurface::willDestroyCompositingRunLoop(), fixed in WebKit main), and with
 * it every page of the app goes blank. So the WebKitWebView stays alive, here, and its page is emptied: the
 * document, its style rules and scripts go, which is what made every page an app has shown cost time and
 * memory. Nothing calls back into the View any more, and a new WebView takes it over. */
static void park_web_view(WebKitWebView *webview, gpointer wrapper)
{
	if (g_object_get_data(G_OBJECT(webview), "atl-parked"))
		return;
	g_object_set_data(G_OBJECT(webview), "atl-parked", GINT_TO_POINTER(1));
	// A parked WebView stays alive and therefore never triggers the weak
	// notification for an unanswered dialog. Cancel before reusing its page.
	if (dialogs) {
		g_autoptr(GList) keys = g_hash_table_get_keys(dialogs);
		for (GList *key = keys; key; key = key->next) {
			struct pending_dialog *pending = g_hash_table_lookup(dialogs, key->data);
			if (pending && pending->view == webview)
				finish_script_dialog(NULL, GPOINTER_TO_UINT(key->data), FALSE, NULL);
		}
	}
	cancel_pending_load(webview);
	webkit_web_view_stop_loading(webview);
	WebKitUserContentManager *content_manager = webkit_web_view_get_user_content_manager(webview);
	g_signal_handlers_disconnect_by_data(content_manager, wrapper);
	webkit_user_content_manager_unregister_script_message_handler(content_manager, "atlbridge", NULL);
	webkit_user_content_manager_remove_all_scripts(content_manager);
	webkit_user_content_manager_remove_all_style_sheets(content_manager);
	g_object_set_data(G_OBJECT(webview), "atl-paused-style", NULL);
	g_object_set_data(G_OBJECT(webview), "atl-scrollbar-style", NULL);
	g_signal_handlers_disconnect_by_func(webview, web_view_load_changed, NULL);
	g_object_set_data(G_OBJECT(webview), "atl-data", NULL);
	g_signal_handlers_disconnect_by_func(webview, web_view_uri_changed, NULL);
	g_signal_handlers_disconnect_by_func(webview, context_menu_cb, NULL);
	g_signal_handlers_disconnect_by_data(webview, wrapper);
	g_signal_handlers_disconnect_by_data(webkit_web_view_get_find_controller(webview), wrapper);
	webkit_find_controller_search_finish(webkit_web_view_get_find_controller(webview));
	history_set_floor(webview, NULL, FALSE);
	history_set_ceiling(webview, NULL);
	// own settings without the page cache, which would keep the old document
	WebKitSettings *settings = webkit_settings_new();
	webkit_settings_set_enable_page_cache(settings, FALSE);
	webkit_web_view_set_settings(webview, settings);
	g_object_unref(settings);
	webkit_web_view_load_uri(webview, "about:blank");
}

/* Parked WebKitWebViews, for the next WebViews of the app: a new WebKitWebView makes the web process create a
 * page, and that rebuilds the style of every page the process shows (WebPage::WebPage() sets the accent color,
 * see web_view_css_changed()), which got slower with each page the app keeps. */
static GQueue parked_web_views = G_QUEUE_INIT;

// the wrapper goes when the WebView is garbage collected, and has let go of the WebKitWebView by now
static void wrapper_finalized(gpointer webview, GObject *wrapper)
{
	park_web_view(webview, wrapper);
	g_queue_push_tail(&parked_web_views, webview);
}

// a parked WebKitWebView that is done loading about:blank, or NULL
static WebKitWebView *take_parked_web_view(void)
{
	for (GList *l = parked_web_views.head; l; l = l->next) {
		WebKitWebView *webview = l->data;
		if (!webkit_web_view_is_loading(webview) && !gtk_widget_get_parent(GTK_WIDGET(webview))) {
			g_queue_delete_link(&parked_web_views, l);
			g_object_set_data(G_OBJECT(webview), "atl-parked", NULL);
			return webview;
		}
	}
	return NULL;
}

/* the theme's accent color, looked up like WebKitGTK does (PageClientImpl::accentColor()) */
static GdkRGBA web_view_accent_color(GtkWidget *webview)
{
	static const char *const names[] = {"accent_bg_color", "accent_color", "accentColor", "theme_selected_bg_color"};
	GdkRGBA color = {52 / 255.f, 132 / 255.f, 228 / 255.f, 1.f};
	G_GNUC_BEGIN_IGNORE_DEPRECATIONS
	GtkStyleContext *context = gtk_widget_get_style_context(webview);
	for (int i = 0; i < G_N_ELEMENTS(names); i++)
		if (gtk_style_context_lookup_color(context, names[i], &color))
			break;
	G_GNUC_END_IGNORE_DEPRECATIONS
	return color;
}

static void (*webkit_css_changed)(GtkWidget *widget, GtkCssStyleChange *change);

/* WebKitGTK hands the accent color to the web process whenever the CSS of a WebKitWebView changes, e.g. when the
 * view is added to or removed from a window, and the web process then rebuilds the style of every page it shows
 * (RenderThemeAdwaita::setAccentColor() does not check whether the color changed). With the WebViews an app keeps,
 * that made each new page cost more. Only pass real changes on. */
static void web_view_css_changed(GtkWidget *webview, GtkCssStyleChange *change)
{
	GdkRGBA color = web_view_accent_color(webview);
	GdkRGBA *sent = g_object_get_data(G_OBJECT(webview), "atl-accent-color");
	if (sent && gdk_rgba_equal(sent, &color)) {
		GTK_WIDGET_CLASS(g_type_class_peek(GTK_TYPE_WIDGET))->css_changed(webview, change);
		return;
	}
	g_object_set_data_full(G_OBJECT(webview), "atl-accent-color", gdk_rgba_copy(&color), (GDestroyNotify)gdk_rgba_free);
	webkit_css_changed(webview, change);
}

/* An Android WebView scales its content by the display density alone: a CSS px is a dp. ATL's dp is GTK's
 * logical pixel, which GTK already draws at the monitor scale. WebKitGTK additionally zooms every page by
 * the font resolution, gtk-xft-dpi / 96 (refreshInternalScaling() in WebKitWebViewBase.cpp, which leaves
 * out changes of up to 2 %), so a desktop text scaling such as 144 dpi with a 150 % monitor would scale
 * web content twice. Undo that zoom; this follows WebKit when gtk-xft-dpi changes, whichever handler runs
 * first. An unset gtk-xft-dpi is 96 dpi, see font_dpi_for_web_kit(). */
static void undo_font_dpi_zoom(GtkSettings *settings, GParamSpec *pspec, WebKitWebView *webview)
{
	int xft_dpi;
	g_object_get(settings, "gtk-xft-dpi", &xft_dpi, NULL);
	double page_scale = xft_dpi > 0 ? xft_dpi / (96 * 1024.0) : 1;
	const float *zoom = g_object_get_data(G_OBJECT(webview), "atl-page-zoom");
	webkit_web_view_set_zoom_level(webview, (zoom ? *zoom : 1) / (fabs(page_scale - 1) > 0.02 ? page_scale : 1));
}

JNIEXPORT jboolean JNICALL Java_android_webkit_WebView_native_1setPageZoom(JNIEnv *env, jobject this, jlong widget_ptr, jfloat zoom)
{
	WebKitWebView *webview = _PTR(widget_ptr);
	if (!WEBKIT_IS_WEB_VIEW(webview))
		return JNI_FALSE;
	g_object_set_data_full(G_OBJECT(webview), "atl-page-zoom", g_memdup2(&zoom, sizeof(zoom)), g_free);
	undo_font_dpi_zoom(gtk_settings_get_default(), NULL, webview);
	return JNI_TRUE;
}

/* While gtk-xft-dpi is unset (-1), GTK draws text at 96 dpi (gtkcssinitialvalue.c), but WebKitGTK zooms pages by
 * the physical resolution of the primary monitor instead (WebCore::fontDPI(), ScreenManagerGtk.cpp), and only
 * WebViews created after it has looked at the screens: a monitor without a physical size (-1 mm, a headless
 * compositor's) gave a later WebView devicePixelRatio 311 and a 1x2 CSS px viewport. Give WebKit the 96 dpi GTK
 * uses, before the first WebKitWebView. */
static void font_dpi_for_web_kit(void)
{
	GtkSettings *settings = gtk_settings_get_default();
	int xft_dpi;
	g_object_get(settings, "gtk-xft-dpi", &xft_dpi, NULL);
	if (xft_dpi <= 0)
		g_object_set(settings, "gtk-xft-dpi", 96 * 1024, NULL);
}

/* ---- WebChromeClient requests (Chromium: AwWebContentsDelegate / AwContentsClientBridge) ---- */

/* WebKit's own handling (a GTK dialog, permission dialogs) does not exist on Android: the WebChromeClient decides,
 * and without one the request is turned down, as by WebViewContentsClientAdapter */

// <input type=file>: WebChromeClient.onShowFileChooser() (AwWebContentsDelegate.runFileChooser())
static gboolean run_file_chooser_cb(WebKitWebView *web_view, WebKitFileChooserRequest *request, WrapperWidget *wrapper)
{
	JNIEnv *env = get_jni_env();
	jobject this = webview_jobject(env, wrapper);
	if (!this) {
		webkit_file_chooser_request_cancel(request);
		return TRUE;
	}
	const gchar *const *mime_types = webkit_file_chooser_request_get_mime_types(request);
	guint count = mime_types ? g_strv_length((gchar **)mime_types) : 0;
	jobjectArray types = (*env)->NewObjectArray(env, count, (*env)->FindClass(env, "java/lang/String"), NULL);
	for (guint i = 0; i < count; i++)
		(*env)->SetObjectArrayElement(env, types, i, _JSTRING(mime_types[i]));
	J__WebView__internalShowFileChooser(env, this, _INTPTR(g_object_ref(request)), !!webkit_file_chooser_request_get_select_multiple(request), types);
	if ((*env)->ExceptionCheck(env)) {
		(*env)->ExceptionDescribe(env);
		(*env)->ExceptionClear(env);
	}
	(*env)->DeleteLocalRef(env, this);
	return TRUE;
}

struct file_chooser_result {
	WebKitFileChooserRequest *request;
	char **files; // NULL: cancelled
};

static gboolean file_chooser_finish_cb(gpointer user_data)
{
	struct file_chooser_result *result = user_data;
	if (result->files && result->files[0])
		webkit_file_chooser_request_select_files(result->request, (const gchar *const *)result->files);
	else
		webkit_file_chooser_request_cancel(result->request);
	g_object_unref(result->request);
	g_strfreev(result->files);
	g_free(result);
	return G_SOURCE_REMOVE;
}

/* the ValueCallback of onShowFileChooser(): local paths of the chosen files, or null; on any thread */
JNIEXPORT void JNICALL Java_android_webkit_WebView_native_1finishFileChooser(JNIEnv *env, jclass class, jlong request, jobjectArray paths)
{
	struct file_chooser_result *result = g_new0(struct file_chooser_result, 1);
	result->request = _PTR(request);
	if (paths) {
		jsize count = (*env)->GetArrayLength(env, paths);
		result->files = g_new0(char *, count + 1);
		for (jsize i = 0; i < count; i++) {
			jstring path = (*env)->GetObjectArrayElement(env, paths, i);
			const char *chars = (*env)->GetStringUTFChars(env, path, NULL);
			result->files[i] = g_strdup(chars);
			(*env)->ReleaseStringUTFChars(env, path, chars);
			(*env)->DeleteLocalRef(env, path);
		}
	}
	g_main_context_invoke(NULL, file_chooser_finish_cb, result);
}

/* the origin of the page that asks, as Chromium reports it (GURL::GetOrigin().spec(): "scheme://host[:port]/");
 * WebKitGTK's permission requests do not name the frame, so this is the main frame's */
static char *page_origin(WebKitWebView *web_view)
{
	const char *uri = webkit_web_view_get_uri(web_view);
	g_autoptr(GUri) parsed = uri ? g_uri_parse(uri, G_URI_FLAGS_ENCODED, NULL) : NULL;
	if (!parsed || !g_uri_get_host(parsed))
		return g_strdup("");
	int port = g_uri_get_port(parsed);
	const char *scheme = g_uri_get_scheme(parsed);
	gboolean default_port = port < 0 || (port == 80 && !g_ascii_strcasecmp(scheme, "http")) || (port == 443 && !g_ascii_strcasecmp(scheme, "https"));
	return default_port ? g_strdup_printf("%s://%s/", scheme, g_uri_get_host(parsed)) : g_strdup_printf("%s://%s:%d/", scheme, g_uri_get_host(parsed), port);
}

/* geolocation: onGeolocationPermissionsShowPrompt(); camera/microphone: onPermissionRequest(); everything
 * else Android's WebView does not offer to pages (notifications, pointer lock, ...) is denied, as is device
 * information beyond what getUserMedia() grants (Chromium shows device labels only then) */
static gboolean permission_request_cb(WebKitWebView *web_view, WebKitPermissionRequest *request, WrapperWidget *wrapper)
{
	gboolean geolocation = WEBKIT_IS_GEOLOCATION_PERMISSION_REQUEST(request);
	gboolean media = WEBKIT_IS_USER_MEDIA_PERMISSION_REQUEST(request);
	JNIEnv *env = get_jni_env();
	jobject this = (geolocation || media) ? webview_jobject(env, wrapper) : NULL;
	if (!this) {
		webkit_permission_request_deny(request);
		return TRUE;
	}
	g_autofree char *origin = page_origin(web_view);
	if (geolocation) {
		J__WebView__internalGeolocationPrompt(env, this, _INTPTR(g_object_ref(request)), _JSTRING(origin));
	} else {
		WebKitUserMediaPermissionRequest *media_request = WEBKIT_USER_MEDIA_PERMISSION_REQUEST(request);
		J__WebView__internalPermissionRequest(env, this, _INTPTR(g_object_ref(request)), _JSTRING(origin),
		                                      !!webkit_user_media_permission_is_for_video_device(media_request),
		                                      !!webkit_user_media_permission_is_for_audio_device(media_request));
	}
	if ((*env)->ExceptionCheck(env)) {
		(*env)->ExceptionDescribe(env);
		(*env)->ExceptionClear(env);
	}
	(*env)->DeleteLocalRef(env, this);
	return TRUE;
}

static gboolean permission_finish_cb(gpointer user_data)
{
	WebKitPermissionRequest *request = WEBKIT_PERMISSION_REQUEST(((gpointer *)user_data)[0]);
	if (GPOINTER_TO_INT(((gpointer *)user_data)[1]))
		webkit_permission_request_allow(request);
	else
		webkit_permission_request_deny(request);
	g_object_unref(request);
	g_free(user_data);
	return G_SOURCE_REMOVE;
}

/* the app's answer to a permission request (GeolocationPermissions.Callback, PermissionRequest); on any thread */
JNIEXPORT void JNICALL Java_android_webkit_WebView_native_1finishPermission(JNIEnv *env, jclass class, jlong request, jboolean allow)
{
	gpointer *data = g_new(gpointer, 2);
	data[0] = _PTR(request);
	data[1] = GINT_TO_POINTER(allow);
	g_main_context_invoke(NULL, permission_finish_cb, data);
}

static gboolean release_request_cb(gpointer request)
{
	g_object_unref(request);
	return G_SOURCE_REMOVE;
}

/* a request the app never answered: WebKit turns it down when its last reference goes (permission requests) */
JNIEXPORT void JNICALL Java_android_webkit_WebView_native_1releaseRequest(JNIEnv *env, jclass class, jlong request)
{
	g_main_context_invoke(NULL, release_request_cb, _PTR(request));
}

/* Chromium feeds the Geolocation API from Android's LocationManager (LocationProviderAndroid), WebKitGTK from
 * GeoClue; here WebKit's geolocation manager asks the app's LocationManager instead (WebView.GeolocationProvider) */
static jobject geolocation_provider; // global reference, set once

static gboolean geolocation_start_cb(WebKitGeolocationManager *manager, gpointer user_data)
{
	JNIEnv *env = get_jni_env();
	jclass class = (*env)->GetObjectClass(env, geolocation_provider);
	(*env)->CallVoidMethod(env, geolocation_provider, (*env)->GetMethodID(env, class, "start", "(JZ)V"), _INTPTR(manager),
	                       webkit_geolocation_manager_get_enable_high_accuracy(manager) ? JNI_TRUE : JNI_FALSE);
	if ((*env)->ExceptionCheck(env)) {
		(*env)->ExceptionDescribe(env);
		(*env)->ExceptionClear(env);
	}
	(*env)->DeleteLocalRef(env, class);
	return TRUE;
}

static void geolocation_stop_cb(WebKitGeolocationManager *manager, gpointer user_data)
{
	JNIEnv *env = get_jni_env();
	jclass class = (*env)->GetObjectClass(env, geolocation_provider);
	(*env)->CallVoidMethod(env, geolocation_provider, (*env)->GetMethodID(env, class, "stop", "()V"));
	if ((*env)->ExceptionCheck(env)) {
		(*env)->ExceptionDescribe(env);
		(*env)->ExceptionClear(env);
	}
	(*env)->DeleteLocalRef(env, class);
}

/* WebKit belongs to the main thread; the provider is set up wherever the app first asks for the WebView provider
 * (CookieManager.getInstance() is used from other threads too) */
static gboolean connect_geolocation_on_main(gpointer user_data)
{
	WebKitGeolocationManager *manager = webkit_web_context_get_geolocation_manager(webkit_web_context_get_default());
	g_signal_connect(manager, "start", G_CALLBACK(geolocation_start_cb), NULL);
	g_signal_connect(manager, "stop", G_CALLBACK(geolocation_stop_cb), NULL);
	return G_SOURCE_REMOVE;
}

JNIEXPORT void JNICALL Java_android_webkit_WebView_native_1setGeolocationProvider(JNIEnv *env, jclass class, jobject provider)
{
	if (geolocation_provider)
		return;
	geolocation_provider = (*env)->NewGlobalRef(env, provider);
	g_main_context_invoke(NULL, connect_geolocation_on_main, NULL);
}

// a fix from LocationManager (on the main thread, the provider listens on the main looper); NaN: not known
JNIEXPORT void JNICALL Java_android_webkit_WebView_native_1geolocationUpdate(JNIEnv *env, jclass class, jlong manager_ptr, jlong time_ms, jdouble latitude, jdouble longitude, jdouble accuracy, jdouble altitude, jdouble altitude_accuracy, jdouble heading, jdouble speed)
{
	WebKitGeolocationPosition *position = webkit_geolocation_position_new(latitude, longitude, accuracy);
	webkit_geolocation_position_set_timestamp(position, time_ms / 1000);
	if (!isnan(altitude))
		webkit_geolocation_position_set_altitude(position, altitude);
	if (!isnan(altitude_accuracy))
		webkit_geolocation_position_set_altitude_accuracy(position, altitude_accuracy);
	if (!isnan(heading))
		webkit_geolocation_position_set_heading(position, heading);
	if (!isnan(speed))
		webkit_geolocation_position_set_speed(position, speed);
	webkit_geolocation_manager_update_position(_PTR(manager_ptr), position);
	webkit_geolocation_position_free(position);
}

JNIEXPORT void JNICALL Java_android_webkit_WebView_native_1geolocationFailed(JNIEnv *env, jclass class, jlong manager_ptr, jstring message)
{
	const char *text = (*env)->GetStringUTFChars(env, message, NULL);
	webkit_geolocation_manager_failed(_PTR(manager_ptr), text);
	(*env)->ReleaseStringUTFChars(env, message, text);
}

/* the WebView's data directory (Chromium: <data dir>/app_webview[_suffix]); its cookies are kept there, as Chromium
 * keeps them in Default/Cookies, so they last across restarts (WebKit's default session keeps them in memory) */
static gboolean set_cookie_storage_on_main(gpointer path)
{
	WebKitCookieManager *cookie_manager = webkit_network_session_get_cookie_manager(webkit_network_session_get_default());
	webkit_cookie_manager_set_persistent_storage(cookie_manager, path, WEBKIT_COOKIE_PERSISTENT_STORAGE_SQLITE);
	g_free(path);
	return G_SOURCE_REMOVE;
}

JNIEXPORT void JNICALL Java_android_webkit_WebView_native_1setDataDirectory(JNIEnv *env, jclass class, jstring directory)
{
	if (!getenv("ATL_UGLY_ENABLE_WEBVIEW"))
		return;
	const char *dir = (*env)->GetStringUTFChars(env, directory, NULL);
	g_autofree char *profile = g_build_filename(dir, "Default", NULL);
	(*env)->ReleaseStringUTFChars(env, directory, dir);
	g_mkdir_with_parents(profile, 0700);
	g_main_context_invoke(NULL, set_cookie_storage_on_main, g_build_filename(profile, "Cookies", NULL));
}

/* ---- androidx.webkit WebViewCompat.addWebMessageListener() / addDocumentStartJavaScript() ---- */

/* Chromium installs the listeners' JavaScript objects and runs the document-start scripts in each frame whose origin
 * the rules allow (js_java_interaction), the origin as the browser knows it. Here ATL's web process extension asks
 * for them over the shouldInterceptRequest() socket when a frame's window object is set up (before the page's own
 * scripts), with the origin it reads from that frame itself (WebView.internalFrameScripts()). A listener object's
 * postMessage() comes back as the user message "atl-wml"; the JavaScriptReplyProxy answers with "atl-wml-reply" to
 * the same frame and document. */
static gboolean user_message_received_cb(WebKitWebView *web_view, WebKitUserMessage *message, WrapperWidget *wrapper)
{
	if (g_strcmp0(webkit_user_message_get_name(message), "atl-wml"))
		return FALSE;
	GVariant *parameters = webkit_user_message_get_parameters(message);
	if (!parameters || !g_variant_is_of_type(parameters, G_VARIANT_TYPE("(sssbtt)")))
		return TRUE;
	const char *name, *data, *origin;
	gboolean main_frame;
	guint64 frame, document;
	g_variant_get(parameters, "(&s&s&sbtt)", &name, &data, &origin, &main_frame, &frame, &document);
	JNIEnv *env = get_jni_env();
	jobject this = webview_jobject(env, wrapper);
	if (!this)
		return TRUE;
	J__WebView__internalWebMessage(env, this, _JSTRING(name), _JSTRING(data), _JSTRING(origin), main_frame ? JNI_TRUE : JNI_FALSE, (jlong)frame, (jlong)document);
	if ((*env)->ExceptionCheck(env)) {
		(*env)->ExceptionDescribe(env);
		(*env)->ExceptionClear(env);
	}
	(*env)->DeleteLocalRef(env, this);
	return TRUE;
}

struct frame_reply {
	WebKitWebView *web_view;
	char *name, *data;
	guint64 frame, document;
};

static gboolean frame_reply_cb(gpointer user_data)
{
	struct frame_reply *reply = user_data;
	webkit_web_view_send_message_to_page(reply->web_view, webkit_user_message_new("atl-wml-reply", g_variant_new("(ttss)", reply->frame, reply->document, reply->name, reply->data)), NULL, NULL, NULL);
	g_object_unref(reply->web_view);
	g_free(reply->name);
	g_free(reply->data);
	g_free(reply);
	return G_SOURCE_REMOVE;
}

// JavaScriptReplyProxy.postMessage(): a "message" event at the listener's object in that frame; on any thread
JNIEXPORT void JNICALL Java_android_webkit_WebView_native_1postToFrame(JNIEnv *env, jobject this, jlong widget_ptr, jlong frame, jlong document, jstring name, jstring data)
{
	GtkWidget *webview = _PTR(widget_ptr);
	if (!WEBKIT_IS_WEB_VIEW(webview))
		return;
	struct frame_reply *reply = g_new(struct frame_reply, 1);
	reply->web_view = g_object_ref(WEBKIT_WEB_VIEW(webview));
	const char *chars = (*env)->GetStringUTFChars(env, name, NULL);
	reply->name = g_strdup(chars);
	(*env)->ReleaseStringUTFChars(env, name, chars);
	chars = (*env)->GetStringUTFChars(env, data, NULL);
	reply->data = g_strdup(chars);
	(*env)->ReleaseStringUTFChars(env, data, chars);
	reply->frame = frame;
	reply->document = document;
	g_main_context_invoke(NULL, frame_reply_cb, reply);
}

/* The pause and scrollbar sheets are independent. Removing all sheets on
 * a scrollbar change would also restart a paused page's animations. */
static void set_user_style(WebKitWebView *view, const char *key, gboolean enabled, const char *css, WebKitUserContentInjectedFrames frames)
{
	if (!WEBKIT_IS_WEB_VIEW(view))
		return;
	WebKitUserContentManager *manager = webkit_web_view_get_user_content_manager(view);
	WebKitUserStyleSheet *style = g_object_get_data(G_OBJECT(view), key);
	if (enabled && !style) {
		style = webkit_user_style_sheet_new(css, frames, WEBKIT_USER_STYLE_LEVEL_USER, NULL, NULL);
		webkit_user_content_manager_add_style_sheet(manager, style);
		g_object_set_data_full(G_OBJECT(view), key, style, (GDestroyNotify)webkit_user_style_sheet_unref);
	} else if (!enabled && style) {
		webkit_user_content_manager_remove_style_sheet(manager, style);
		g_object_set_data(G_OBJECT(view), key, NULL);
	}
}

JNIEXPORT void JNICALL Java_android_webkit_WebView_native_1setPaused(JNIEnv *env, jobject this, jlong widget_ptr, jboolean paused)
{
	set_user_style(_PTR(widget_ptr), "atl-paused-style", paused, "*, *::before, *::after { animation-play-state: paused !important; }",
	               WEBKIT_USER_CONTENT_INJECT_ALL_FRAMES);
}

// androidx WebViewCompat.setAudioMuted() (Chromium AwContents.setAudioMuted())
JNIEXPORT void JNICALL Java_android_webkit_WebView_native_1setAudioMuted(JNIEnv *env, jobject this, jlong widget_ptr, jboolean muted)
{
	GtkWidget *webview = _PTR(widget_ptr);
	if (WEBKIT_IS_WEB_VIEW(webview))
		webkit_web_view_set_is_muted(WEBKIT_WEB_VIEW(webview), muted);
}

JNIEXPORT jboolean JNICALL Java_android_webkit_WebView_native_1isAudioMuted(JNIEnv *env, jobject this, jlong widget_ptr)
{
	GtkWidget *webview = _PTR(widget_ptr);
	return WEBKIT_IS_WEB_VIEW(webview) && webkit_web_view_get_is_muted(WEBKIT_WEB_VIEW(webview));
}

/* ---- fullscreen (Chromium: AwWebContentsDelegateAdapter.enterFullscreen()/exitFullscreen(), AwContents'
 * FullScreenState): the page leaves the WebView for a FullScreenView that the app shows with onShowCustomView().
 * WebKit's request to make the window fullscreen is declined (TRUE): on Android the app decides about the window. */
static gboolean enter_fullscreen_cb(WebKitWebView *web_view, WrapperWidget *wrapper)
{
	JNIEnv *env = get_jni_env();
	jobject this = webview_jobject(env, wrapper);
	if (this) {
		J__WebView__internalFullscreen(env, this, JNI_TRUE);
		if ((*env)->ExceptionCheck(env)) {
			(*env)->ExceptionDescribe(env);
			(*env)->ExceptionClear(env);
		}
		(*env)->DeleteLocalRef(env, this);
	}
	return TRUE;
}

static gboolean leave_fullscreen_cb(WebKitWebView *web_view, WrapperWidget *wrapper)
{
	JNIEnv *env = get_jni_env();
	jobject this = webview_jobject(env, wrapper);
	if (this) {
		J__WebView__internalFullscreen(env, this, JNI_FALSE);
		if ((*env)->ExceptionCheck(env)) {
			(*env)->ExceptionDescribe(env);
			(*env)->ExceptionClear(env);
		}
		(*env)->DeleteLocalRef(env, this);
	}
	return TRUE;
}

/* the WebKitWebView moves from the WebView's wrapper into the full screen view's (whose placeholder goes); the
 * WebView keeps a placeholder, which is returned */
JNIEXPORT jlong JNICALL Java_android_webkit_WebView_native_1enterFullscreen(JNIEnv *env, jobject this, jlong widget_ptr, jlong fullscreen_ptr)
{
	GtkWidget *webview = _PTR(widget_ptr);
	GtkWidget *fullscreen_placeholder = _PTR(fullscreen_ptr);
	GtkWidget *wrapper = gtk_widget_get_parent(webview);
	GtkWidget *fullscreen_wrapper = gtk_widget_get_parent(fullscreen_placeholder);
	GtkWidget *placeholder = gtk_box_new(GTK_ORIENTATION_VERTICAL, 0);
	g_object_ref(webview);
	gtk_widget_unparent(webview);
	wrapper_widget_set_child(WRAPPER_WIDGET(wrapper), placeholder);
	gtk_widget_unparent(fullscreen_placeholder);
	wrapper_widget_set_child(WRAPPER_WIDGET(fullscreen_wrapper), webview);
	g_object_unref(webview);
	g_object_set_data(G_OBJECT(webview), "atl-fullscreen-from", wrapper);
	return _INTPTR(placeholder);
}

/* back into the WebView's wrapper; the full screen view gets a placeholder, which is returned */
JNIEXPORT jlong JNICALL Java_android_webkit_WebView_native_1exitFullscreen(JNIEnv *env, jobject this, jlong widget_ptr, jlong placeholder_ptr)
{
	GtkWidget *webview = _PTR(widget_ptr);
	GtkWidget *placeholder = _PTR(placeholder_ptr);
	GtkWidget *wrapper = gtk_widget_get_parent(placeholder);
	GtkWidget *fullscreen_wrapper = gtk_widget_get_parent(webview);
	GtkWidget *fullscreen_placeholder = gtk_box_new(GTK_ORIENTATION_VERTICAL, 0);
	g_object_set_data(G_OBJECT(webview), "atl-fullscreen-from", NULL);
	g_object_ref(webview);
	gtk_widget_unparent(webview);
	wrapper_widget_set_child(WRAPPER_WIDGET(fullscreen_wrapper), fullscreen_placeholder);
	gtk_widget_unparent(placeholder);
	wrapper_widget_set_child(WRAPPER_WIDGET(wrapper), webview);
	g_object_unref(webview);
	return _INTPTR(fullscreen_placeholder);
}

/* the View of AtlFullScreenView: a wrapper with a placeholder until it holds the page */
JNIEXPORT jlong JNICALL Java_android_webkit_AtlFullScreenView_native_1constructor(JNIEnv *env, jobject this, jobject context, jobject attrs)
{
	GtkWidget *wrapper = g_object_ref_sink(wrapper_widget_new());
	GtkWidget *placeholder = gtk_box_new(GTK_ORIENTATION_VERTICAL, 0);
	wrapper_widget_set_child(WRAPPER_WIDGET(wrapper), placeholder);
	wrapper_widget_set_jobject(WRAPPER_WIDGET(wrapper), env, this);
	return _INTPTR(placeholder);
}

JNIEXPORT jlong JNICALL Java_android_webkit_WebView_native_1constructor(JNIEnv *env, jobject this, jobject context, jobject attrs)
{
	/*
	 * many apps use webview just for fingerprinting or displaying ads, which seems like
	 * a waste of resources even if we deal with fingerprinting and ads in some other way
	 * in the future.
	 */
	if (!getenv("ATL_UGLY_ENABLE_WEBVIEW"))
		return Java_android_view_View_native_1constructor(env, this, context, attrs);

	if (!webkit_css_changed) {
		font_dpi_for_web_kit();
		GtkWidgetClass *web_view_class = g_type_class_ref(WEBKIT_TYPE_WEB_VIEW);
		webkit_css_changed = web_view_class->css_changed;
		web_view_class->css_changed = web_view_css_changed;
	}

	GtkWidget *wrapper = g_object_ref_sink(wrapper_widget_new());
	/* Like Android, which renders the WebViews of an app in one renderer process, the WebViews share
	 * one web process (as related views); WebKitGTK would start one per view (~150 MB each), and those
	 * of an activity that the app leaks would stay. Each view keeps its own user content manager: the
	 * atlbridge handler below belongs to the view. */
	static GWeakRef related_view;
	/* WebKit animates each mouse wheel step with an ease-out curve that starts over at every further
	 * step, so a spinning wheel scrolls in lurches; the page animates the steps like Chromium instead
	 * (wheel_script below), and WebKit's animation stays off. The setting has to be
	 * there when the view is created: the page may set up its threaded scrolling tree right away, and
	 * that keeps the value it saw (WebKitGTK 2.54 ThreadedScrollingTree::m_scrollAnimatorEnabled). */
	static gboolean intercept_set_up = FALSE;
	if (!intercept_set_up) {
		intercept_setup(webkit_web_context_get_default());
		intercept_set_up = TRUE;
	}
	WebKitSettings *settings = webkit_settings_new();
	webkit_settings_set_enable_smooth_scrolling(settings, FALSE);
	// getUserMedia() is there in Android's WebView (the page asks, onPermissionRequest() decides)
	webkit_settings_set_enable_media_stream(settings, TRUE);
	GtkWidget *webview = GTK_WIDGET(take_parked_web_view());
	if (webview) {
		// what a new WebKitWebView has: default settings and background
		webkit_web_view_set_settings(WEBKIT_WEB_VIEW(webview), settings);
		webkit_web_view_set_background_color(WEBKIT_WEB_VIEW(webview), &(GdkRGBA){1.f, 1.f, 1.f, 1.f});
		// what a new WebKitWebView has: no history, the about:blank of parking is not part of it
		history_set_floor(WEBKIT_WEB_VIEW(webview), webkit_back_forward_list_get_current_item(webkit_web_view_get_back_forward_list(WEBKIT_WEB_VIEW(webview))), TRUE);
	} else {
		WebKitWebView *related = g_weak_ref_get(&related_view);
		WebKitUserContentManager *own_content_manager = webkit_user_content_manager_new();
		webview = g_object_new(WEBKIT_TYPE_WEB_VIEW, "related-view", related, "user-content-manager", own_content_manager, "settings", settings, NULL);
		g_object_unref(own_content_manager);
		if (related)
			g_object_unref(related);
		g_weak_ref_set(&related_view, webview);
		// the page gets this color when it is created, see web_view_css_changed()
		GdkRGBA accent_color = web_view_accent_color(webview);
		g_object_set_data_full(G_OBJECT(webview), "atl-accent-color", gdk_rgba_copy(&accent_color), (GDestroyNotify)gdk_rgba_free);
		// never finalized, see park_web_view()
		g_object_ref(webview);
	}
	g_object_unref(settings);
	/* a WebView that follows its page (wrap_content in a scrolling list) is laid out with height 0 until the page
	 * reports its size, and WebKitGTK (2.54) did not draw a page whose view was first allocated a height of 0, also not
	 * after it grew; the wrapper allocates the view at least its minimum, the View keeps the size from the layout */
	gtk_widget_set_size_request(webview, 1, 1);
	g_object_weak_ref(G_OBJECT(wrapper), wrapper_finalized, webview);
	g_object_set_data(G_OBJECT(webview), "atl-page-zoom", NULL);
	undo_font_dpi_zoom(gtk_settings_get_default(), NULL, WEBKIT_WEB_VIEW(webview));
	g_signal_connect_object(gtk_settings_get_default(), "notify::gtk-xft-dpi", G_CALLBACK(undo_font_dpi_zoom), webview, 0);
	wrapper_widget_set_child(WRAPPER_WIDGET(wrapper), webview);
	wrapper_widget_set_jobject(WRAPPER_WIDGET(wrapper), env, this);
	intercept_set_page(env, WEBKIT_WEB_VIEW(webview), this);
	wrapper_widget_register_invalidation_listener(WRAPPER_WIDGET(wrapper));
	// all WebViews share the default web context, and registering a scheme twice is an error
	static gboolean asset_scheme_registered = FALSE;
	if (!asset_scheme_registered) {
		WebKitNetworkSession *session = webkit_web_view_get_network_session(WEBKIT_WEB_VIEW(webview));
		webkit_website_data_manager_set_favicons_enabled(webkit_network_session_get_website_data_manager(session), TRUE);
		webkit_web_context_register_uri_scheme(webkit_web_view_get_context(WEBKIT_WEB_VIEW(webview)), "android-asset", asset_uri_scheme_request_cb, NULL, NULL);
		webkit_security_manager_register_uri_scheme_as_local(webkit_web_context_get_security_manager(webkit_web_view_get_context(WEBKIT_WEB_VIEW(webview))), "android-asset");
		WebKitWebContext *web_context = webkit_web_view_get_context(WEBKIT_WEB_VIEW(webview));
		webkit_web_context_register_uri_scheme(web_context, JAVA_BRIDGE_SCHEME, java_bridge_request_cb, NULL, NULL);
		webkit_security_manager_register_uri_scheme_as_cors_enabled(webkit_web_context_get_security_manager(web_context), JAVA_BRIDGE_SCHEME);
		webkit_security_manager_register_uri_scheme_as_secure(webkit_web_context_get_security_manager(web_context), JAVA_BRIDGE_SCHEME);
		asset_scheme_registered = TRUE;
	}
	WebKitUserContentManager *content_manager = webkit_web_view_get_user_content_manager(WEBKIT_WEB_VIEW(webview));
	webkit_user_content_manager_register_script_message_handler(content_manager, "atlbridge", NULL);
	g_signal_connect(content_manager, "script-message-received::atlbridge", G_CALLBACK(script_message_cb), wrapper);
	/* forward console messages to WebChromeClient.onConsoleMessage() */
	WebKitUserScript *console_script = webkit_user_script_new(
	    "(function(){['log','info','warn','error','debug'].forEach(function(level){var orig=console[level];"
	    "console[level]=function(){var msg=Array.prototype.map.call(arguments,String).join(' ');"
	    "try{window.webkit.messageHandlers.atlbridge.postMessage('\001console\001'+level+'\001'+msg);}catch(e){}"
	    "if(orig)orig.apply(console,arguments);};});})();",
	    WEBKIT_USER_CONTENT_INJECT_ALL_FRAMES, WEBKIT_USER_SCRIPT_INJECT_AT_DOCUMENT_START, NULL, NULL);
	webkit_user_content_manager_add_script(content_manager, console_script);
	webkit_user_script_unref(console_script);
	/* see native_firePointerCancel(): fire the pointercancel that Android's WebView fires on ACTION_CANCEL. Mouse input
	 * keeps its pointerType "mouse", as on Android with a mouse: the MotionEvents are mouse events too. */
	WebKitUserScript *pointer_script = webkit_user_script_new(
	    "(function(){var down=null;addEventListener('pointerdown',function(e){down=e;},true);"
	    "addEventListener('pointerup',function(){down=null;},true);addEventListener('pointercancel',function(){down=null;},true);"
	    "Object.defineProperty(window,'__atl_pointercancel',{value:function(){var e=down;down=null;if(e)"
	    "e.target.dispatchEvent(new PointerEvent('pointercancel',{bubbles:true,pointerId:e.pointerId,pointerType:e.pointerType,"
	    "isPrimary:e.isPrimary,clientX:e.clientX,clientY:e.clientY,screenX:e.screenX,screenY:e.screenY}));}});})();",
	    WEBKIT_USER_CONTENT_INJECT_ALL_FRAMES, WEBKIT_USER_SCRIPT_INJECT_AT_DOCUMENT_START, NULL, NULL);
	webkit_user_content_manager_add_script(content_manager, pointer_script);
	webkit_user_script_unref(pointer_script);
	/* Chromium's WebView mirrors the page's scroll offset in View.getScrollX/Y() (AwScrollOffsetManager), apps
	 * follow it with onScrollChanged() and read getContentHeight(). Report the offset and the size of the page
	 * when it scrolls or changes its size; WebView.internalScrollChanged() takes them. */
	WebKitUserScript *scroll_script = webkit_user_script_new(
	    "(function(){var last='';function report(){var e=document.scrollingElement||document.documentElement;if(!e)return;"
	    "var m='\001scroll\001'+scrollX+'\001'+scrollY+'\001'+e.scrollWidth+'\001'+e.scrollHeight;"
	    "if(m===last)return;last=m;try{window.webkit.messageHandlers.atlbridge.postMessage(m);}catch(x){}}"
	    "addEventListener('scroll',report,{passive:true});addEventListener('resize',report);"
	    "addEventListener('DOMContentLoaded',function(){report();new ResizeObserver(report).observe(document.documentElement);});})();",
	    WEBKIT_USER_CONTENT_INJECT_TOP_FRAME, WEBKIT_USER_SCRIPT_INJECT_AT_DOCUMENT_START, NULL, NULL);
	webkit_user_content_manager_add_script(content_manager, scroll_script);
	webkit_user_script_unref(scroll_script);
	/* Android's WebView animates a mouse wheel step (Chromium: enable_scroll_animator is on where
	 * gfx::Animation::ScrollAnimationsEnabledBySystem(), always on Android), and a further step changes the
	 * target of the running animation and keeps its speed. WebKit's own animation starts over at every step
	 * and scrolls in lurches (see above), so the page scrolls with Chromium's curve instead:
	 * cc/animation/scroll_offset_animation_curve.cc, kEaseInOut with DurationBehavior::kInverseDelta
	 * (EaseInOutSegmentDuration()), UpdateTarget() with EaseInOutWithInitialSlope() and
	 * VelocityBasedDurationBound(). A step the page cancels, or none of its boxes can take, stays WebKit's. */
	WebKitUserScript *wheel_script = webkit_user_script_new(
	    "(function(){var E=0.01,act=new Map();"
	    "function bez(x1,y1,x2,y2){var cx=3*x1,bx=3*(x2-x1)-cx,ax=1-cx-bx,cy=3*y1,by=3*(y2-y1)-cy,ay=1-cy-by;"
	    "function sx(t){return((ax*t+bx)*t+cx)*t;}function dx(t){return(3*ax*t+2*bx)*t+cx;}"
	    "function sy(t){return((ay*t+by)*t+cy)*t;}function dy(t){return(3*ay*t+2*by)*t+cy;}"
	    "function solve(x){var t=x,i,e,d,lo=0,hi=1;for(i=0;i<8;i++){e=sx(t)-x;if(Math.abs(e)<1e-7)return t;d=dx(t);"
	    "if(Math.abs(d)<1e-6)break;t-=e/d;}t=x;for(i=0;i<60;i++){e=sx(t);if(Math.abs(e-x)<1e-7)break;if(x>e)lo=t;else hi=t;t=(lo+hi)/2;}return t;}"
	    "return{y:function(x){return sy(solve(x));},v:function(x){var t=solve(x),d=dx(t);return d?dy(t)/d:0;}};}"
	    "function md(x,y){return Math.abs(x)>Math.abs(y)?x:y;}"
	    /* EaseInOutSegmentDuration(), kInverseDelta: (14 - |delta|/60) frames of 1/60 s, between 6 and 12 */
	    "function segdur(x,y){return Math.min(12,Math.max(6,14-Math.abs(md(x,y))/60))/60;}"
	    "function at(a,now){var x=(now-a.t0)/1000/a.d;if(x>=1)return[a.tx,a.ty,1];var p=a.f.y(x);"
	    "return[a.ix+(a.tx-a.ix)*p,a.iy+(a.ty-a.iy)*p,0];}"
	    "function vel(a,now){var x=Math.min(1,(now-a.t0)/1000/a.d);return a.f.v(x)*md(a.tx-a.ix,a.ty-a.iy)/a.d;}"
	    "function retarget(a,now,tx,ty){if(Math.abs(md(a.tx-tx,a.ty-ty))<E)return;var c=at(a,now),nx=tx-c[0],ny=ty-c[1],m=md(nx,ny);"
	    "a.tx=tx;a.ty=ty;if(Math.abs(m)<E){a.d=0;return;}var v=vel(a,now),d=segdur(nx,ny);"
	    "if(Math.abs(v)>=E){var b=m/v*2.5;if(b>=0)d=Math.min(d,b);}if(d<E){a.d=0;return;}"
	    "var s=Math.max(-1000,Math.min(1000,v*d/m));a.f=bez(0.42,0.42*s,0.58,1);a.ix=c[0];a.iy=c[1];a.t0=now;a.d=d;}"
	    "function root(){return document.scrollingElement||document.documentElement;}"
	    "function room(el,x,y){var a=act.get(el),l=a?a.tx:el.scrollLeft,t=a?a.ty:el.scrollTop;"
	    "return(y>0&&t<el.scrollHeight-el.clientHeight-0.5)||(y<0&&t>0.5)||(x>0&&l<el.scrollWidth-el.clientWidth-0.5)||(x<0&&l>0.5);}"
	    "function box(n,x,y){for(var el=n&&n.nodeType===1?n:n&&n.parentElement;el&&el!==root();el=el.parentElement||(el.getRootNode().host||null)){"
	    "var s=getComputedStyle(el);if(/(auto|scroll|overlay)/.test(s.overflowX+s.overflowY)&&room(el,x,y))return el;}"
	    "var r=root();return r&&room(r,x,y)?r:null;}"
	    "function step(now){act.forEach(function(a,el){var p=a.d?at(a,now):[a.tx,a.ty,1];"
	    "el.scrollTo({left:p[0],top:p[1],behavior:'instant'});if(p[2])act.delete(el);});if(act.size)requestAnimationFrame(step);}"
	    "addEventListener('wheel',function(e){if(e.defaultPrevented||!e.cancelable||e.ctrlKey||e.deltaMode!==0||(!e.deltaX&&!e.deltaY))return;"
	    "var el=box(e.target,e.deltaX,e.deltaY);if(!el)return;e.preventDefault();var now=performance.now(),a=act.get(el);"
	    "function cl(v,m){return Math.max(0,Math.min(m,v));}var mx=el.scrollWidth-el.clientWidth,my=el.scrollHeight-el.clientHeight;"
	    "if(a){retarget(a,now,cl(a.tx+e.deltaX,mx),cl(a.ty+e.deltaY,my));return;}"
	    "a={ix:el.scrollLeft,iy:el.scrollTop,t0:now,f:bez(0.42,0,0.58,1)};a.tx=cl(a.ix+e.deltaX,mx);a.ty=cl(a.iy+e.deltaY,my);"
	    "a.d=segdur(a.tx-a.ix,a.ty-a.iy);act.set(el,a);if(act.size===1)requestAnimationFrame(step);},{passive:false});})();",
	    WEBKIT_USER_CONTENT_INJECT_ALL_FRAMES, WEBKIT_USER_SCRIPT_INJECT_AT_DOCUMENT_START, NULL, NULL);
	webkit_user_content_manager_add_script(content_manager, wheel_script);
	webkit_user_script_unref(wheel_script);
	g_signal_connect(G_OBJECT(webview), "load-changed", G_CALLBACK(web_view_load_changed), NULL);
	g_signal_connect(G_OBJECT(webview), "notify::uri", G_CALLBACK(web_view_uri_changed), NULL);
	g_signal_connect(webview, "notify::title", G_CALLBACK(web_view_title_changed), wrapper);
	g_signal_connect(webview, "notify::favicon", G_CALLBACK(web_view_favicon_changed), wrapper);
	g_signal_connect(webview, "script-dialog", G_CALLBACK(script_dialog_cb), wrapper);
	g_signal_connect(webview, "notify::is-web-process-responsive", G_CALLBACK(renderer_responsiveness_changed), wrapper);
	g_signal_connect(webview, "web-process-terminated", G_CALLBACK(renderer_terminated), wrapper);
	g_signal_connect(webview, "decide-policy", G_CALLBACK(decide_policy), wrapper);
	g_signal_connect(webview, "context-menu", G_CALLBACK(context_menu_cb), NULL);
	g_signal_connect(webview, "mouse-target-changed", G_CALLBACK(mouse_target_changed_cb), wrapper);
	g_signal_connect(webview, "run-file-chooser", G_CALLBACK(run_file_chooser_cb), wrapper);
	g_signal_connect(webview, "permission-request", G_CALLBACK(permission_request_cb), wrapper);
	g_signal_connect(webview, "user-message-received", G_CALLBACK(user_message_received_cb), wrapper);
	g_signal_connect(webview, "enter-fullscreen", G_CALLBACK(enter_fullscreen_cb), wrapper);
	g_signal_connect(webview, "leave-fullscreen", G_CALLBACK(leave_fullscreen_cb), wrapper);
	WebKitFindController *find_controller = webkit_web_view_get_find_controller(WEBKIT_WEB_VIEW(webview));
	g_signal_connect(find_controller, "found-text", G_CALLBACK(found_text_cb), wrapper);
	g_signal_connect(find_controller, "failed-to-find-text", G_CALLBACK(failed_to_find_text_cb), wrapper);
	return _INTPTR(webview);
}

JNIEXPORT void JNICALL Java_android_webkit_WebView_native_1loadUrl(JNIEnv *env, jobject this, jlong widget_ptr, jstring url)
{
	if (!getenv("ATL_UGLY_ENABLE_WEBVIEW"))
		return;

	WebKitWebView *webview = _PTR(widget_ptr);
	const char *uri = _CSTRING(url);
	WebKitURIRequest *request = webkit_uri_request_new(uri);
	(*env)->ReleaseStringUTFChars(env, url, uri);
	load_request(env, this, webview, request);
	g_object_unref(request);
}

/* WebView.postUrl(): the form page (from Java) is loaded with the URL as its own; a script in a world of its own
 * (so it also runs with the page's scripts turned off, enable-javascript-markup) submits the form while the page
 * loads, WebKit's navigation then replaces the form page's history entry */
JNIEXPORT void JNICALL Java_android_webkit_WebView_native_1postUrl(JNIEnv *env, jobject this, jlong widget_ptr, jstring url, jbyteArray form, jstring form_id)
{
	if (!getenv("ATL_UGLY_ENABLE_WEBVIEW"))
		return;

	WebKitWebView *webview = _PTR(widget_ptr);
	post_set_stage(webview, POST_NONE);
	const char *id = _CSTRING(form_id);
	g_autofree char *source = g_strdup_printf("var form = document.getElementById('%s'); if (form) form.submit();", id);
	(*env)->ReleaseStringUTFChars(env, form_id, id);
	WebKitUserScript *script = webkit_user_script_new_for_world(source, WEBKIT_USER_CONTENT_INJECT_TOP_FRAME, WEBKIT_USER_SCRIPT_INJECT_AT_DOCUMENT_END, "atl-post", NULL, NULL);
	webkit_user_content_manager_add_script(webkit_web_view_get_user_content_manager(webview), script);
	g_object_set_data_full(G_OBJECT(webview), "atl-post-script", script, (GDestroyNotify)webkit_user_script_unref);
	post_set_stage(webview, POST_REQUESTED);
	jsize length = (*env)->GetArrayLength(env, form);
	jbyte *bytes = (*env)->GetByteArrayElements(env, form, NULL);
	g_autoptr(GBytes) data = g_bytes_new(bytes, length);
	(*env)->ReleaseByteArrayElements(env, form, bytes, JNI_ABORT);
	const char *uri = _CSTRING(url);
	app_load_begin(webview);
	webkit_web_view_load_bytes(webview, data, "text/html", "UTF-8", uri);
	(*env)->ReleaseStringUTFChars(env, url, uri);
}

JNIEXPORT void JNICALL Java_android_webkit_WebView_native_1reload(JNIEnv *env, jobject this, jlong widget_ptr)
{
	if (!getenv("ATL_UGLY_ENABLE_WEBVIEW"))
		return;
	WebKitWebView *webview = _PTR(widget_ptr);
	app_load_begin(webview);
	g_object_set_data(G_OBJECT(webview), "atl-reload", GINT_TO_POINTER(1));
	// Chromium reloads the entry, for a data load its data: the same load again (see struct data_load)
	struct data_load *load = data_load_shown(webview);
	if (load)
		data_load_start(webview, data_load_copy(load));
	else
		webkit_web_view_reload(webview);
}

/* WebView.loadUrl(String, Map): the additional headers go with the request of the page */
JNIEXPORT void JNICALL Java_android_webkit_WebView_native_1loadUrlWithHeaders(JNIEnv *env, jobject this, jlong widget_ptr, jstring url, jobjectArray headers)
{
	GtkWidget *webview = _PTR(widget_ptr);
	if (!WEBKIT_IS_WEB_VIEW(webview)) // WebViews are disabled, this is a plain View
		return;
	const char *uri = (*env)->GetStringUTFChars(env, url, NULL);
	WebKitURIRequest *request = webkit_uri_request_new(uri);
	(*env)->ReleaseStringUTFChars(env, url, uri);
	SoupMessageHeaders *http_headers = webkit_uri_request_get_http_headers(request); // NULL if not HTTP
	jsize count = headers ? (*env)->GetArrayLength(env, headers) : 0;
	for (jsize i = 0; http_headers && i + 1 < count; i += 2) {
		jstring jname = (*env)->GetObjectArrayElement(env, headers, i);
		jstring jvalue = (*env)->GetObjectArrayElement(env, headers, i + 1);
		if (jname && jvalue) {
			const char *name = (*env)->GetStringUTFChars(env, jname, NULL);
			const char *value = (*env)->GetStringUTFChars(env, jvalue, NULL);
			soup_message_headers_replace(http_headers, name, value);
			(*env)->ReleaseStringUTFChars(env, jname, name);
			(*env)->ReleaseStringUTFChars(env, jvalue, value);
		}
		if (jname)
			(*env)->DeleteLocalRef(env, jname);
		if (jvalue)
			(*env)->DeleteLocalRef(env, jvalue);
	}
	load_request(env, this, WEBKIT_WEB_VIEW(webview), request);
	g_object_unref(request);
}

JNIEXPORT void JNICALL Java_android_webkit_WebView_native_1stopLoading(JNIEnv *env, jobject this, jlong widget_ptr)
{
	GtkWidget *webview = _PTR(widget_ptr);
	if (WEBKIT_IS_WEB_VIEW(webview)) {
		cancel_pending_load(WEBKIT_WEB_VIEW(webview));
		webkit_web_view_stop_loading(WEBKIT_WEB_VIEW(webview));
	}
}

JNIEXPORT jboolean JNICALL Java_android_webkit_WebView_native_1canGoBackOrForward(JNIEnv *env, jobject this, jlong widget_ptr, jint steps)
{
	GtkWidget *webview = _PTR(widget_ptr);
	return WEBKIT_IS_WEB_VIEW(webview) && history_target(WEBKIT_WEB_VIEW(webview), steps) != NULL;
}

JNIEXPORT void JNICALL Java_android_webkit_WebView_native_1goBackOrForward(JNIEnv *env, jobject this, jlong widget_ptr, jint steps)
{
	GtkWidget *webview = _PTR(widget_ptr);
	if (!WEBKIT_IS_WEB_VIEW(webview))
		return;
	WebKitWebView *view = WEBKIT_WEB_VIEW(webview);
	WebKitBackForwardListItem *target = history_target(view, steps);
	if (!target)
		return;
	cancel_pending_load(view);
	webkit_web_view_go_to_back_forward_list_item(view, target);
}

/* AwContents.clearHistory() keeps only the current entry (NavigationController PruneAllButLastCommitted()) */
JNIEXPORT void JNICALL Java_android_webkit_WebView_native_1clearHistory(JNIEnv *env, jobject this, jlong widget_ptr)
{
	GtkWidget *webview = _PTR(widget_ptr);
	if (!WEBKIT_IS_WEB_VIEW(webview))
		return;
	WebKitBackForwardListItem *current = history_current(WEBKIT_WEB_VIEW(webview));
	if (!current)
		return;
	history_set_floor(WEBKIT_WEB_VIEW(webview), current, FALSE);
	history_set_ceiling(WEBKIT_WEB_VIEW(webview), current);
}

/* A parked view's blank document belongs to the previous widget. A new
 * load may already have a visible URI before its history entry commits. */
static gboolean showing_parked_page(WebKitWebView *view)
{
	return g_object_get_data(G_OBJECT(view), "atl-history-floor-excl") && !history_current(view) &&
	       !data_load_shown(view) && !g_strcmp0(webkit_web_view_get_uri(view), "about:blank");
}

/* Chromium (AwContents.getTitle() -> WebContentsImpl::GetTitle(), NavigationEntryImpl::GetTitleForDisplay()): the
 * title of the last committed page, the URL of a page without one (Chromium formats it for display with
 * url_formatter, not done here), and an empty string before a page has committed (the initial entry has an empty
 * URL); never null */
JNIEXPORT jstring JNICALL Java_android_webkit_WebView_native_1getTitle(JNIEnv *env, jobject this, jlong widget_ptr)
{
	GtkWidget *webview = _PTR(widget_ptr);
	if (!WEBKIT_IS_WEB_VIEW(webview) || showing_parked_page(WEBKIT_WEB_VIEW(webview)))
		return _JSTRING("");
	const char *title = webkit_web_view_get_title(WEBKIT_WEB_VIEW(webview));
	if (title && *title)
		return _JSTRING(title);
	WebKitBackForwardListItem *current = history_current(WEBKIT_WEB_VIEW(webview));
	struct data_load *load = data_load_shown(WEBKIT_WEB_VIEW(webview));
	const char *uri = load ? load->history_url : current ? webkit_back_forward_list_item_get_uri(current) : NULL;
	return _JSTRING(uri ? uri : "");
}

// the active URI: the requested one as soon as a load is started, NULL before the first load
JNIEXPORT jstring JNICALL Java_android_webkit_WebView_native_1getUrl(JNIEnv *env, jobject this, jlong widget_ptr)
{
	GtkWidget *webview = _PTR(widget_ptr);
	if (!WEBKIT_IS_WEB_VIEW(webview))
		return NULL;
	WebKitWebView *view = WEBKIT_WEB_VIEW(webview);
	if (showing_parked_page(view))
		return NULL;
	const char *uri = webkit_web_view_get_uri(view);
	return uri ? _JSTRING(uri) : NULL;
}

// the URL first asked for the current entry, before redirects
JNIEXPORT jstring JNICALL Java_android_webkit_WebView_native_1getOriginalUrl(JNIEnv *env, jobject this, jlong widget_ptr)
{
	GtkWidget *webview = _PTR(widget_ptr);
	if (!WEBKIT_IS_WEB_VIEW(webview))
		return NULL;
	WebKitBackForwardListItem *current = history_current(WEBKIT_WEB_VIEW(webview));
	struct data_load *load = data_load_shown(WEBKIT_WEB_VIEW(webview));
	const char *uri = load ? load->entry_url : current ? webkit_back_forward_list_item_get_original_uri(current) : NULL;
	return uri ? _JSTRING(uri) : NULL;
}

// the DER form of the page's server certificate, NULL without one (not loaded over TLS)
JNIEXPORT jbyteArray JNICALL Java_android_webkit_WebView_native_1getCertificate(JNIEnv *env, jobject this, jlong widget_ptr)
{
	GtkWidget *webview = _PTR(widget_ptr);
	GTlsCertificate *certificate = NULL;
	if (!WEBKIT_IS_WEB_VIEW(webview) || !webkit_web_view_get_tls_info(WEBKIT_WEB_VIEW(webview), &certificate, NULL) || !certificate)
		return NULL;
	GByteArray *der = NULL;
	g_object_get(certificate, "certificate", &der, NULL);
	if (!der)
		return NULL;
	jbyteArray result = (*env)->NewByteArray(env, der->len);
	(*env)->SetByteArrayRegion(env, result, 0, der->len, (const jbyte *)der->data);
	g_byte_array_unref(der);
	return result;
}

/* capturePicture(): the page's visible part as WebKit last drew it (the widget's render node) is drawn into the
 * Bitmap's surface (Bitmap.getSurfaceForWrite()) with cairo; false when there is no such drawing */
JNIEXPORT jboolean JNICALL Java_android_webkit_WebView_native_1capturePicture(JNIEnv *env, jobject this, jlong widget_ptr, jobject bitmap)
{
	GtkWidget *webview = _PTR(widget_ptr);
	if (!WEBKIT_IS_WEB_VIEW(webview))
		return JNI_FALSE;
	int width = gtk_widget_get_width(webview);
	int height = gtk_widget_get_height(webview);
	if (width <= 0 || height <= 0)
		return JNI_FALSE;
	GdkPaintable *paintable = gtk_widget_paintable_new(webview);
	GtkSnapshot *snapshot = gtk_snapshot_new();
	gdk_paintable_snapshot(paintable, snapshot, width, height);
	g_object_unref(paintable);
	GskRenderNode *node = gtk_snapshot_free_to_node(snapshot);
	if (!node)
		return JNI_FALSE;
	jclass bitmap_class = (*env)->GetObjectClass(env, bitmap);
	(*env)->MonitorEnter(env, bitmap);
	cairo_t *cr = cairo_create(_PTR((*env)->CallLongMethod(env, bitmap, (*env)->GetMethodID(env, bitmap_class, "getSurfaceForWrite", "()J"))));
	gsk_render_node_draw(node, cr);
	cairo_destroy(cr);
	(*env)->MonitorExit(env, bitmap);
	gsk_render_node_unref(node);
	return JNI_TRUE;
}

/* findAllAsync(): Chromium's find in page is case insensitive and wraps around; the result comes to
 * internalFindResult() */
JNIEXPORT void JNICALL Java_android_webkit_WebView_native_1findAll(JNIEnv *env, jobject this, jlong widget_ptr, jstring text)
{
	GtkWidget *webview = _PTR(widget_ptr);
	if (!WEBKIT_IS_WEB_VIEW(webview))
		return;
	WebKitFindController *find_controller = webkit_web_view_get_find_controller(WEBKIT_WEB_VIEW(webview));
	const char *search_text = (*env)->GetStringUTFChars(env, text, NULL);
	if (search_text[0])
		webkit_find_controller_search(find_controller, search_text, WEBKIT_FIND_OPTIONS_CASE_INSENSITIVE | WEBKIT_FIND_OPTIONS_WRAP_AROUND, G_MAXUINT);
	else
		webkit_find_controller_search_finish(find_controller);
	(*env)->ReleaseStringUTFChars(env, text, search_text);
}

JNIEXPORT void JNICALL Java_android_webkit_WebView_native_1findNext(JNIEnv *env, jobject this, jlong widget_ptr, jboolean forward)
{
	GtkWidget *webview = _PTR(widget_ptr);
	if (!WEBKIT_IS_WEB_VIEW(webview))
		return;
	WebKitFindController *find_controller = webkit_web_view_get_find_controller(WEBKIT_WEB_VIEW(webview));
	if (forward)
		webkit_find_controller_search_next(find_controller);
	else
		webkit_find_controller_search_previous(find_controller);
}

JNIEXPORT void JNICALL Java_android_webkit_WebView_native_1clearMatches(JNIEnv *env, jobject this, jlong widget_ptr)
{
	GtkWidget *webview = _PTR(widget_ptr);
	if (WEBKIT_IS_WEB_VIEW(webview))
		webkit_find_controller_search_finish(webkit_web_view_get_find_controller(WEBKIT_WEB_VIEW(webview)));
}

/* AwContents.clearCache(): the memory cache, and with includeDiskFiles the disk cache, of all WebViews */
JNIEXPORT void JNICALL Java_android_webkit_WebView_native_1clearCache(JNIEnv *env, jobject this, jlong widget_ptr, jboolean include_disk_files)
{
	GtkWidget *webview = _PTR(widget_ptr);
	if (!WEBKIT_IS_WEB_VIEW(webview))
		return;
	WebKitWebsiteDataManager *manager = webkit_network_session_get_website_data_manager(webkit_web_view_get_network_session(WEBKIT_WEB_VIEW(webview)));
	WebKitWebsiteDataTypes types = WEBKIT_WEBSITE_DATA_MEMORY_CACHE | (include_disk_files ? WEBKIT_WEBSITE_DATA_DISK_CACHE : 0);
	webkit_website_data_manager_clear(manager, types, 0, NULL, NULL, NULL);
}

JNIEXPORT void JNICALL Java_android_webkit_WebView_native_1loadDataWithBaseURL(JNIEnv *env, jobject this, jlong widget_ptr, jstring base_url, jbyteArray data, jstring mime_type, jstring history_url, jstring entry_url)
{
	if (!getenv("ATL_UGLY_ENABLE_WEBVIEW"))
		return;

	WebKitWebView *webview = _PTR(widget_ptr);
	struct data_load *load = g_new(struct data_load, 1);
	jsize length = (*env)->GetArrayLength(env, data);
	jbyte *bytes = (*env)->GetByteArrayElements(env, data, NULL);
	load->data = g_bytes_new(bytes, length);
	(*env)->ReleaseByteArrayElements(env, data, bytes, JNI_ABORT);
	jstring strings[] = {mime_type, base_url, history_url, entry_url};
	char **copies[] = {&load->mime_type, &load->base_url, &load->history_url, &load->entry_url};
	for (uint32_t i = 0; i < 4; i++) {
		const char *string = (*env)->GetStringUTFChars(env, strings[i], NULL);
		*copies[i] = g_strdup(string);
		(*env)->ReleaseStringUTFChars(env, strings[i], string);
	}
	app_load_begin(webview);
	data_load_start(webview, load);
}

/* WebView.getUrl(): the history URL while the page of a data load is shown (no other load has started), NULL
 * otherwise */
JNIEXPORT jstring JNICALL Java_android_webkit_WebView_native_1getDataHistoryUrl(JNIEnv *env, jobject this, jlong widget_ptr)
{
	GtkWidget *webview = _PTR(widget_ptr);
	if (!WEBKIT_IS_WEB_VIEW(webview))
		return NULL;
	struct data_load *load = data_load_shown(WEBKIT_WEB_VIEW(webview));
	if (!load || g_strcmp0(webkit_web_view_get_uri(WEBKIT_WEB_VIEW(webview)), load->uri))
		return NULL;
	return _JSTRING(load->history_url);
}

/* WebKit serializes the entire list. Never export a parked widget's old entries
 * or entries the app discarded with clearHistory(). */
JNIEXPORT jbyteArray JNICALL Java_android_webkit_WebView_native_1saveSession(JNIEnv *env, jobject this, jlong widget_ptr, jint visible_count)
{
	WebKitWebView *view = _PTR(widget_ptr);
	if (!WEBKIT_IS_WEB_VIEW(view) || data_load_shown(view) || visible_count <= 0)
		return NULL;
	WebKitBackForwardList *list = webkit_web_view_get_back_forward_list(view);
	if (webkit_back_forward_list_get_length(list) != (guint)visible_count)
		return NULL;
	WebKitWebViewSessionState *state = webkit_web_view_get_session_state(view);
	if (!state)
		return NULL;
	g_autoptr(GBytes) bytes = webkit_web_view_session_state_serialize(state);
	webkit_web_view_session_state_unref(state);
	if (!bytes || !g_bytes_get_size(bytes) || g_bytes_get_size(bytes) > G_MAXINT)
		return NULL;
	jsize size = g_bytes_get_size(bytes);
	jbyteArray result = (*env)->NewByteArray(env, size);
	if (result)
		(*env)->SetByteArrayRegion(env, result, 0, size, g_bytes_get_data(bytes, NULL));
	return result;
}

JNIEXPORT jboolean JNICALL Java_android_webkit_WebView_native_1restoreSession(JNIEnv *env, jobject this, jlong widget_ptr, jbyteArray session)
{
	WebKitWebView *view = _PTR(widget_ptr);
	if (!WEBKIT_IS_WEB_VIEW(view))
		return JNI_FALSE;
	WebKitBackForwardList *list = webkit_web_view_get_back_forward_list(view);
	WebKitBackForwardListItem *current = webkit_back_forward_list_get_current_item(list);
	if (history_current(view) || data_load_shown(view))
		return JNI_FALSE;
	jsize size = (*env)->GetArrayLength(env, session);
	jbyte *data = (*env)->GetByteArrayElements(env, session, NULL);
	if (!data)
		return JNI_FALSE;
	g_autoptr(GBytes) bytes = g_bytes_new(data, size);
	(*env)->ReleaseByteArrayElements(env, session, data, JNI_ABORT);
	WebKitWebViewSessionState *state = webkit_web_view_session_state_new(bytes);
	if (!state)
		return JNI_FALSE;
	cancel_pending_load(view);
	webkit_web_view_restore_session_state(view, state);
	webkit_web_view_session_state_unref(state);
	WebKitBackForwardListItem *restored = webkit_back_forward_list_get_current_item(list);
	if (!restored || restored == current)
		return JNI_FALSE;
	history_set_floor(view, NULL, FALSE);
	history_set_ceiling(view, NULL);
	/* Restoring the list alone does not navigate to its current entry. */
	webkit_web_view_go_to_back_forward_list_item(view, restored);
	return JNI_TRUE;
}

/* WebView.copyBackForwardList(): URL, original URL and title of each entry of this WebView's history
 * (history_extent(), so the list agrees with canGoBack()/canGoForward()), the index of the current one in
 * current_index[0]; none before the first page. A page of loadDataWithBaseURL() has no entry (see struct data_load) */
JNIEXPORT jobjectArray JNICALL Java_android_webkit_WebView_native_1getHistory(JNIEnv *env, jobject this, jlong widget_ptr, jintArray current_index)
{
	GtkWidget *webview = _PTR(widget_ptr);
	GPtrArray *entries = g_ptr_array_new();
	jint index = -1;
	if (WEBKIT_IS_WEB_VIEW(webview) && history_current(WEBKIT_WEB_VIEW(webview))) {
		WebKitWebView *web_view = WEBKIT_WEB_VIEW(webview);
		WebKitBackForwardList *list = webkit_web_view_get_back_forward_list(web_view);
		index = history_extent(web_view, -1, G_MAXINT);
		gint forward = history_extent(web_view, 1, G_MAXINT);
		for (gint i = -index; i <= forward; i++) {
			WebKitBackForwardListItem *item = webkit_back_forward_list_get_nth_item(list, i);
			const char *title = webkit_back_forward_list_item_get_title(item);
			g_ptr_array_add(entries, (gpointer)webkit_back_forward_list_item_get_uri(item));
			g_ptr_array_add(entries, (gpointer)webkit_back_forward_list_item_get_original_uri(item));
			g_ptr_array_add(entries, (gpointer)(title ? title : ""));
		}
	}
	jobjectArray array = (*env)->NewObjectArray(env, entries->len, (*env)->FindClass(env, "java/lang/String"), NULL);
	for (uint32_t i = 0; array && i < entries->len; i++) {
		const char *value = g_ptr_array_index(entries, i);
		if (!value)
			continue;
		jstring string = _JSTRING(value);
		if (!string)
			break;
		(*env)->SetObjectArrayElement(env, array, i, string);
		(*env)->DeleteLocalRef(env, string);
		if ((*env)->ExceptionCheck(env))
			break;
	}
	g_ptr_array_free(entries, TRUE);
	if (!(*env)->ExceptionCheck(env))
		(*env)->SetIntArrayRegion(env, current_index, 0, 1, &index);
	return array;
}

// WebKit must be called on the GTK thread, while CookieManager reads
// are synchronous and are also issued by worker threads. Never leave
// callbacks pointing into the caller's stack after a delayed reply.
struct cookie_read {
	GAsyncQueue *queue;
	char *url;
	GList *cookies;
};

static void cookie_read_free(gpointer value)
{
	struct cookie_read *read = value;
	g_list_free_full(read->cookies, (GDestroyNotify)soup_cookie_free);
	g_free(read->url);
	g_free(read);
}

static void cookies_read_cb(GObject *manager, GAsyncResult *res, gpointer user_data)
{
	struct cookie_read *read = user_data;
	GAsyncQueue *queue = read->queue;
	read->cookies = read->url ? webkit_cookie_manager_get_cookies_finish(WEBKIT_COOKIE_MANAGER(manager), res, NULL)
	                          : webkit_cookie_manager_get_all_cookies_finish(WEBKIT_COOKIE_MANAGER(manager), res, NULL);
	g_async_queue_push(queue, read);
	g_async_queue_unref(queue);
}

static gboolean cookie_read_on_main(gpointer data)
{
	struct cookie_read *read = data;
	WebKitCookieManager *manager = webkit_network_session_get_cookie_manager(webkit_network_session_get_default());
	if (read->url)
		webkit_cookie_manager_get_cookies(manager, read->url, NULL, cookies_read_cb, read);
	else
		webkit_cookie_manager_get_all_cookies(manager, NULL, cookies_read_cb, read);
	return G_SOURCE_REMOVE;
}

static GList *read_cookies(const char *url)
{
	GAsyncQueue *queue = g_async_queue_new_full(cookie_read_free);
	struct cookie_read *read = g_new0(struct cookie_read, 1);
	read->queue = g_async_queue_ref(queue);
	read->url = g_strdup(url);
	if (g_thread_self() == main_thread_id) {
		cookie_read_on_main(read);
		while (!(read = g_async_queue_try_pop(queue)))
			g_main_context_iteration(g_main_context_default(), TRUE);
	} else {
		g_idle_add_full(G_PRIORITY_DEFAULT, cookie_read_on_main, read, NULL);
		read = g_async_queue_timeout_pop(queue, 5 * G_TIME_SPAN_SECOND);
	}
	g_async_queue_unref(queue);
	if (!read) return NULL;
	GList *cookies = g_steal_pointer(&read->cookies);
	cookie_read_free(read);
	return cookies;
}

JNIEXPORT jstring JNICALL Java_android_webkit_CookieManager_native_1getCookie(JNIEnv *env, jobject this, jstring url)
{
	if (!url || !getenv("ATL_UGLY_ENABLE_WEBVIEW"))
		return NULL;
	const char *uri = _CSTRING(url);
	if (!uri) return NULL;
	GList *cookies = read_cookies(uri);
	(*env)->ReleaseStringUTFChars(env, url, uri);
	if (!cookies) return NULL;

	GString *cookie_string = g_string_new(NULL);
	for (GList *l = cookies; l; l = l->next) {
		SoupCookie *cookie = l->data;
		g_string_append_printf(cookie_string, "%s%s=%s", l == cookies ? "" : "; ", soup_cookie_get_name(cookie), soup_cookie_get_value(cookie));
	}
	g_list_free_full(cookies, (GDestroyNotify)soup_cookie_free);
	jstring ret = _JSTRING(cookie_string->str);
	g_string_free(cookie_string, TRUE);
	return ret;
}

JNIEXPORT jboolean JNICALL Java_android_webkit_CookieManager_native_1hasCookies(JNIEnv *env, jclass class)
{
	if (!getenv("ATL_UGLY_ENABLE_WEBVIEW")) return JNI_FALSE;
	GList *cookies = read_cookies(NULL);
	gboolean present = cookies != NULL;
	g_list_free_full(cookies, (GDestroyNotify)soup_cookie_free);
	return present;
}

/* WebKit's cookie store belongs to the main thread; CookieManager may be used from any thread, so the change
 * runs there (at once when called on it) */
static gboolean add_cookie_on_main(gpointer cookie)
{
	WebKitCookieManager *cookie_manager = webkit_network_session_get_cookie_manager(webkit_network_session_get_default());
	webkit_cookie_manager_add_cookie(cookie_manager, cookie, NULL, NULL, NULL);
	soup_cookie_free(cookie);
	return G_SOURCE_REMOVE;
}

/* CookieManager.setCookie(): the value is a Set-Cookie header for the URL; FALSE if it is not a valid cookie
 * for it (e.g. a Domain the URL's host is not in) */
JNIEXPORT jboolean JNICALL Java_android_webkit_CookieManager_native_1setCookie(JNIEnv *env, jclass class, jstring url, jstring value)
{
	if (!getenv("ATL_UGLY_ENABLE_WEBVIEW"))
		return JNI_FALSE;
	const char *uri = (*env)->GetStringUTFChars(env, url, NULL);
	GUri *origin = g_uri_parse(uri, G_URI_FLAGS_ENCODED, NULL);
	(*env)->ReleaseStringUTFChars(env, url, uri);
	if (!origin)
		return JNI_FALSE;
	const char *header = (*env)->GetStringUTFChars(env, value, NULL);
	SoupCookie *cookie = soup_cookie_parse(header, origin);
	(*env)->ReleaseStringUTFChars(env, value, header);
	g_uri_unref(origin);
	if (!cookie)
		return JNI_FALSE;
	g_main_context_invoke(NULL, add_cookie_on_main, cookie);
	return JNI_TRUE;
}

static gboolean remove_all_cookies_on_main(gpointer user_data)
{
	WebKitWebsiteDataManager *manager = webkit_network_session_get_website_data_manager(webkit_network_session_get_default());
	webkit_website_data_manager_clear(manager, WEBKIT_WEBSITE_DATA_COOKIES, 0, NULL, NULL, NULL);
	return G_SOURCE_REMOVE;
}

JNIEXPORT void JNICALL Java_android_webkit_CookieManager_native_1removeAllCookies(JNIEnv *env, jclass class)
{
	if (!getenv("ATL_UGLY_ENABLE_WEBVIEW"))
		return;
	g_main_context_invoke(NULL, remove_all_cookies_on_main, NULL);
}

/* CookieManager.removeSessionCookies(): the cookies without an expiry date go, on the main thread; the calling
 * thread waits for the result */
enum cookie_update { REMOVE_SESSION, REMOVE_EXPIRED, SYNC_STORAGE };
struct cookie_update_request {
	enum cookie_update mode;
	GAsyncQueue *done;
	guint pending;
	gboolean removed;
};

static void cookie_update_step(struct cookie_update_request *data)
{
	if (--data->pending) return;
	g_async_queue_push(data->done, GINT_TO_POINTER(data->removed ? 1 : 2));
	g_async_queue_unref(data->done);
	g_free(data);
}

static void cookie_deleted_cb(GObject *cookie_manager, GAsyncResult *res, gpointer user_data)
{
	struct cookie_update_request *data = user_data;
	if (webkit_cookie_manager_delete_cookie_finish(WEBKIT_COOKIE_MANAGER(cookie_manager), res, NULL))
		data->removed = TRUE;
	cookie_update_step(data);
}

static void cookies_listed_cb(GObject *cookie_manager, GAsyncResult *res, gpointer user_data)
{
	struct cookie_update_request *data = user_data;
	GList *cookies = webkit_cookie_manager_get_all_cookies_finish(WEBKIT_COOKIE_MANAGER(cookie_manager), res, NULL);
	g_autoptr(GDateTime) now = g_date_time_new_now_utc();
	for (GList *l = cookies; l && data->mode != SYNC_STORAGE; l = l->next) {
		GDateTime *expires = soup_cookie_get_expires(l->data);
		if (data->mode == REMOVE_SESSION ? expires != NULL : (!expires || g_date_time_compare(expires, now) > 0))
			continue;
		data->pending++;
		webkit_cookie_manager_delete_cookie(WEBKIT_COOKIE_MANAGER(cookie_manager), l->data, NULL, cookie_deleted_cb, data);
	}
	g_list_free_full(cookies, (GDestroyNotify)soup_cookie_free);
	cookie_update_step(data);
}

static gboolean cookie_update_on_main(gpointer data)
{
	webkit_cookie_manager_get_all_cookies(webkit_network_session_get_cookie_manager(webkit_network_session_get_default()), NULL, cookies_listed_cb, data);
	return G_SOURCE_REMOVE;
}

static jboolean synchronize_cookies(enum cookie_update mode)
{
	if (!getenv("ATL_UGLY_ENABLE_WEBVIEW")) return JNI_FALSE;
	GAsyncQueue *done = g_async_queue_new();
	struct cookie_update_request *data = g_new0(struct cookie_update_request, 1);
	data->mode = mode;
	data->pending = 1;
	data->done = g_async_queue_ref(done);
	gpointer answer;
	if (g_thread_self() == main_thread_id) {
		cookie_update_on_main(data);
		while (!(answer = g_async_queue_try_pop(done)))
			g_main_context_iteration(g_main_context_default(), TRUE);
	} else {
		g_idle_add_full(G_PRIORITY_DEFAULT, cookie_update_on_main, data, NULL);
		answer = g_async_queue_timeout_pop(done, 5 * G_TIME_SPAN_SECOND);
	}
	g_async_queue_unref(done);
	return GPOINTER_TO_INT(answer) == 1;
}

JNIEXPORT jboolean JNICALL Java_android_webkit_CookieManager_native_1removeSessionCookies(JNIEnv *env, jclass class)
{
	return synchronize_cookies(REMOVE_SESSION);
}

JNIEXPORT void JNICALL Java_android_webkit_CookieManager_native_1synchronizeCookies(JNIEnv *env, jclass class, jboolean remove_expired)
{
	// WebKit persists cookies itself. A read round trip through its cookie
	// manager waits for earlier operations without opening its database.
	synchronize_cookies(remove_expired ? REMOVE_EXPIRED : SYNC_STORAGE);
}

static gboolean set_accept_policy_on_main(gpointer policy)
{
	WebKitCookieManager *cookie_manager = webkit_network_session_get_cookie_manager(webkit_network_session_get_default());
	webkit_cookie_manager_set_accept_policy(cookie_manager, GPOINTER_TO_INT(policy));
	return G_SOURCE_REMOVE;
}

// policy: 0 accept always, 1 never, 2 not from third parties (WebKitCookieAcceptPolicy)
JNIEXPORT void JNICALL Java_android_webkit_CookieManager_native_1setAcceptPolicy(JNIEnv *env, jclass class, jint policy)
{
	if (!getenv("ATL_UGLY_ENABLE_WEBVIEW"))
		return;
	g_main_context_invoke(NULL, set_accept_policy_on_main, GINT_TO_POINTER(policy));
}

JNIEXPORT void JNICALL Java_android_webkit_WebView_native_1addJavascriptInterface(JNIEnv *env, jobject this, jlong widget_ptr, jstring name, jstring method_names)
{
	if (!getenv("ATL_UGLY_ENABLE_WEBVIEW"))
		return;

	WebKitWebView *webview = _PTR(widget_ptr);
	/* window.<name>.<method>(args...) asks the Java bridge (see java_bridge_request_cb()) with a synchronous request:
	 * "<name>\1<method>\1<typeof>:<value>..." (null as "null:"), answered by "u" (undefined), "n" (null), "b<bool>",
	 * "d<number>", "s<string>" or "e<error>", which throws like Chromium's bridge does. */
	char *source = g_strdup_printf(
	    "(function(){var o={};'%s'.split(',').forEach(function(m){o[m]=function(){"
	    "var a=['%s',m];for(var i=0;i<arguments.length;i++){var x=arguments[i],t=typeof x;"
	    "a.push(x===null?'null:':t+':'+(t==='number'||t==='boolean'||t==='string'?String(x):''));}"
	    "var r=new XMLHttpRequest();r.open('POST','" JAVA_BRIDGE_SCHEME "://call',false);r.send(a.join('\\u0001'));"
	    "var t=r.responseText,v=t.substring(1);"
	    "switch(t.charAt(0)){case 'e':throw new Error('Error invoking '+m+': '+v);case 'b':return v==='true';"
	    "case 'd':return Number(v);case 's':return v;case 'n':return null;}};});"
	    "window['%s']=o;})();",
	    _CSTRING(method_names), _CSTRING(name), _CSTRING(name));
	WebKitUserScript *script = webkit_user_script_new(source, WEBKIT_USER_CONTENT_INJECT_ALL_FRAMES, WEBKIT_USER_SCRIPT_INJECT_AT_DOCUMENT_START, NULL, NULL);
	webkit_user_content_manager_add_script(webkit_web_view_get_user_content_manager(webview), script);
	webkit_user_script_unref(script);
	g_free(source);
}

JNIEXPORT void JNICALL Java_android_webkit_WebView_native_1evaluateJavascript(JNIEnv *env, jobject this, jlong widget_ptr, jstring script, jobject callback)
{
	if (!getenv("ATL_UGLY_ENABLE_WEBVIEW") || !script)
		return;

	WebKitWebView *webview = _PTR(widget_ptr);
	const jchar *chars = (*env)->GetStringChars(env, script, NULL);
	if (!chars)
		return;
	glong length;
	g_autofree gchar *source = g_utf16_to_utf8(chars, (*env)->GetStringLength(env, script), NULL, &length, NULL);
	(*env)->ReleaseStringChars(env, script, chars);
	if (!source)
		return;
	struct evaluate_js_data *data = g_new(struct evaluate_js_data, 1);
	data->wrapper = g_object_ref(WRAPPER_WIDGET(web_view_wrapper(GTK_WIDGET(webview))));
	data->callback = callback ? (*env)->NewGlobalRef(env, callback) : NULL;
	webkit_web_view_evaluate_javascript(webview, source, length, NULL, NULL, NULL, evaluate_js_cb, data);
}

JNIEXPORT void JNICALL Java_android_webkit_WebView_native_1setBackgroundColor(JNIEnv *env, jobject this, jlong widget_ptr, jint color)
{
	WebKitWebView *webview = _PTR(widget_ptr);
	if (!WEBKIT_IS_WEB_VIEW(webview)) // destroyed, or WebViews are disabled
		return;
	GdkRGBA rgba = {
		.red = ((color >> 16) & 0xFF) / 255.f,
		.green = ((color >> 8) & 0xFF) / 255.f,
		.blue = (color & 0xFF) / 255.f,
		.alpha = ((color >> 24) & 0xFF) / 255.f,
	};
	webkit_web_view_set_background_color(webview, &rgba);
}

/* WebView.onTouchEvent() got ACTION_CANCEL: an ancestor ViewGroup intercepted the touch sequence. Android's
 * WebView passes the cancel on to the page (pointercancel). WebKitGTK only knows GDK events and gets none for
 * the rest of the sequence, so gesture code in the page would wait for a pointerup that never comes. */
JNIEXPORT void JNICALL Java_android_webkit_WebView_native_1firePointerCancel(JNIEnv *env, jobject this, jlong widget_ptr)
{
	GtkWidget *webview = _PTR(widget_ptr);
	if (!WEBKIT_IS_WEB_VIEW(webview)) // destroyed, or WebViews are disabled
		return;

	webkit_web_view_evaluate_javascript(WEBKIT_WEB_VIEW(webview), "window.__atl_pointercancel&&__atl_pointercancel()", -1, NULL, NULL, NULL, NULL, NULL);
}

/* WebView.onScrollChanged(): the app scrolled the WebView, scroll the page (AwScrollOffsetManager.scrollNativeTo()) */
JNIEXPORT void JNICALL Java_android_webkit_WebView_native_1scrollTo(JNIEnv *env, jobject this, jlong widget_ptr, jfloat x, jfloat y)
{
	GtkWidget *webview = _PTR(widget_ptr);
	if (!WEBKIT_IS_WEB_VIEW(webview)) // destroyed, or WebViews are disabled
		return;

	char x_str[G_ASCII_DTOSTR_BUF_SIZE], y_str[G_ASCII_DTOSTR_BUF_SIZE];
	char *script = g_strdup_printf("scrollTo(%s,%s)", g_ascii_dtostr(x_str, sizeof(x_str), x), g_ascii_dtostr(y_str, sizeof(y_str), y));
	webkit_web_view_evaluate_javascript(WEBKIT_WEB_VIEW(webview), script, -1, NULL, NULL, NULL, NULL, NULL);
	g_free(script);
}

/* WebView.setVerticalScrollBarEnabled(): Android's WebView then draws no vertical scrollbar for the page.
 * WebKitGTK has no setting for its own scrollbars, and its ::-webkit-scrollbar:vertical does not hide one axis
 * alone (tested with 2.54), so a user style sheet hides both; pages rarely scroll sideways. The sheet belongs to
 * this view's own user content manager, so only its page restyles, and apps turn the scrollbar off before they
 * load the page. */
JNIEXPORT void JNICALL Java_android_webkit_WebView_native_1setVerticalScrollBarEnabled(JNIEnv *env, jobject this, jlong widget_ptr, jboolean enabled)
{
	set_user_style(_PTR(widget_ptr), "atl-scrollbar-style", !enabled, "html{scrollbar-width:none!important}",
	               WEBKIT_USER_CONTENT_INJECT_TOP_FRAME);
}

/* WebView.destroy(): release the page in the (shared) web process (see park_web_view()). Until then every page an
 * app has shown stays loaded and keeps working (styles, scripts, timers). The Java object stays a View that the
 * app may still remove from its parent, so an empty widget takes the WebKitWebView's place in the wrapper; the
 * WebView methods ignore further calls, like on Android. */
JNIEXPORT jlong JNICALL Java_android_webkit_WebView_native_1destroy(JNIEnv *env, jobject this, jlong widget_ptr)
{
	GtkWidget *webview = _PTR(widget_ptr);
	if (!WEBKIT_IS_WEB_VIEW(webview)) // WebViews are disabled, this is a plain View
		return widget_ptr;

	GtkWidget *wrapper = gtk_widget_get_parent(webview);
	park_web_view(WEBKIT_WEB_VIEW(webview), wrapper);
	gtk_widget_unparent(webview);
	g_object_weak_unref(G_OBJECT(wrapper), wrapper_finalized, webview);
	g_queue_push_tail(&parked_web_views, webview);

	GtkWidget *placeholder = gtk_box_new(GTK_ORIENTATION_VERTICAL, 0);
	wrapper_widget_set_child(WRAPPER_WIDGET(wrapper), placeholder);
	return _INTPTR(placeholder);
}

/* WebSettings: a property of the view's WebKitSettings */
JNIEXPORT void JNICALL Java_android_webkit_WebView_native_1setBooleanSetting(JNIEnv *env, jobject this, jlong widget_ptr, jstring name, jboolean value)
{
	WebKitWebView *webview = _PTR(widget_ptr);
	if (!WEBKIT_IS_WEB_VIEW(webview)) // destroyed, or WebViews are disabled
		return;
	const char *name_str = (*env)->GetStringUTFChars(env, name, NULL);
	g_object_set(webkit_web_view_get_settings(webview), name_str, (gboolean)value, NULL);
	(*env)->ReleaseStringUTFChars(env, name, name_str);
}

JNIEXPORT void JNICALL Java_android_webkit_WebView_native_1setStringSetting(JNIEnv *env, jobject this, jlong widget_ptr, jstring name, jstring value)
{
	WebKitWebView *webview = _PTR(widget_ptr);
	if (!WEBKIT_IS_WEB_VIEW(webview) || !value)
		return;
	const char *name_str = (*env)->GetStringUTFChars(env, name, NULL);
	const char *value_str = (*env)->GetStringUTFChars(env, value, NULL);
	g_object_set(webkit_web_view_get_settings(webview), name_str, value_str, NULL);
	(*env)->ReleaseStringUTFChars(env, value, value_str);
	(*env)->ReleaseStringUTFChars(env, name, name_str);
}

JNIEXPORT void JNICALL Java_android_webkit_WebView_native_1setPreferredLanguage(JNIEnv *env, jclass class, jstring language)
{
	if (!getenv("ATL_UGLY_ENABLE_WEBVIEW")) // no WebKit, see native_constructor()
		return;
	const char *language_str = (*env)->GetStringUTFChars(env, language, NULL);
	const char *languages[] = {language_str, NULL};
	webkit_web_context_set_preferred_languages(webkit_web_context_get_default(), languages);
	(*env)->ReleaseStringUTFChars(env, language, language_str);
}
