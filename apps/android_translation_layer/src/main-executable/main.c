// for dladdr
#define _GNU_SOURCE

#include <cairo-svg.h>
#include <fontconfig/fontconfig.h>
#include <pango/pangofc-fontmap.h>
#include <gdk/wayland/gdkwayland.h>
#include <gtk/gtk.h>
#include <libportal/portal.h>

#include "../api-impl-jni/defines.h"
#include "../api-impl-jni/util.h"
#include "../api-impl-jni/app/android_app_Activity.h"
#include "../api-impl-jni/content/android_content_Context.h"

#include "actions.h"
#include "back_button.h"
#include "libc_bio_path_overrides.h"
#include "navigation_bar.h"
#include "system_theme.h"
#include "zygote.h"
#include "apk_abi.h"

#include <dlfcn.h>
#include <errno.h>
#include <libgen.h>
#include <locale.h>
#include <pthread.h>
#include <signal.h>
#include <stdio.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/resource.h>
#include <sys/stat.h>
#include <unistd.h>

#ifndef DEFFILEMODE
	#define DEFFILEMODE (S_IRUSR | S_IWUSR | S_IRGRP | S_IWGRP | S_IROTH | S_IWOTH) /* 0666*/
#endif

#ifdef __x86_64__
	#define NATIVE_ARCH "x86_64"
#elifdef __i386__
	#define NATIVE_ARCH "x86"
#elifdef __aarch64__
	#define NATIVE_ARCH "arm64-v8a"
#elifdef __arm__
	#define NATIVE_ARCH "armeabi-v7a"
#else
	#error unknown native architecture
#endif

/* The native bridge: a library that runs native code of another ABI (build options native_bridge and
 * native_bridge_abi, empty when there is none). AOSP names it in ro.dalvik.vm.native.bridge, AndroidRuntime
 * passes it as -XX:NativeBridge=, and ro.product.cpu.abilist of such a device goes on with the bridged ABI. */
#ifndef ATL_NATIVE_BRIDGE
	#define ATL_NATIVE_BRIDGE ""
#endif
#ifndef ATL_NATIVE_BRIDGE_ABI
	#define ATL_NATIVE_BRIDGE_ABI ""
#endif

static const char *native_bridge(void)
{
	static int available = -1;
	static char *path;
	if (available < 0) {
		/* relative to ATL's installation when the bridge is installed with it (see atl_install_path()) */
		path = atl_install_path(ATL_NATIVE_BRIDGE);
		available = ATL_NATIVE_BRIDGE[0] && ATL_NATIVE_BRIDGE_ABI[0] && !access(path, R_OK);
	}
	return available ? path : NULL;
}

/* What Berberis (Digitalis) needs to know about this host, set before ART loads it; settings already in the
 * environment win. ATL runs on glibc with bionic_translation as the bionic layer, so the guest's thread
 * records come from the bridge (glibc-host-thread-id-handoff), and the bridge's system tree is where the
 * bridge lies (<root>/system/lib64/<bridge>), not in /system. */
static void native_bridge_environment(void)
{
	const char *flag = "glibc-host-thread-id-handoff";
	const char *flags = getenv("BERBERIS_FLAGS");
	if (!flags || !*flags) {
		setenv("BERBERIS_FLAGS", flag, 1);
	} else if (!strstr(flags, flag)) {
		char *both = g_strdup_printf("%s,%s", flags, flag);
		setenv("BERBERIS_FLAGS", both, 1);
		g_free(both);
	}
	if (!getenv("BERBERIS_SYSTEM_ROOT")) {
		char *lib_dir = g_path_get_dirname(native_bridge());
		if (g_str_has_suffix(lib_dir, "/system/lib64")) {
			char *root = g_strndup(lib_dir, strlen(lib_dir) - strlen("/system/lib64"));
			if (strcmp(root, ""))
				setenv("BERBERIS_SYSTEM_ROOT", root, 1);
			g_free(root);
		}
		g_free(lib_dir);
	}
}

/* libnativebridge (art), what the zygote calls for an app that needs the bridge */
bool NativeBridgeAvailable(void);
bool NeedsNativeBridge(const char *instruction_set);
bool PreInitializeNativeBridge(const char *app_data_dir, const char *instruction_set);
bool InitializeNativeBridge(JNIEnv *env, const char *instruction_set);

/* AOSP VMRuntime.ABI_TO_INSTRUCTION_SET_MAP */
static const char *abi_to_instruction_set(const char *abi)
{
	static const char *const map[][2] = {
		{"armeabi", "arm"}, {"armeabi-v7a", "arm"}, {"x86", "x86"}, {"x86_64", "x86_64"},
		{"arm64-v8a", "arm64"}, {"riscv64", "riscv64"},
	};
	for (size_t i = 0; i < G_N_ELEMENTS(map); i++) {
		if (!strcmp(abi, map[i][0]))
			return map[i][1];
	}
	return NULL;
}

/* the ABI of the app's native code, as PackageManager picks it from the device's ABI list (host ABI first, then the
 * bridged one): x86_64 code is used whenever the app has any, the bridge only for an app without; NULL: no native
 * code of a listed ABI */
static const char *app_abi;

static void choose_app_abi(const char *apk_classpath)
{
	const char *abis[] = {NATIVE_ARCH, ATL_NATIVE_BRIDGE_ABI};
	int index = apk_find_supported_abi(apk_classpath, abis, native_bridge() ? 2 : 1);
	app_abi = index >= 0 ? abis[index] : NULL;
}

static gboolean app_needs_native_bridge(void)
{
	return native_bridge() && app_abi && strcmp(app_abi, NATIVE_ARCH);
}

GtkWidget *window;
char *apk_path;

// standard Gtk Application stuff, more or less

/* The process ends with its last window, like an Android app that has nothing left to run. Normally
 * g_application_run() returns and System.exit() ends the VM; a non-daemon thread, a shutdown hook or a
 * GApplication hold that never lets go would keep the process (and the Flatpak instance around it)
 * alive for good, so a watchdog ends it hard after a grace period. */
#define EXIT_GRACE_SECONDS 10
static void *exit_watchdog(void *unused)
{
	sleep(EXIT_GRACE_SECONDS);
	fprintf(stderr, "the app did not end within %d s of its last window, ending it\n", EXIT_GRACE_SECONDS);
	fflush(NULL);
	_exit(0);
	return NULL;
}

static void start_exit_watchdog(void)
{
	static gboolean started = FALSE;
	pthread_t thread;
	if (started)
		return;
	started = TRUE;
	if (!pthread_create(&thread, NULL, exit_watchdog, NULL))
		pthread_detach(thread);
}

gboolean app_exit(GtkWindow *self, JNIEnv *env) // TODO: do more cleanup?
{
	/* the window of another process of the app (android:process): its activities end with it, the process
	 * ends unless it has services (ATLProcess.onActivitiesGone()); the window hides, it is shown again for the
	 * next activity that comes */
	if (getenv("ATL_PROCESS_NAME")) {
		activity_close_all();
		gtk_widget_set_visible(GTK_WIDGET(self), FALSE);
		J__ATLProcess__onActivitiesGone(env);
		if ((*env)->ExceptionCheck(env)) {
			(*env)->ExceptionDescribe(env);
			(*env)->ExceptionClear(env);
		}
		return TRUE;
	}
	if (activity_window_close_request())
		return TRUE;
	start_exit_watchdog();
	activity_close_all();
	/* popups (PopupWindow, WindowManager windows) are popovers in AtlPages next to the
	 * activities' pages; they go first, as AOSP removes the remaining windows of a closed app */
	GtkWidget *stack = activity_pages_stack();
	GtkWidget *child = stack ? gtk_widget_get_first_child(stack) : NULL;
	while (child) {
		GtkWidget *next = gtk_widget_get_next_sibling(child);
		if (GTK_IS_POPOVER(child))
			gtk_widget_unparent(child);
		child = next;
	}
	return false;
}

// this is the equivalent of /data/data/com.example.app/
char *app_data_dir = NULL;
static char *app_data_dir_base;

/* Android's public directories of the external storage are the user's folders on this system */
static void link_media_dirs(void)
{
	static const struct {
		const char *name;
		GUserDirectory dir;
	} dirs[] = {
		{"Movies", G_USER_DIRECTORY_VIDEOS},
		{"Music", G_USER_DIRECTORY_MUSIC},
		{"Download", G_USER_DIRECTORY_DOWNLOAD},
	};
	for (size_t i = 0; i < G_N_ELEMENTS(dirs); i++) {
		const char *target = g_get_user_special_dir(dirs[i].dir);
		if (!target || !strcmp(target, g_get_home_dir()))
			continue;
		char *link = g_strdup_printf("%s/%s", app_data_dir, dirs[i].name);
		if (g_file_test(target, G_FILE_TEST_IS_DIR) && !g_file_test(link, G_FILE_TEST_EXISTS) && symlink(target, link))
			fprintf(stderr, "can't link %s to %s (%s)\n", link, target, strerror(errno));
		g_free(link);
	}
}
char *get_app_data_dir()
{
	return app_data_dir;
}

char *construct_classpath(char *prefix, char **cp_array, size_t len)
{
	size_t prefix_len = strlen(prefix);
	size_t result_len = prefix_len + 1; // reserve the terminator even for an empty list
	for (size_t i = 0; i < len; i++) {
		if (!cp_array[i])
			continue;
		size_t path_len = strlen(cp_array[i]);
		size_t separator = i != 0;
		if (result_len > SIZE_MAX - separator || path_len > SIZE_MAX - result_len - separator) {
			fputs("Android classpath is too long\n", stderr);
			abort();
		}
		result_len += path_len + separator;
	}

	char *result = malloc(result_len);
	if (!result) {
		perror("allocate Android classpath");
		abort();
	}
	memcpy(result, prefix, prefix_len);
	char *p = result + prefix_len;
	for (size_t i = 0; i < len; i++) {
		if (!cp_array[i])
			continue;
		if (i != 0)
			*p++ = ':';
		size_t path_len = strlen(cp_array[i]);
		memcpy(p, cp_array[i], path_len);
		p += path_len;
	}
	*p = '\0';
	return result;
}

#define JDWP_ARG    "-XjdwpOptions:transport=dt_socket,server=y,suspend=y,address="
#define SDK_INT_ARG "-DBuild.VERSION.SDK_INT="

/* -Duser.language= and -Duser.region= options for the user's locale, determined before LC_ALL is overridden */
static char *locale_options[2];

static void init_locale_options(void)
{
	// e.g. "de_CH.UTF-8" or "de_CH@euro"; the first entry is the most preferred one
	const char *name = g_get_language_names()[0];
	if (!strcmp(name, "C") || !strcmp(name, "POSIX") || g_str_has_prefix(name, "C."))
		return;
	size_t language_len = strcspn(name, "_.@");
	locale_options[0] = g_strdup_printf("-Duser.language=%.*s", (int)language_len, name);
	if (name[language_len] == '_') {
		const char *region = name + language_len + 1;
		locale_options[1] = g_strdup_printf("-Duser.region=%.*s", (int)strcspn(region, ".@"), region);
	}
}

/* ActivityManager must report the same heap sizes that ART enforces. */
#define ATL_HEAP_SIZE "512m"
#define ATL_HEAP_GROWTH_LIMIT "256m"

static gboolean low_ram_device(void)
{
	/* Use the small-cache profile on 1 GiB handhelds, including the J36.
	 * Check the physical RAM once at startup, independent of free memory and swap. */
	if (!getenv("DIAMOND_APK_ENVIRONMENT"))
		return FALSE;
	long pages = sysconf(_SC_PHYS_PAGES);
	long page_size = sysconf(_SC_PAGESIZE);
	return pages > 0 && page_size > 0 && pages <= (1024L * 1024 * 1024) / page_size;
}

JNIEnv *create_vm(char *api_impl_jar, char *apk_classpath, char *framework_res_apk, char *test_runner_jar, char *api_impl_natives_dir, char *app_lib_dir, char *sdk_int, char **extra_jvm_options, gboolean zygote)
{
	JavaVM *jvm;
	JNIEnv *env;
	JavaVMInitArgs args = {
		.version = JNI_VERSION_1_6,
		.nOptions = 9,
	};
	JavaVMOption *options;

	int option_counter = args.nOptions;

	char jdwp_option_string[sizeof(JDWP_ARG) + 5] = JDWP_ARG;          // 5 chars for port number, NULL byte is counted by sizeof
	char sdk_int_option_string[sizeof(SDK_INT_ARG) + 2] = SDK_INT_ARG; // 2 chars for SDK_INT, NULL byte is counted by sizeof

	const char *jdwp_port = getenv("JDWP_LISTEN");
	// The development JNI checker validates every transition, including
	// per-frame drawing. Keep it for diagnostics and standalone ATL.
	gboolean check_jni = !getenv("DIAMOND_APK_ENVIRONMENT") || jdwp_port || getenv("ATL_CHECK_JNI");
	if (check_jni)
		args.nOptions++;

	if (jdwp_port)
		args.nOptions += 2;
	if (sdk_int)
		args.nOptions += 1;
	for (int i = 0; i < 2; i++) {
		if (locale_options[i])
			args.nOptions += 1;
	}
	if (extra_jvm_options)
		args.nOptions += g_strv_length(extra_jvm_options);
	if (zygote)
		args.nOptions += 3;
	if (native_bridge())
		args.nOptions += 2;
	if (app_needs_native_bridge())
		args.nOptions += 1;
	options = malloc(sizeof(JavaVMOption) * args.nOptions);

	if (getenv("RUN_FROM_BUILDDIR")) {
		options[0].optionString = construct_classpath("-Djava.library.path=", (char *[]){"./", app_lib_dir}, 2);
	} else {
		options[0].optionString = construct_classpath("-Djava.library.path=", (char *[]){api_impl_natives_dir, app_lib_dir}, 2);
	}

	// ATLPaths relies on the first element in java.class.path being api-impl.jar
	options[1].optionString = construct_classpath("-Djava.class.path=", (char *[]){api_impl_jar, framework_res_apk, test_runner_jar}, 3);
	// ATLLoadedApp relies on the first element in atl.app.class.path being the main apk
	options[2].optionString = construct_classpath("-Datl.app.class.path=", (char *[]){apk_classpath}, 1);
	options[3].optionString = construct_classpath("-Datl.app.library.path=", (char *[]){api_impl_natives_dir, app_lib_dir}, 2);
	// like the zygote's dalvik.vm.heapsize / dalvik.vm.heapgrowthlimit: apps get 256 MB as before,
	// apps with android:largeHeap lift the growth limit (Context) and get up to 512 MB
	options[4].optionString = "-Xmx" ATL_HEAP_SIZE;
	options[5].optionString = "-XX:HeapGrowthLimit=" ATL_HEAP_GROWTH_LIMIT;
	options[6].optionString = "-Ddalvik.vm.heapsize=" ATL_HEAP_SIZE;
	options[7].optionString = "-Ddalvik.vm.heapgrowthlimit=" ATL_HEAP_GROWTH_LIMIT;
	options[8].optionString = low_ram_device() ? "-Dro.config.low_ram=true" : "-Dro.config.low_ram=false";
	if (check_jni)
		options[option_counter++].optionString = "-Xcheck:jni";
	if (jdwp_port) {
		strncat(jdwp_option_string, jdwp_port, 5); // 5 chars is enough for a port number, and won't overflow our array
		options[option_counter++].optionString = "-XjdwpProvider:internal";
		options[option_counter++].optionString = jdwp_option_string;
	}

	if (sdk_int) {
		strncat(sdk_int_option_string, sdk_int, 2); // 2 chars should be enough for the foreseeable future, and won't overflow our array
		options[option_counter++].optionString = sdk_int_option_string;
	}

	for (int i = 0; i < 2; i++) {
		if (locale_options[i])
			options[option_counter++].optionString = locale_options[i];
	}

	while (extra_jvm_options && *extra_jvm_options) {
		options[option_counter++].optionString = *(extra_jvm_options++);
	}

	/* the app's zygote (see zygote.c). Nothing marks its boot as complete, so it must not count "failed boots" and
	 * prune the dalvik cache the app's processes share, nor compile a missing boot image (which prunes it too) */
	if (zygote) {
		options[option_counter++].optionString = "-Xzygote";
		options[option_counter++].optionString = "-Xzygote-max-boot-retry=0";
		options[option_counter++].optionString = "-Xnoimage-dex2oat";
	}

	/* the device has the bridge: ro.dalvik.vm.native.bridge and an ABI list with the bridged ABI after the host's */
	if (native_bridge()) {
		options[option_counter++].optionString = g_strdup_printf("-Dro.dalvik.vm.native.bridge=%s", native_bridge());
		options[option_counter++].optionString = "-Dro.product.cpu.abilist=" NATIVE_ARCH "," ATL_NATIVE_BRIDGE_ABI;
	}
	/* like AndroidRuntime::startVm with ro.dalvik.vm.native.bridge set, ART loads the bridge and leaves its
	 * initialization to us (init_native_bridge()); unlike the zygote, which loads it for every app, only for an
	 * app whose native code needs it */
	if (app_needs_native_bridge()) {
		native_bridge_environment();
		options[option_counter++].optionString = g_strdup_printf("-XX:NativeBridge=%s", native_bridge());
	}

	args.options = options;
	args.ignoreUnrecognized = JNI_FALSE;

	int ret = JNI_CreateJavaVM(&jvm, (void **)&env, &args);
	if (ret < 0) {
		fprintf(stderr, "Unable to Launch JVM\n");
	} else {
		fprintf(stderr, "JVM launched successfully\n");
	}

	free(options);
	return env;
}

/* The title bar of the window (ATL_TITLEBAR): "atl" (the default) is ATL's own with a back button, in the
 * desktop's GTK theme; "system" is the desktop's where the compositor draws one (server-side decorations, e.g.
 * KWin), back is the Escape key and the back button of the mouse; "system-navigation" is the desktop's title bar
 * and Android's navigation bar under the window (see navigation_bar.c). ATL_SYSTEM_TITLEBAR=1 is "system". */
enum titlebar_kind {
	TITLEBAR_ATL,
	TITLEBAR_SYSTEM,
	TITLEBAR_SYSTEM_NAVIGATION,
};

static enum titlebar_kind titlebar_kind(void)
{
	const char *kind = getenv("ATL_TITLEBAR");
	if (kind && !strcmp(kind, "system"))
		return TITLEBAR_SYSTEM;
	if (kind && !strcmp(kind, "system-navigation"))
		return TITLEBAR_SYSTEM_NAVIGATION;
	if (kind)
		return TITLEBAR_ATL;
	const char *system = getenv("ATL_SYSTEM_TITLEBAR");
	if (system && strcmp(system, "0") && strcmp(system, "false"))
		return TITLEBAR_SYSTEM;
	return TITLEBAR_ATL;
}

/* the app's icon also by name, for the icon of ATL's title bar ("icon" in the desktop's button layout, e.g.
 * KDE's, as KWin shows it): GTK finds window icons by name only */
static void set_window_icon_name(GtkWindow *window, GdkTexture *texture, const char *name)
{
	char *dir = g_build_filename(g_get_user_cache_dir(), "atl", "window-icons", NULL);
	char *file_name = g_strconcat(name, ".png", NULL);
	char *path = g_build_filename(dir, file_name, NULL);
	if (g_mkdir_with_parents(dir, 0700) == 0 && gdk_texture_save_to_png(texture, path)) {
		gtk_icon_theme_add_search_path(gtk_icon_theme_get_for_display(gtk_widget_get_display(GTK_WIDGET(window))), dir);
		gtk_window_set_icon_name(window, name);
	}
	g_free(path);
	g_free(file_name);
	g_free(dir);
}

void icon_override(GtkWidget *window, GList *icon_list)
{
	GdkSurface *window_surface = gtk_native_get_surface(GTK_NATIVE(window));
	// set app icon as window icon; this is a noop on Wayland because there is currently no way to set a window icon on Wayland
	gdk_toplevel_set_icon_list(GDK_TOPLEVEL(window_surface), icon_list);
}

/*
 * There is no way to get a nice clean callback for when the window is ready to be used for stuff
 * that requires non-zero dimensions, so we just check periodically
 */
gboolean hacky_on_window_focus_changed_callback(JNIEnv *env)
{
	if (gtk_widget_get_width(window) != 0) {
		activity_window_ready();
		return G_SOURCE_REMOVE;
	}

	return G_SOURCE_CONTINUE;
}

struct dynamic_launcher_callback_data {
	char *desktop_file_id;
	char *desktop_entry;
};
static void dynamic_launcher_ready_callback(GObject *portal, GAsyncResult *res, gpointer user_data)
{
	struct dynamic_launcher_callback_data *data = user_data;
	GVariant *result = xdp_portal_dynamic_launcher_prepare_install_finish(XDP_PORTAL(portal), res, NULL);
	if (!result) {
		fprintf(stderr, "cancelled\n");
		exit(0);
	}
	const char *token;
	g_variant_lookup(result, "token", "s", &token);
	GError *err = NULL;
	xdp_portal_dynamic_launcher_install(XDP_PORTAL(portal), token, data->desktop_file_id, data->desktop_entry, &err);
	g_free(data->desktop_file_id);
	g_free(data->desktop_entry);
	g_free(data);
	if (err) {
		fprintf(stderr, "failed to install dynamic launcher: %s\n", err->message);
		exit(1);
	}
	// run update-desktop-database to add the new x-scheme-handler entries to ~/.local/share/applications/mimeinfo.cache
	g_autofree char *applications = g_build_filename(g_get_user_data_dir(), "applications", NULL);
	char *argv[] = { "update-desktop-database", applications, NULL };
	int status;
	if (!g_spawn_sync(NULL, argv, NULL, G_SPAWN_SEARCH_PATH, NULL, NULL, NULL, NULL, &status, &err) ||
	    !g_spawn_check_wait_status(status, &err)) {
		fprintf(stderr, "failed to refresh desktop database: %s\n", err->message);
		g_clear_error(&err);
	}

	exit(0);
}

static cairo_status_t cairo_write_func_gstring(void *closure, const unsigned char *data, unsigned int length)
{
	GString *str = closure;
	g_string_append_len(str, (gchar *)data, length);
	return CAIRO_STATUS_SUCCESS;
}

// this is exported by the shim bionic linker
void dl_parse_library_path(const char *path, char *delim);
/* the library path given to the shim bionic linker, see android_atl_ATLLoadedAppManager.c */
char *bionic_ld_library_path;

#define REL_DEX_INSTALL_PATH              "../java/dex"

#define REL_API_IMPL_JAR_INSTALL_PATH     "android_translation_layer/api-impl.jar"
#define REL_API_IMPL_NATIVES_INSTALL_PATH "android_translation_layer/natives"
#define REL_FRAMEWORK_RES_INSTALL_PATH    "android_translation_layer/framework-res.apk"
#define REL_TEST_RUNNER_JAR_INSTALL_PATH  "android_translation_layer/test_runner.jar"

#define API_IMPL_JAR_PATH_LOCAL           "./api-impl.jar"
#define FRAMEWORK_RES_PATH_LOCAL          "./res/framework-res/framework-res.apk"
#define TEST_RUNNER_JAR_PATH_LOCAL        "./test_runner.jar"

struct jni_callback_data {
	char *apk_main_activity_class;
	char *apk_instrumentation_class;
	uint32_t window_width;
	uint32_t window_height;
	gboolean install;
	gboolean install_internal;
	char *prgname;
	char **extra_jvm_options;
	char **extra_string_keys;
	char *sdk_int;
	char *attach_agent;
};

static char *uri_option = NULL;

static void parse_string_extras(JNIEnv *env, char **extra_string_keys, jobject intent)
{
	GError *error = NULL;
	GRegex *regex = g_regex_new("(?<!\\\\)=", 0, 0, &error);
	if (!regex) {
		fprintf(stderr, "g_regex_new error: '%s'\n", error->message);
		exit(1);
	}

	for (char **arg = extra_string_keys; *arg; arg++) {
		gchar **keyval = g_regex_split_full(regex, *arg, -1, 0, 0, 2, NULL);
		if (!keyval || !keyval[0] || !keyval[1]) {
			fprintf(stderr, "extra string arg not in 'key=value' format: '%s'\n", *arg);
			exit(1);
		}
		J__Intent__putExtraCharSequence(env, intent, _JSTRING(keyval[0]), _JSTRING(keyval[1]));
		g_strfreev(keyval);
	}
	g_regex_unref(regex);
}

/* Drag and drop callback to simulate ACTION_SEND intents */
static gboolean on_drop(GtkDropTarget *target, const GValue *value, double x, double y, gpointer user_data)
{
	const char *data = g_value_get_string(value);
	if (!data || !*data) {
		return FALSE;
	}

	JNIEnv *env = get_jni_env();
	jobject intent = J_new__Intent(env);
	_SET_OBJ_FIELD(intent, "action", "Ljava/lang/String;", _JSTRING("android.intent.action.SEND"));
	_SET_OBJ_FIELD(intent, "data", "Landroid/net/Uri;", J__Uri__parse(env, _JSTRING(data)));

	jobject activity = J__Context__resolveActivityInternal(env, intent);
	if ((*env)->ExceptionCheck(env)) {
		(*env)->ExceptionDescribe(env);
		(*env)->ExceptionClear(env);
	}
	if (!activity) {
		fprintf(stderr, "failed to resolve activity to handle URI: %s\n", data);
		return FALSE;
	}
	activity_start(env, activity);
	return TRUE;
}

char *find_jar_or_die(char *builddir_path, char *installed_path, char *install_prefix)
{
	char *path;

	if (getenv("RUN_FROM_BUILDDIR")) {
		path = strdup(builddir_path); // for running out of builddir; using strdup so we can always safely call free on this
	} else {
		path = g_strdup_printf("%s/%s", install_prefix, installed_path);
	}

	if (access(path, F_OK) < 0) {
		fprintf(stderr, "error: can't stat %s (%s)\n",
		        path, strerror(errno));
		exit(1);
	}

	return path;
}

static gboolean install_dbus_service_file(const char *package_name, const char *exec_cmd)
{
	if (g_getenv("FLATPAK_ID"))
		return FALSE;
	const char *user_data_dir = g_get_user_data_dir();
	char *service_dir = g_build_filename(user_data_dir, "dbus-1", "services", NULL);
	if (g_mkdir_with_parents(service_dir, 0755)) {
		fprintf(stderr, "could not create D-Bus service directory %s\n", service_dir);
		g_free(service_dir);
		return FALSE;
	}
	char *service_name = g_strdup_printf("%s.service", package_name);
	char *service_path = g_build_filename(service_dir, service_name, NULL);
	g_free(service_dir);
	g_free(service_name);

	GString *service_file = g_string_new("[D-BUS Service]\n");
	g_string_append_printf(service_file, "Name=%s\n", package_name);
	g_string_append_printf(service_file, "Exec=%s\n", exec_cmd);

	GError *error = NULL;
	if (!g_file_set_contents(service_path, service_file->str, -1, &error)) {
		fprintf(stderr, "could not write D-Bus service file %s: %s\n", service_path, error->message);
		g_error_free(error);
		g_string_free(service_file, TRUE);
		g_free(service_path);
		return FALSE;
	}
	g_string_free(service_file, TRUE);
	g_free(service_path);

	return TRUE;
}

static void update_animator_duration_scale(GtkSettings *settings)
{
	JNIEnv *env = get_jni_env();
	gboolean enable_animations;
	g_object_get(settings, "gtk-enable-animations", &enable_animations, NULL);
	jclass value_animator = (*env)->FindClass(env, "android/animation/ValueAnimator");
	(*env)->CallStaticVoidMethod(env, value_animator, _STATIC_METHOD(value_animator, "setDurationScale", "(F)V"), enable_animations ? 1.0f : 0.0f);
	if ((*env)->ExceptionCheck(env)) {
		(*env)->ExceptionDescribe(env);
		(*env)->ExceptionClear(env);
	}
	(*env)->DeleteLocalRef(env, value_animator);
}

/* The fonts of the Android families that ATL brings along: Roboto as in AOSP's external/roboto-fonts
 * (android-14), one variable font for the families of frameworks/base/data/fonts/fonts.xml
 * sans-serif (and its -thin/-light/-medium/-black aliases, by weight) and sans-serif-condensed (axis
 * wdth 75). It is added to the fontconfig configuration of Pango as an application font, so it
 * is used even where Roboto is not installed. android.graphics.Typeface names the condensed
 * family "Roboto Condensed", the family name of the condensed Roboto fonts; the rule below makes
 * it Roboto at width 75 (the Condensed instances of the variable font). */
#define ROBOTO_FONT "Roboto-Regular.ttf"
static void add_android_fonts(void)
{
	char *installed = atl_install_path(ATL_DATADIR "/atl/fonts/" ROBOTO_FONT);
	const char *roboto_font_paths[] = {
		installed,
		/* Relative path when running from ./android_translation_layer/builddir */
		"../res/fonts/" ROBOTO_FONT,
		NULL,
	};
	FcConfig *config = FcConfigGetCurrent();
	for (const char **path = roboto_font_paths; *path; path++) {
		if (FcConfigAppFontAddFile(config, (const FcChar8 *)*path))
			break;
		if (!path[1])
			fprintf(stderr, "add_android_fonts: %s not found, Roboto is used only if it is installed\n", ROBOTO_FONT);
	}
	g_free(installed);
	FcConfigParseAndLoadFromMemory(config, (const FcChar8 *)
	    "<?xml version=\"1.0\"?><!DOCTYPE fontconfig SYSTEM \"urn:fontconfig:fonts.dtd\"><fontconfig>"
	    "<match target=\"pattern\"><test name=\"family\"><string>Roboto Condensed</string></test>"
	    "<edit name=\"family\" mode=\"assign\" binding=\"same\"><string>Roboto</string></edit>"
	    "<edit name=\"width\" mode=\"assign\"><const>condensed</const></edit></match>"
	    "</fontconfig>",
	    FcTrue);
	PangoFontMap *font_map = pango_cairo_font_map_get_default();
	if (PANGO_IS_FC_FONT_MAP(font_map))
		pango_fc_font_map_config_changed(PANGO_FC_FONT_MAP(font_map));
}

/* --uri while the app runs already (it owns its application ID on the bus): like a browser on Android, hand the
 * link to the running instance as a VIEW intent (startActivity there, onNewIntent() for a singleTop/singleTask
 * activity) instead of starting the app a second time. Returns TRUE if the running instance took it. */
static gboolean forward_uri_to_running_app(GApplication *app, const char *uri)
{
	const char *app_id = g_application_get_application_id(app);
	GDBusConnection *bus = g_application_get_dbus_connection(app);
	if (!bus || !strcmp(app_id, "com.example.demo_application"))
		return FALSE;
	GVariant *has_owner = g_dbus_connection_call_sync(bus, "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
	                                                  "NameHasOwner", g_variant_new("(s)", app_id), G_VARIANT_TYPE("(b)"),
	                                                  G_DBUS_CALL_FLAGS_NONE, -1, NULL, NULL);
	gboolean running = FALSE;
	if (has_owner) {
		g_variant_get(has_owner, "(b)", &running);
		g_variant_unref(has_owner);
	}
	if (!running)
		return FALSE;
	/* object path of a GApplication: the ID with '/' for '.' and '_' for '-' */
	char *path = g_strdup_printf("/%s", app_id);
	g_strdelimit(path, ".", '/');
	g_strdelimit(path, "-", '_');
	GVariantBuilder platform_data;
	g_variant_builder_init(&platform_data, G_VARIANT_TYPE_VARDICT);
	const char *token = getenv("XDG_ACTIVATION_TOKEN");
	if (token && *token)
		g_variant_builder_add(&platform_data, "{sv}", "activation-token", g_variant_new_string(token));
	const char *startup_id = getenv("DESKTOP_STARTUP_ID");
	if (startup_id && *startup_id)
		g_variant_builder_add(&platform_data, "{sv}", "desktop-startup-id", g_variant_new_string(startup_id));
	GVariant *intent = g_variant_new(INTENT_G_VARIANT_TYPE_STRING, "android.intent.action.VIEW", "", uri, NULL, "");
	GError *error = NULL;
	GVariant *ret = g_dbus_connection_call_sync(bus, app_id, path, "org.freedesktop.Application", "ActivateAction",
	                                            g_variant_new("(s@av@a{sv})", "startActivity",
	                                                          g_variant_new_array(G_VARIANT_TYPE_VARIANT, (GVariant *[]){g_variant_new_variant(intent)}, 1),
	                                                          g_variant_builder_end(&platform_data)),
	                                            NULL, G_DBUS_CALL_FLAGS_NONE, -1, NULL, &error);
	g_free(path);
	if (!ret) {
		fprintf(stderr, "the running app did not take the URI: %s\n", error->message);
		g_error_free(error);
		return FALSE;
	}
	g_variant_unref(ret);
	fprintf(stderr, "handed the URI to the running app: %s\n", uri);
	return TRUE;
}

/* the app's paths and the runtime with ATL's JNI library, before anything of GTK: in the main process from
 * open(), in the app's zygote from zygote_main() (whose processes inherit it all) */
static JNIEnv *start_runtime(char *apk_classpath, char *apk_name, struct jni_callback_data *d, gboolean zygote)
{
	choose_app_abi(apk_classpath);
	char *dex_install_dir;
	char *api_impl_jar;
	char *test_runner_jar = NULL;
	char *framework_res_apk = NULL;
	int ret;

	Dl_info libart_so_dl_info;
	// JNI_CreateJavaVM chosen arbitrarily, what matters is that it's a symbol exported by by libart.so
	// TODO: we shouldn't necessarily count on art being installed in the same prefix as we are
	void *_JNI_CreateJavaVM = dlsym(RTLD_NEXT, "JNI_CreateJavaVM");
	dladdr(_JNI_CreateJavaVM, &libart_so_dl_info);
	// make sure we didn't get NULL
	if (libart_so_dl_info.dli_fname) {
		// it's simpler if we can modify the string, so strdup it
		char *libart_so_full_path = strdup(libart_so_dl_info.dli_fname);
		*strrchr(libart_so_full_path, '/') = '\0'; // now we should have something like /usr/lib64/art
		dex_install_dir = g_strdup_printf("%s/%s", libart_so_full_path, REL_DEX_INSTALL_PATH);
		free(libart_so_full_path);
	} else {
		fprintf(stderr, "error: couldn't find art install path\n");
		exit(1);
	}

	app_data_dir_base = getenv("ANDROID_APP_DATA_DIR");
	if (!app_data_dir_base) {
		const char *user_data_dir = g_get_user_data_dir();
		if (user_data_dir) {
			app_data_dir_base = g_strdup_printf("%s/android_translation_layer", user_data_dir);
			ret = mkdir(app_data_dir_base, DEFFILEMODE | S_IXUSR | S_IXGRP | S_IXOTH);
			if (ret) {
				if (errno != EEXIST) {
					fprintf(stderr, "error: ANDROID_APP_DATA_DIR not set, and the default directory (%s) couldn't be created (error: %s)\n", app_data_dir_base, strerror(errno));
					exit(1);
				}
			}
		} else {
			fprintf(stderr, "error: ANDROID_APP_DATA_DIR not set, and HOME is not set either so we can't construct the default path\n");
			exit(1);
		}
	}

	// TODO: we should possibly use the app id instead, but we don't currently have a way to get that soon enough
	// arguably both the app id and the apk name might have an issue with duplicates, but if two apks use the same app id, chances are it's less of an issue than when two apks have the same name
	// !IMPORTANT! Unity can't comprehend that a directory name could end in .apk, so we have to avoid that here by adding `_`
	app_data_dir = g_strdup_printf("%s/%s_/", app_data_dir_base, apk_name);

	ret = mkdir(app_data_dir, DEFFILEMODE | S_IXUSR | S_IXGRP | S_IXOTH);
	if (ret && errno != EEXIST) {
		fprintf(stderr, "can't create app data dir %s (%s)\n", app_data_dir, strerror(errno));
		exit(1);
	}
	link_media_dirs();

	// check for jars and apks  in './' (if running from builddir), or in system install path
	api_impl_jar = find_jar_or_die(API_IMPL_JAR_PATH_LOCAL, REL_API_IMPL_JAR_INSTALL_PATH, dex_install_dir);
	framework_res_apk = find_jar_or_die(FRAMEWORK_RES_PATH_LOCAL, REL_FRAMEWORK_RES_INSTALL_PATH, dex_install_dir);
	if (d->apk_instrumentation_class)
		test_runner_jar = find_jar_or_die(TEST_RUNNER_JAR_PATH_LOCAL, REL_TEST_RUNNER_JAR_INSTALL_PATH, dex_install_dir);

	char *api_impl_natives_dir = g_strdup_printf("%s/%s", dex_install_dir, REL_API_IMPL_NATIVES_INSTALL_PATH);

	char *app_lib_dir = malloc(strlen(app_data_dir) + strlen("/lib") + 1); // +1 for NULL
	strcpy(app_lib_dir, app_data_dir);
	strcat(app_lib_dir, "/lib");
	// create lib dir
	mkdir(app_lib_dir, DEFFILEMODE | S_IXUSR | S_IXGRP | S_IXOTH);

	// Apps which extract libraries on their own can place them anywhere in app_data_dir. Therefore, we add app_data_dir/** to the
	// BIONIC_LD_LIBRARY_PATH. While app_data_dir/lib is already matched by the wildcard, it needs to be specified again to allow loading
	// libraries by libname from app_data_dir/lib
	/* AOSP permits an app to load libraries from all of /data (LoadedApk.createOrUpdateClassLoaderLocked), its cache
	 * dir included; ATL keeps the cache dirs in /tmp/atl_cache (Context.getCacheDir()), so that is permitted too */
	char *ld_path = getenv("BIONIC_LD_LIBRARY_PATH");
	ld_path = (ld_path ? ld_path : "");
	ld_path = g_strdup_printf("%s:%s**:/tmp/atl_cache/**:%s", app_lib_dir, app_data_dir, ld_path);
	/* the bridge's own directory, like /system/lib64 on a device, holds the host libraries it loads */
	if (native_bridge()) {
		char *bridge_dir = g_path_get_dirname(native_bridge());
		char *with_bridge = g_strdup_printf("%s:%s", ld_path, bridge_dir);
		g_free(ld_path);
		g_free(bridge_dir);
		ld_path = with_bridge;
	}
	// calling directly into the shim bionic linker to whitelist the app's lib dir as containing bionic-linked libraries
	dl_parse_library_path(ld_path, ":");
	bionic_ld_library_path = ld_path; // kept: a package loaded later adds its lib dir to it (ATLLoadedAppManager)

	JNIEnv *env = create_vm(api_impl_jar, apk_classpath, framework_res_apk, test_runner_jar, api_impl_natives_dir, app_lib_dir, d->sdk_int, d->extra_jvm_options, zygote);

	free(app_lib_dir);

	jclass display_class = _CACHED_CLASS(Display);
	_SET_STATIC_INT_FIELD(display_class, "window_width", d->window_width);
	_SET_STATIC_INT_FIELD(display_class, "window_height", d->window_height);

	/* -- register our JNI library under the appropriate classloader -- */

	/* 'android/view/View' is part of the "hax.dex" package, any other class from that package would serve just as well */
	jobject class_loader = J__Class__getClassLoader(env, _CACHED_CLASS(View));

	jobject java_runtime = J__Runtime__getRuntime(env);

	/* this method is private, but it seems we get away with calling it from C */
	J__Runtime__loadLibrary(env, java_runtime, _JSTRING("translation_layer_main"), class_loader);

	(*env)->GetJavaVM(env, &jvm);
	return env;
}

static void init_native_bridge(JNIEnv *env, const char *instruction_set)
{
	if (!instruction_set || !NativeBridgeAvailable() || !NeedsNativeBridge(instruction_set))
		return;
	fprintf(stderr, "native bridge: %s runs %s code\n", native_bridge(), instruction_set);
	/* the app's data directory as Android has it, without the trailing '/' (the bridge takes the last part of
	 * <data dir>/code_cache as the app's name) */
	char *data_dir = g_strdup(app_data_dir);
	for (size_t len = strlen(data_dir); len > 1 && data_dir[len - 1] == '/'; len--)
		data_dir[len - 1] = '\0';
	if (!PreInitializeNativeBridge(data_dir, instruction_set) || !InitializeNativeBridge(env, instruction_set))
		fprintf(stderr, "native bridge: initialization for %s failed\n", instruction_set);
	g_free(data_dir);
}

/* The first time the window is on screen: tells whoever started ATL (ATL_READY_FILE, the APK Starter shows
 * «Starting…» until then) by creating that file. Once only: the window can be hidden and shown again. */
static void window_first_mapped(GtkWidget *widget, gpointer data)
{
	const char *ready_file = getenv("ATL_READY_FILE");
	if (ready_file && *ready_file)
		g_file_set_contents(ready_file, "", 0, NULL);
	g_signal_handlers_disconnect_by_func(widget, G_CALLBACK(window_first_mapped), data);
}

static void open(GtkApplication *app, GFile **files, gint nfiles, const gchar *hint, struct jni_callback_data *d)
{
	if (window) { // this is not the first launch, but a DBus request to open an URI in the running app
		fprintf(stderr, "opening uri over DBus %p\n", files[0]);
		char *uri = g_file_get_uri(files[0]);
		JNIEnv *env = get_jni_env();
		fprintf(stderr, "opening uri over DBus: %s\n", uri);
		jobject activity = J__Activity__createMainActivity(env,
		                                                   _JSTRING(d->apk_main_activity_class),
		                                                   _INTPTR(window), _JSTRING(uri));
		if ((*env)->ExceptionCheck(env)) {
			(*env)->ExceptionDescribe(env);
			(*env)->ExceptionClear(env);
		}
		activity_start(env, activity);
		return;
	}
	/* a process of the app for its components with android:process, started by the main process (ATLProcess.java):
	 * it creates the Application and then serves the main process; its window shows only for its activities */
	const char *atl_process_name = getenv("ATL_PROCESS_NAME");
	if (!atl_process_name && uri_option && *uri_option && forward_uri_to_running_app(G_APPLICATION(app), uri_option))
		exit(0);
	const char *package_name = NULL;
	jobject activity_object = NULL;
	jobject application_object;

	char **apk_classpaths = g_new0(gchar *, nfiles + 1); // +1 for NULL terminator for g_strjoinv
	char *apk_name = g_file_get_basename(files[0]);
	for (int i = 0; i < nfiles; i++) {
		apk_classpaths[i] = g_file_get_path(files[i]);
		if (apk_classpaths[i] == NULL) {
			fprintf(stderr, "error: the specified file path (%s) doesn't seem to be valid\n", g_file_get_uri(files[i]));
			exit(1);
		}
		if (access(apk_classpaths[i], F_OK) < 0) {
			fprintf(stderr, "error: the specified file path (%s) doesn't seem to exist (%m)\n", apk_classpaths[i]);
			exit(1);
		}
	}
	char *apk_classpath = g_strjoinv(":", apk_classpaths);
	g_free(apk_classpaths);

	JNIEnv *env = jvm ? get_jni_env() /* forked from the zygote, which started the runtime */ : start_runtime(apk_classpath, apk_name, d, FALSE);

	/* like Android's RuntimeInit.commonInit(): process-wide setup before any app code runs */
	J__RuntimeInit__commonInit(env);

	/* like Android's ActivityThread.handleBindApplication() for "am start --attach-agent": attach a JVMTI agent
	 * once the runtime runs, before any app code. Unlike -agentpath (Agent_OnLoad) this keeps the runtime
	 * non-debuggable, so the app runs at its normal speed. */
	if (d->attach_agent) {
		jclass vm_debug = (*env)->FindClass(env, "dalvik/system/VMDebug");
		jmethodID attach = vm_debug ? (*env)->GetStaticMethodID(env, vm_debug, "attachAgent", "(Ljava/lang/String;)V") : NULL;
		if (attach)
			(*env)->CallStaticVoidMethod(env, vm_debug, attach, _JSTRING(d->attach_agent));
		if ((*env)->ExceptionCheck(env)) {
			fprintf(stderr, "error: cannot attach agent %s\n", d->attach_agent);
			(*env)->ExceptionDescribe(env);
			(*env)->ExceptionClear(env);
		}
	}

	// some apps need the apk path since they directly read their apk
	apk_path = strdup(apk_classpath);

	(*env)->GetJavaVM(env, &jvm);

	/* the desktop's GTK theme, also in a sandbox (see system_theme.c) */
	char *host_config_dir = system_theme_host_config_dir();
	system_theme_init(host_config_dir);
	g_free(host_config_dir);

	/* turning off animations on the desktop is what "Remove animations" (animator duration scale 0) is on Android */
	g_signal_connect(gtk_settings_get_default(), "notify::gtk-enable-animations", G_CALLBACK(update_animator_duration_scale), NULL);
	update_animator_duration_scale(gtk_settings_get_default());

	/* Android's default font (sans-serif) is Roboto; ATL brings it along, see add_android_fonts() */
	add_android_fonts();
	char *font_name;
	g_object_get(gtk_settings_get_default(), "gtk-font-name", &font_name, NULL);
	PangoFontDescription *font = pango_font_description_from_string(font_name ? font_name : "");
	pango_font_description_set_family(font, "Roboto,sans-serif");
	char *android_font_name = pango_font_description_to_string(font);
	g_object_set(gtk_settings_get_default(), "gtk-font-name", android_font_name, NULL);
	g_free(android_font_name);
	pango_font_description_free(font);
	g_free(font_name);
	/* Android rasterizes text without FreeType's autohinter (Skia's FreeType port loads glyphs with
	 * FT_LOAD_NO_AUTOHINT), so Roboto, which has no TrueType instructions, is not hinted at all. GTK's automatic
	 * font rendering would autohint it (slight), which moves cap heights onto the pixel grid. So GTK's automatic
	 * settings (grayscale antialiasing, unhinted metrics), but no hinting */
	g_object_set(gtk_settings_get_default(), "gtk-font-rendering", GTK_FONT_RENDERING_MANUAL, "gtk-xft-antialias", 1,
	             "gtk-xft-hinting", 0, "gtk-xft-hintstyle", "hintnone", "gtk-xft-rgba", "none", "gtk-hint-font-metrics", FALSE, NULL);

	/* -- misc -- */

	window = gtk_application_window_new(app);
	atl_display_info_init(window);
	if (titlebar_kind() == TITLEBAR_SYSTEM_NAVIGATION) {
		GtkWidget *box = gtk_box_new(GTK_ORIENTATION_VERTICAL, 0);
		GtkWidget *pages = activity_pages_new();
		gtk_widget_set_vexpand(pages, TRUE);
		gtk_box_append(GTK_BOX(box), pages);
		gtk_box_append(GTK_BOX(box), navigation_bar_new());
		gtk_window_set_child(GTK_WINDOW(window), box);
	} else {
		gtk_window_set_child(GTK_WINDOW(window), activity_pages_new());
	}
	atl_window_android_tab_focus(GTK_WINDOW(window));
	atl_window_android_wheel_acceleration(GTK_WINDOW(window));
	atl_window_android_mouse_back(GTK_WINDOW(window), G_CALLBACK(current_activity_back_pressed), NULL);
	/* the keys no view consumed go to the activity; an Escape nobody handled is the back key */
	activity_window_add_key_controller(GTK_WINDOW(window));
	atl_window_android_touch_targets(GTK_WINDOW(window));

	const char *disable_decoration_env = getenv("ATL_DISABLE_WINDOW_DECORATIONS");
	gboolean decorated;
	if (disable_decoration_env)
		decorated = !strcmp(disable_decoration_env, "0") || !strcmp(disable_decoration_env, "false");
	else { // by default only enable decorations if there are any action buttons to show in the title bar
		char *decoration_layout;
		g_object_get(G_OBJECT(gtk_settings_get_default()), "gtk-decoration-layout", &decoration_layout, NULL);
		GString *gstring = g_string_new_take(decoration_layout);
		g_string_replace(gstring, "appmenu", "", 0); // ignore appmenu button
		g_string_replace(gstring, "menu", "", 0);    // ignore menu button
		g_string_replace(gstring, ":", "", 0);       // ignore separation colon
		decorated = gstring->len > 0;
		g_string_free(gstring, TRUE);
	}
	gtk_window_set_decorated(GTK_WINDOW(window), decorated);

	if (getenv("ATL_FORCE_FULLSCREEN"))
		gtk_window_fullscreen(GTK_WINDOW(window));

	// Load default css stylesheet
	GtkCssProvider *cssProvider = gtk_css_provider_new();
	gtk_css_provider_load_from_resource(cssProvider, "/com/gitlab/android-translation-layer/android-translation-layer/default-stylesheet.css");
	gtk_style_context_add_provider_for_display(gdk_display_get_default(), GTK_STYLE_PROVIDER(cssProvider), GTK_STYLE_PROVIDER_PRIORITY_APPLICATION);

	prepare_main_looper(env);

	/* extract native libraries from apk: those of the first ABI of the device's list the app has (as
	 * PackageManager does), and for an ABI that is not the host's start the native bridge for it (as
	 * the zygote does for such an app) */
	if (app_abi && !getenv("ATL_SKIP_NATIVES_EXTRACTION")) {
		char *lib_prefix = g_strdup_printf("lib/%s/", app_abi);
		extract_from_apk(lib_prefix, "lib/");
		g_free(lib_prefix);
	}
	if (app_abi)
		init_native_bridge(env, abi_to_instruction_set(app_abi));

	// construct Application
	application_object = J__Context__createApplication(env, _INTPTR(window));
	if ((*env)->ExceptionCheck(env)) {
		/* like ActivityThread.handleBindApplication(): an app whose Application can't be created
		 * (constructor or attachBaseContext() threw) dies with that exception. Going on with a
		 * null Application made CheckJNI abort the runtime at Application.onCreate(). */
		fprintf(stderr, "FATAL EXCEPTION: main\n");
		(*env)->ExceptionDescribe(env);
		jthrowable exception = (*env)->ExceptionOccurred(env);
		(*env)->ExceptionClear(env);
		jclass thread_class = (*env)->FindClass(env, "java/lang/Thread");
		jobject thread = (*env)->CallStaticObjectMethod(env, thread_class, _STATIC_METHOD(thread_class, "currentThread", "()Ljava/lang/Thread;"));
		(*env)->CallVoidMethod(env, thread, _METHOD(thread_class, "dispatchUncaughtException", "(Ljava/lang/Throwable;)V"), exception);
		fflush(NULL);
		_exit(10);
	}

	J__ContentProvider__createContentProviders(env);
	if ((*env)->ExceptionCheck(env)) {
		(*env)->ExceptionDescribe(env);
		(*env)->ExceptionClear(env);
	}

	J__Application__onCreate(env, application_object);
	if ((*env)->ExceptionCheck(env)) {
		(*env)->ExceptionDescribe(env);
		(*env)->ExceptionClear(env);
	}

	if (d->apk_instrumentation_class) {
		if (d->apk_main_activity_class) {
			fprintf(stderr, "error: both --instrument and --launch-activity supplied, exiting\n");
			exit(1);
		}

		jobject intent = NULL;

		if (d->extra_string_keys) {
			intent = J_new__Intent(env);
			parse_string_extras(env, d->extra_string_keys, intent);
		}

		J__Instrumentation__create(env, _JSTRING(d->apk_instrumentation_class), intent);

		if ((*env)->ExceptionCheck(env)) {
			(*env)->ExceptionDescribe(env);
			(*env)->ExceptionClear(env);
		}
	}

	// construct main Activity
	if (!d->apk_instrumentation_class && !d->install_internal && !atl_process_name) {
		activity_object = J__Activity__createMainActivity(env, _JSTRING(d->apk_main_activity_class),
		                                                  _INTPTR(window), (uri_option && *uri_option) ? _JSTRING(uri_option) : NULL);
		if ((*env)->ExceptionCheck(env)) {
			(*env)->ExceptionDescribe(env);
			(*env)->ExceptionClear(env);
		}
		if (uri_option)
			g_free(uri_option);

		if (activity_object && d->extra_string_keys) {
			jobject intent = _GET_OBJ_FIELD(activity_object, "intent", "Landroid/content/Intent;");
			parse_string_extras(env, d->extra_string_keys, intent);
			g_strfreev(d->extra_string_keys);
		}
	}
	/* -- set the window title and app icon -- */

	if (!d->apk_instrumentation_class) {
		jstring package_name_jstr = J__Context__getPackageName(env, application_object);
		package_name = package_name_jstr ? _CSTRING(package_name_jstr) : NULL;
		if ((*env)->ExceptionCheck(env)) {
			(*env)->ExceptionDescribe(env);
			(*env)->ExceptionClear(env);
		}
	}

	jstring app_icon_path_jstr = J__Application__get_app_icon_path(env, application_object);
	const char *app_icon_path = app_icon_path_jstr ? _CSTRING(app_icon_path_jstr) : NULL;
	if ((*env)->ExceptionCheck(env)) {
		(*env)->ExceptionDescribe(env);
		(*env)->ExceptionClear(env);
	}

	if (d->install || d->install_internal) {
		if (d->apk_instrumentation_class) {
			fprintf(stderr, "error: --instrument supplied together with --install, exiting\n");
			exit(1);
		}

		XdpPortal *portal = xdp_portal_new();

		const char *app_label = _CSTRING(J__Application__get_app_label(env, application_object));
		if ((*env)->ExceptionCheck(env)) {
			(*env)->ExceptionDescribe(env);
			(*env)->ExceptionClear(env);
		}

		GVariant *icon_serialized = NULL;
		if (!d->install_internal) {
			if (app_icon_path) {
				/* we can import the icon as-is */
				extract_from_apk(app_icon_path, app_icon_path);
				char *app_icon_path_full = g_strdup_printf("%s/%s", app_data_dir, app_icon_path);
				GMappedFile *icon_file = g_mapped_file_new(app_icon_path_full, FALSE, NULL);
				GBytes *icon_bytes = g_mapped_file_get_bytes(icon_file);
				GIcon *icon = g_bytes_icon_new(icon_bytes);
				icon_serialized = g_icon_serialize(icon);
				g_object_unref(icon);
				g_bytes_unref(icon_bytes);
				g_mapped_file_unref(icon_file);
				g_free(app_icon_path_full);
			} else {
				/* the icon is a generalized Drawable, let's render it into an SVG */
				_SET_STATIC_BOOL_FIELD(_CACHED_CLASS(VectorDrawable), "direct_draw_override", true);
				GdkPaintable *icon_paintable = _PTR(J__Application__get_app_icon_paintable(env, application_object));
				GString *svg_string = g_string_new("");
				cairo_surface_t *svg_surface = cairo_svg_surface_create_for_stream(cairo_write_func_gstring, svg_string, 108, 108);
				cairo_t *cr = cairo_create(svg_surface);
				GdkSnapshot *snapshot = gtk_snapshot_new();
				gdk_paintable_snapshot(icon_paintable, snapshot, 108, 108);
				GskRenderNode *node = gtk_snapshot_to_node(snapshot);
				gsk_render_node_draw(node, cr);
				gsk_render_node_unref(node);
				g_object_unref(snapshot);
				cairo_destroy(cr);
				cairo_surface_destroy(svg_surface);
				GBytes *icon_bytes = g_string_free_to_bytes(svg_string);
				GIcon *icon = g_bytes_icon_new(icon_bytes);
				icon_serialized = g_icon_serialize(icon);
				g_object_unref(icon);
				g_bytes_unref(icon_bytes);
			}
		}

		gchar *dest_name = g_strdup_printf("%s.apk", package_name);
		/* like ATLPaths.installed_apks_dir */
		const char *installed_apks_dir = g_getenv("ATL_INSTALLED_APKS_DIR");
		GFile *dest = (installed_apks_dir && *installed_apks_dir)
		                  ? g_file_new_build_filename(installed_apks_dir, d->install_internal ? dest_name : apk_name, NULL)
		                  : g_file_new_build_filename(app_data_dir_base, "_installed_apks_", d->install_internal ? dest_name : apk_name, NULL);
		free(dest_name);
		printf("installing %s to %s\n", apk_name, g_file_get_path(dest));
		g_file_make_directory(g_file_get_parent(dest), NULL, NULL);
		GError *err = NULL;
		g_file_copy(files[0], dest, G_FILE_COPY_OVERWRITE, NULL, NULL, NULL, &err);
		if (err)
			fprintf(stderr, "error copying apk: %s\n", err->message);

		if (d->install_internal)
			exit(0);

		jstring supported_mime_types_jstr = J__Application__get_supported_mime_types(env, application_object);
		const char *supported_mime_types = supported_mime_types_jstr ? _CSTRING(supported_mime_types_jstr) : NULL;
		if ((*env)->ExceptionCheck(env)) {
			(*env)->ExceptionDescribe(env);
			(*env)->ExceptionClear(env);
		}

		GString *exec_cmd = g_string_new("env ");
		if (getenv("RUN_FROM_BUILDDIR")) {
			printf("WARNING: RUN_FROM_BUILDDIR set and --install given: using current directory in desktop entry\n");
			g_string_append_printf(exec_cmd, "-C %s ", g_get_current_dir());
		}
		char *envs[] = {"RUN_FROM_BUILDDIR", "LD_LIBRARY_PATH", "ANDROID_APP_DATA_DIR", "ATL_UGLY_ENABLE_MICROPHONE", "ATL_UGLY_ENABLE_WEBVIEW", "ATL_DISABLE_WINDOW_DECORATIONS", "ATL_TITLEBAR", "ATL_SYSTEM_TITLEBAR", "ATL_APP_ICON", "ATL_FORCE_FULLSCREEN", "ATL_IS_AUTOMOTIVE", "ATL_IS_TELEVISION", "ATL_IS_WATCH", "ATL_DENIED_PERMISSIONS"};
		for (int i = 0; i < ARRAY_SIZE(envs); i++) {
			if (getenv(envs[i])) {
				g_string_append_printf(exec_cmd, "%s=%s ", envs[i], getenv(envs[i]));
			}
		}
		g_string_append_printf(exec_cmd, "%s ", d->prgname);
		g_string_append_printf(exec_cmd, "--gapplication-app-id %s ", package_name);
		if (d->apk_main_activity_class)
			g_string_append_printf(exec_cmd, "-l %s ", d->apk_main_activity_class);
		if (d->window_width)
			g_string_append_printf(exec_cmd, "-w %d ", d->window_width);
		if (d->window_height)
			g_string_append_printf(exec_cmd, "-h %d ", d->window_height);
		g_string_append_printf(exec_cmd, "%s", g_file_get_path(dest));

		gboolean dbus_activatable = install_dbus_service_file(package_name, exec_cmd->str);

		GString *desktop_entry = g_string_new("[Desktop Entry]\n"
		                                      "Type=Application\n"
		                                      "StartupNotify=true\n"
		                                      "X-Purism-FormFactor=Workstation;Mobile;\n");
		if (dbus_activatable)
			g_string_append(desktop_entry, "DBusActivatable=true\n");
		g_string_append_printf(desktop_entry, "Exec=%s --uri %%u\n", exec_cmd->str);
		g_string_free(exec_cmd, TRUE);
		if (supported_mime_types)
			g_string_append_printf(desktop_entry, "MimeType=%s\n", supported_mime_types);
		struct dynamic_launcher_callback_data *cb_data = g_new(struct dynamic_launcher_callback_data, 1);
		cb_data->desktop_file_id = g_strdup_printf("%s.desktop", package_name);
		cb_data->desktop_entry = g_string_free(desktop_entry, FALSE);
		printf("installing %s\n\n%s\n", cb_data->desktop_file_id, cb_data->desktop_entry);
		xdp_portal_dynamic_launcher_prepare_install(portal, NULL, app_label, icon_serialized, XDP_LAUNCHER_APPLICATION, NULL, TRUE, TRUE, NULL, dynamic_launcher_ready_callback, cb_data);
		return;
	}

	/* the name of the application for the desktop, which notifications carry as their app_name
	 * (GLib takes the program name otherwise, android-translation-layer) */
	jstring app_label_jstr = J__Application__get_app_label(env, application_object);
	if ((*env)->ExceptionCheck(env)) {
		(*env)->ExceptionDescribe(env);
		(*env)->ExceptionClear(env);
	}
	else if (app_label_jstr)
		g_set_application_name(_CSTRING(app_label_jstr));

	/* until the activity sets its title: the application's label, as the caption of a desktop window in AOSP
	 * (WindowDecorTaskResourceLoader: pm.getApplicationLabel()) */
	if (!d->apk_instrumentation_class)
		gtk_window_set_title(GTK_WINDOW(window), app_label_jstr ? _CSTRING(app_label_jstr) : package_name);
	gtk_window_set_default_size(GTK_WINDOW(window), d->window_width, d->window_height);
	g_signal_connect(window, "close-request", G_CALLBACK(app_exit), env);
	g_signal_connect(window, "map", G_CALLBACK(window_first_mapped), NULL);

	/* An Android window has no title bar of its own. ATL draws one with a back button, so that back is at
	 * hand; the desktop's GTK theme styles it like the title bars of the other windows. With
	 * ATL_TITLEBAR=system (or system-navigation) the window gets the desktop's title bar where the compositor
	 * draws one (server-side decorations, e.g. KWin): GTK asks for it when the window has no title bar of its
	 * own, and back is the Escape key and the back button of the mouse, as on Android with keyboard and mouse
	 * (see on_escape_released()). Where GTK draws the title bar itself (client-side decorations, e.g.
	 * Mutter), it is GTK's default title bar, without a back button. */
	gboolean atl_titlebar = titlebar_kind() == TITLEBAR_ATL;
	if (atl_titlebar) {
		GtkWidget *header_bar = gtk_header_bar_new();
		GtkWidget *back_button = back_button_new();

		gtk_header_bar_pack_start(GTK_HEADER_BAR(header_bar), back_button);
		gtk_window_set_titlebar(GTK_WINDOW(window), header_bar);
	}
	GtkDropTarget *drop_target = gtk_drop_target_new(G_TYPE_STRING, GDK_ACTION_COPY);
	g_signal_connect(drop_target, "drop", G_CALLBACK(on_drop), NULL);
	gtk_widget_add_controller(window, GTK_EVENT_CONTROLLER(drop_target));
	if (!atl_process_name)
		gtk_window_present(GTK_WINDOW(window));

	// set package name as application id for window icon on Wayland. Needs a {package_name}.desktop file defining the icon
	const char *app_id = g_application_get_application_id(G_APPLICATION(app));
	GdkToplevel *toplevel = GDK_TOPLEVEL(gtk_native_get_surface(GTK_NATIVE(window)));
	if (package_name && GDK_IS_WAYLAND_TOPLEVEL(toplevel) && g_strcmp0(app_id, "com.example.demo_application") == 0) {
		gdk_wayland_toplevel_set_application_id(GDK_WAYLAND_TOPLEVEL(toplevel), package_name);
	}

	if (!atl_process_name) // in another process, once its window shows (Activity.nativeShowWindowFor())
		update_config_for_window(GTK_WINDOW(window));

	if (!d->apk_instrumentation_class && app_icon_path) {
		char *app_icon_path_full = malloc(strlen(app_data_dir) + 1 + strlen(app_icon_path) + 1); // +1 for /, +1 for NULL
		sprintf(app_icon_path_full, "%s/%s", app_data_dir, app_icon_path);

		extract_from_apk(app_icon_path, app_icon_path);

		GError *error = NULL;
		GdkTexture *icon_texture = gdk_texture_new_from_filename(app_icon_path_full, &error);
		if (error) {
			fprintf(stderr, "gdk_texture_new_from_filename: %s\n", error->message);
			g_clear_error(&error);
		}
		/* an icon that cannot be loaded leaves the window without one (a list with NULL in it is no icon list) */
		if (icon_texture) {
			GList *icon_list = g_list_append(NULL, icon_texture);
			icon_override(window, icon_list);
			if (atl_titlebar && !getenv("ATL_APP_ICON"))
				set_window_icon_name(GTK_WINDOW(window), icon_texture, package_name);
			/* if Gtk sets the icon list to NULL, override it again */
			g_signal_connect_after(window, "realize", G_CALLBACK(icon_override), icon_list);
		}
	}
	/* ATL_APP_ICON: a picture of the app's icon from the launcher, for an APK whose icon ATL cannot load itself
	 * (e.g. an adaptive icon) */
	const char *app_icon_file = getenv("ATL_APP_ICON");
	if (atl_titlebar && !d->apk_instrumentation_class && app_icon_file && *app_icon_file) {
		GdkTexture *texture = gdk_texture_new_from_filename(app_icon_file, NULL);
		if (texture) {
			set_window_icon_name(GTK_WINDOW(window), texture, package_name);
			g_object_unref(texture);
		}
	}

	if (activity_object) {
		activity_start(env, activity_object);

		g_timeout_add(10, G_SOURCE_FUNC(hacky_on_window_focus_changed_callback), env);
	}

	jobject input_queue_callback = g_object_get_data(G_OBJECT(window), "input_queue_callback");
	if (input_queue_callback) {
		jobject input_queue = g_object_get_data(G_OBJECT(window), "input_queue");

		J__InputQueue__Callback__onInputQueueCreated(env, input_queue_callback, input_queue);
		if ((*env)->ExceptionCheck(env)) {
			(*env)->ExceptionDescribe(env);
			(*env)->ExceptionClear(env);
		}
	}

	if (atl_process_name) {
		J__ATLProcess__attachToMainProcess(env);
		if ((*env)->ExceptionCheck(env)) {
			(*env)->ExceptionDescribe(env);
			_exit(10);
		}
		return; // the window stays hidden and keeps the application running
	}

	if (strcmp(app_id, "com.example.demo_application")) {
		// This would normally happen automatically, if the GApplication is not contructed with G_APPLICATION_NON_UNIQUE
		g_dbus_connection_call(g_bus_get_sync(G_BUS_TYPE_SESSION, NULL, NULL),
		                       "org.freedesktop.DBus",
		                       "/org/freedesktop/DBus",
		                       "org.freedesktop.DBus",
		                       "RequestName",
		                       g_variant_new("(su)", app_id, G_BUS_NAME_OWNER_FLAGS_NONE),
		                       G_VARIANT_TYPE("(u)"),
		                       0, -1, NULL, NULL, NULL);
	}
}

static void activate(GtkApplication *app, struct jni_callback_data *d)
{
	if (window) { // this is not the first launch, but a DBus activate request to the running app
		gtk_window_present(GTK_WINDOW(window));
		return;
	}
	fprintf(stderr, "error: usage: ./android-translation-layer [app.apk] [-l path/to/activity]\n"
	                "you can specify --help to see the list of options\n");
	exit(1);
}

static gboolean option_uri_cb(const gchar *option_name, const gchar *value, gpointer data, GError **error)
{
	fprintf(stderr, "option_uri_cb: %s %s, %p, %p\n", option_name, value, data, error);
	uri_option = g_strdup(value);
	return TRUE;
}

/* the command line options, for GApplication and for the zygote (zygote_main()) */
static GOptionEntry *cmd_entries(struct jni_callback_data *d)
{
	const GOptionEntry cmd_params[] = {
		/* clang-format off */
		/* long_name | short_name | flags | arg                 | arg_data                     | description                                                                                   | arg_desc */
		{ "launch-activity",  'l', 0, G_OPTION_ARG_STRING,       &d->apk_main_activity_class,   "the fully qualifed name of the activity you wish to launch (usually the apk's main activity)", "ACTIVITY_NAME" },
		{ "instrument",        0,  0, G_OPTION_ARG_STRING,       &d->apk_instrumentation_class, "the fully qualifed name of the instrumentation you wish to launch",                            "CLASS_NAME"    },
		{ "window-width",     'w', 0, G_OPTION_ARG_INT,          &d->window_width,              "window width to launch with (some apps react poorly to runtime window size adjustments)",      "WIDTH"         },
		{ "window-height",    'h', 0, G_OPTION_ARG_INT,          &d->window_height,             "window height to launch with (some apps react poorly to runtime window size adjustments)",     "HEIGHT"        },
		{ "install",          'i', 0, G_OPTION_ARG_NONE,         &d->install,                   "install .desktop file for the given apk",                                                      NULL            },
		{ "install-internal",  0 , 0, G_OPTION_ARG_NONE,         &d->install_internal,          "copy an apk to _installed_apks_ but don't create a desktop entry",                             NULL            },
		{ "extra-jvm-option", 'X', 0, G_OPTION_ARG_STRING_ARRAY, &d->extra_jvm_options,         "pass an additional option directly to art (e.g -X \"-verbose:jni\")",                          "\"OPTION\""    },
		{ "extra-string-key", 'e', 0, G_OPTION_ARG_STRING_ARRAY, &d->extra_string_keys,         "pass a string extra (-e key=value)",                                                           "\"KEY=VALUE\"" },
		{ "attach-agent",      0 , 0, G_OPTION_ARG_STRING,       &d->attach_agent,              "attach a JVMTI agent before any app code runs, like \"am start --attach-agent\" (the runtime stays fast)", "\"LIBRARY[=OPTIONS]\"" },
		{ "sdk-int",           0 , 0, G_OPTION_ARG_STRING,       &d->sdk_int,                   "shorthand for -X \"-DBuild.VERSION.SDK_INT=<version>\"",                                                           "SDK_INT" },
		/* long_name | short_name | flags                     | arg                  | arg_data     | description                                                                              | arg_desc */
		{ "uri",              'u', G_OPTION_FLAG_OPTIONAL_ARG, G_OPTION_ARG_CALLBACK, option_uri_cb, "open the given URI inside the application",                                               "URI"           },
		{NULL}
		/* clang-format on */
	};

	return g_memdup2(cmd_params, sizeof(cmd_params));
}

void init_cmd_parameters(GApplication *app, struct jni_callback_data *d)
{
	GOptionEntry *entries = cmd_entries(d);
	g_application_add_main_option_entries(G_APPLICATION(app), entries);
	g_free(entries);
}

/* ATL_ZYGOTE_FD: this process is the app's zygote (zygote.c), which the main process started with its own command
 * line. It starts the runtime like open() does, but nothing of GTK, and then forks the app's other processes; it
 * returns only in such a process, which then goes on like a process started anew (open() keeps the runtime). */
static void zygote_main(int argc, char **argv, struct jni_callback_data *d)
{
	/* GApplication's own option, which the command line may carry (an installed app's .desktop file) */
	char *app_id = NULL;
	const GOptionEntry gapplication_entries[] = {
		{"gapplication-app-id", 0, 0, G_OPTION_ARG_STRING, &app_id, NULL, NULL},
		{NULL}
	};
	GOptionEntry *entries = cmd_entries(d);
	GOptionContext *context = g_option_context_new(NULL);
	g_option_context_add_main_entries(context, entries, NULL);
	g_option_context_add_main_entries(context, gapplication_entries, NULL);
	/* parse a copy: main() hands argv to GApplication in the forked processes */
	char **args = g_memdup2(argv, (argc + 1) * sizeof(char *));
	GError *error = NULL;
	if (!g_option_context_parse(context, &argc, &args, &error) || argc < 2) {
		fprintf(stderr, "ATL zygote: %s\n", error ? error->message : "no apk given");
		_exit(1);
	}
	/* the apks, as open() gets them from GApplication (g_file_get_path() of the command line arguments) */
	char **apk_classpaths = g_new0(char *, argc);
	for (int i = 1; i < argc; i++)
		apk_classpaths[i - 1] = g_canonicalize_filename(args[i], NULL);
	char *apk_classpath = g_strjoinv(":", apk_classpaths);
	char *apk_name = g_path_get_basename(apk_classpaths[0]);

	JNIEnv *env = start_runtime(apk_classpath, apk_name, d, TRUE);
	zygote_run(env, atoi(getenv("ATL_ZYGOTE_FD")));
}

void init__r_debug();
void remove_app_notifications(void);

typedef bool(apply_path_overrides_func_type)(char **);
void libc_bio_set_apply_path_overrides_func(apply_path_overrides_func_type *func);

/*
 * The main thread's stack is initialized to 128KiB by Linux.
 * When the stack grows below the allocated mapping, the kernel
 * automagically maps in more memory (as long as there is no existing
 * mapping in the way).
 * However, ART puts in a guard page of it's own in order to catch stack
 * overflows (and if they happen in Java code, it handles them gracefully).
 * When ART uses pthread_getattr_np to get the main thread's stack size,
 * glibc reports RLIMIT_STACK (minus TLS and stuff), while musl reports
 * the current stack size. Therefore on musl we have to pre-grow the stack
 * to make the kernel actually grow the mapping before ART puts in it's guard
 * page and makes further growth impossible.
 */
static void pregrow_stack()
{
	/* set RLIMIT_STACK to 8 MiB, which should fit both our 6 MiB stack and whatever
	 * the libc stores above the top of stack */
	setrlimit(RLIMIT_STACK, &(struct rlimit){8 * MiB, 8 * MiB});
	/* accessing the first element of this array will grow the stack down 6MiB */
	volatile uint8_t dummy[6 * MiB];
#pragma GCC diagnostic push
#pragma GCC diagnostic ignored "-Wuninitialized"
	/* noop, but should generate an access because volatile */
	dummy[0] = dummy[0];
#pragma GCC diagnostic pop
}

/* a process the main process started (ATL_PROCESS_NAME): like Android's Process.setArgV0() from the zygote, the
 * command line (/proc/self/cmdline) becomes the process name, which apps check (Gecko: its :media process), and
 * the main thread's name its last 15 characters. The arguments move to the heap, the area they were in takes the
 * name. */
static void set_argv0_to_process_name(int argc, char **argv, const char *name)
{
	char *area = argv[0];
	char *end = argv[0];
	for (int i = 0; i < argc; i++) {
		if (argv[i] != end) // not the kernel's contiguous block: leave it
			return;
		end = argv[i] + strlen(argv[i]) + 1;
	}
	for (int i = 0; i < argc; i++)
		argv[i] = g_strdup(argv[i]);
	size_t size = end - area;
	memset(area, '\0', size);
	strncpy(area, name, size - 1);
	size_t len = strlen(name);
	pthread_setname_np(pthread_self(), len < 15 ? name : name + len - 15);
}

#ifdef ATL_THREADCHECK_LIB
/* ATL_THREADCHECK: start again with the threading checker preloaded (doc/threading.md); only a preloaded library
 * comes before libgtk-4 in the symbol lookup */
static void preload_threadcheck(char **argv)
{
	const char *preload = getenv("LD_PRELOAD");
	if (!getenv("ATL_THREADCHECK") || (preload && strstr(preload, ATL_THREADCHECK_LIB)))
		return;
	char *value = preload && *preload ? g_strconcat(ATL_THREADCHECK_LIB, ":", preload, NULL) : g_strdup(ATL_THREADCHECK_LIB);
	setenv("LD_PRELOAD", value, 1);
	execv("/proc/self/exe", argv);
	fprintf(stderr, "ATL_THREADCHECK: execv failed: %s\n", strerror(errno));
}
#endif

int main(int argc, char **argv)
{
	GtkApplication *app;
	int status;

#ifdef ATL_THREADCHECK_LIB
	preload_threadcheck(argv);
#endif
	pregrow_stack();

	/* like Runtime::BlockSignals() in Android's zygote, before any thread exists: the runtime is only started later
	 * (in open()), when GLib's threads are already running, and a SIGQUIT delivered to one of them would end the
	 * process instead of reaching ART's signal catcher (thread dump, "kill -3"); SIGUSR1 (GC) likewise */
	sigset_t runtime_signals;
	sigemptyset(&runtime_signals);
	sigaddset(&runtime_signals, SIGQUIT);
	sigaddset(&runtime_signals, SIGUSR1);
	pthread_sigmask(SIG_BLOCK, &runtime_signals, NULL);

	/* this has to be done in the main executable, so might as well do it here */
	init__r_debug();

	// the Java locale should follow the user's locale, even though the C locale is overridden below
	init_locale_options();
	atl_remember_user_locale();
	// locale on android is always either C or C.UTF-8, and some apps might unbeknownst to them depend on that
	// for correct functionality
	setenv("LC_ALL", "C.UTF-8", 1);
	atl_use_user_messages_locale();

	libc_bio_set_apply_path_overrides_func(apply_path_overrides);

	struct jni_callback_data *callback_data = malloc(sizeof(struct jni_callback_data));
	callback_data->apk_main_activity_class = NULL;
	callback_data->apk_instrumentation_class = NULL;
	callback_data->window_width = 960;
	callback_data->window_height = 540;
	callback_data->install = FALSE;
	callback_data->install_internal = FALSE;
	callback_data->prgname = argv[0];
	callback_data->extra_jvm_options = NULL;
	callback_data->extra_string_keys = NULL;
	callback_data->sdk_int = NULL;
	callback_data->attach_agent = NULL;

	if (getenv("ATL_ZYGOTE_FD"))
		zygote_main(argc, argv, callback_data);
	if (getenv("ATL_PROCESS_NAME")) {
		set_argv0_to_process_name(argc, argv, getenv("ATL_PROCESS_NAME"));
		callback_data->prgname = argv[0];
	}

	app = gtk_application_new("com.example.demo_application", G_APPLICATION_NON_UNIQUE | G_APPLICATION_HANDLES_OPEN | G_APPLICATION_CAN_OVERRIDE_APP_ID);

	// cmdline related setup
	init_cmd_parameters(G_APPLICATION(app), callback_data);
	g_application_set_option_context_summary(G_APPLICATION(app), "a translation layer for running android applications natively on Linux");

	g_signal_connect(app, "activate", G_CALLBACK(activate), callback_data);
	g_signal_connect(app, "open", G_CALLBACK(open), callback_data);
	g_action_map_add_action_entries(G_ACTION_MAP(app), action_entries, action_entries_count, NULL);
	status = g_application_run(G_APPLICATION(app), argc, argv);
	start_exit_watchdog();
	remove_app_notifications();
	g_object_unref(app);

	if (jvm) {
		JNIEnv *env = get_jni_env();
		J__System__exit(env, status);
	}

	return status;
}

/* TODO: recall what this is doing here */
const char dl_loader[] __attribute__((section(".interp"))) = "/lib/ld-linux.so.2";
