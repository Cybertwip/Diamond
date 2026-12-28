#include <alsa/asoundlib.h>
#include <gio/gio.h>
#include <string.h>

#include "../generated_headers/android_media_AudioManager.h"

#ifdef __linux__
#include <fcntl.h>
#include <linux/input.h>
#include <sys/ioctl.h>
#include <unistd.h>
#endif

/* An extcon state can also list USB and HDMI connectors. Inspect the
 * HEADPHONE line exactly, so an unsupported jack stays distinguishable. */
static int extcon_headphones(const char *state)
{
	for (const char *line = state; line && *line;) {
		const char *end = strchr(line, '\n');
		size_t length = end ? (size_t)(end - line) : strlen(line);
		if (length == 11 && !strncmp(line, "HEADPHONE=", 10)) {
			if (line[10] == '1') return 1;
			if (line[10] == '0') return 0;
		}
		line = end ? end + 1 : NULL;
	}
	return -1;
}

#ifdef __linux__
static int wired_switch(const char *name)
{
	if (!g_str_has_prefix(name, "event") || !g_ascii_isdigit(name[5])) return -1;
	g_autofree char *capsname = g_build_filename("/sys/class/input", name, "device/capabilities/sw", NULL);
	g_autofree char *caps = NULL;
	if (!g_file_get_contents(capsname, &caps, NULL, NULL)) return -1;
	g_strchomp(caps);
	const char *last = strrchr(caps, ' ');
	if (!(g_ascii_strtoull(last ? last + 1 : caps, NULL, 16) & (1u << SW_HEADPHONE_INSERT))) return -1;

	/* Same read-only switch query as Diamond's dashboard. No event stream,
	 * exclusive grabs or new input permissions are required. */
	g_autofree char *device = g_build_filename("/dev/input", name, NULL);
	int fd = open(device, O_RDONLY | O_NONBLOCK | O_CLOEXEC);
	if (fd < 0) return -1;
	unsigned long switches = 0;
	int ret = ioctl(fd, EVIOCGSW(sizeof(switches)), &switches);
	close(fd);
	return ret < 0 ? -1 : !!(switches & (1ul << SW_HEADPHONE_INSERT));
}
#endif

JNIEXPORT jboolean JNICALL Java_android_media_AudioManager_nativeWiredHeadset(JNIEnv *env, jclass clazz)
{
#ifdef __linux__
	const char *name;
	g_autoptr(GDir) inputs = g_dir_open("/sys/class/input", 0, NULL);
	while (inputs && (name = g_dir_read_name(inputs)))
		if (wired_switch(name) == 1) return JNI_TRUE;
	g_autoptr(GDir) extcon = g_dir_open("/sys/class/extcon", 0, NULL);
	while (extcon && (name = g_dir_read_name(extcon))) {
		g_autofree char *path = g_build_filename("/sys/class/extcon", name, "state", NULL);
		g_autofree char *state = NULL;
		if (g_file_get_contents(path, &state, NULL, NULL) && extcon_headphones(state) == 1)
			return JNI_TRUE;
	}
#endif
	return JNI_FALSE;
}

/* the «Master» control of the default mixer, null if there is none; the caller closes the handle */
static snd_mixer_elem_t *open_master(snd_mixer_t **handle)
{
	snd_mixer_selem_id_t *sid;
	if (snd_mixer_open(handle, 0) < 0)
		return NULL;
	if (snd_mixer_attach(*handle, "default") < 0 || snd_mixer_selem_register(*handle, NULL, NULL) < 0 || snd_mixer_load(*handle) < 0) {
		snd_mixer_close(*handle);
		return NULL;
	}
	snd_mixer_selem_id_alloca(&sid);
	snd_mixer_selem_id_set_index(sid, 0);
	snd_mixer_selem_id_set_name(sid, "Master");
	snd_mixer_elem_t *elem = snd_mixer_find_selem(*handle, sid);
	if (!elem)
		snd_mixer_close(*handle);
	return elem;
}

/* A slider may enqueue many writes while ALSA opens a mixer. Keep just
 * the newest pending value and run at most one writer, so an older task
 * cannot overwrite a more recent adjustment. */
static GMutex volume_mutex;
static int pending_volume = -1;
static gboolean writer_running;

static void set_stream_volume(GTask *task, gpointer source_object, gpointer task_data, GCancellable *cancellable)
{
	snd_mixer_t *handle;
	snd_mixer_elem_t *elem = open_master(&handle);
	long minv, maxv;
	gboolean usable = elem && snd_mixer_selem_has_playback_volume(elem)
	    && snd_mixer_selem_get_playback_volume_range(elem, &minv, &maxv) >= 0 && maxv > minv;

	for (;;) {
		g_mutex_lock(&volume_mutex);
		int volume = pending_volume;
		pending_volume = -1;
		if (volume < 0 || !usable) {
			writer_running = FALSE;
			g_mutex_unlock(&volume_mutex);
			break;
		}
		g_mutex_unlock(&volume_mutex);
		snd_mixer_selem_set_playback_volume_all(elem, minv + (long)((gint64)volume * (maxv - minv) / 100));
	}
	if (elem) snd_mixer_close(handle);
	g_task_return_boolean(task, usable);
}

JNIEXPORT void JNICALL Java_android_media_AudioManager_nativeSetStreamVolume(JNIEnv *env, jobject clazz, jint volume)
{
	g_mutex_lock(&volume_mutex);
	pending_volume = CLAMP(volume, 0, 100);
	gboolean start = !writer_running;
	writer_running = TRUE;
	g_mutex_unlock(&volume_mutex);
	if (start) {
		GTask *task = g_task_new(NULL, NULL, NULL, NULL);
		g_task_run_in_thread(task, set_stream_volume);
		g_object_unref(task);
	}
}

/* the volume of the «Master» control from 0 to 100, -1 if there is none */
JNIEXPORT jint JNICALL Java_android_media_AudioManager_nativeGetStreamVolume(JNIEnv *env, jobject clazz)
{
	snd_mixer_t *handle;
	snd_mixer_elem_t *elem = open_master(&handle);
	if (!elem)
		return -1;
	long minv, maxv, value = 0;
	gboolean ok = snd_mixer_selem_has_playback_volume(elem)
	    && snd_mixer_selem_get_playback_volume_range(elem, &minv, &maxv) >= 0 && maxv > minv
	    && snd_mixer_selem_get_playback_volume(elem, SND_MIXER_SCHN_FRONT_LEFT, &value) >= 0;
	snd_mixer_close(handle);
	return ok ? (jint)((gint64)(value - minv) * 100 / (maxv - minv)) : -1;
}

/* whether the «Master» control is switched off */
JNIEXPORT jboolean JNICALL Java_android_media_AudioManager_nativeIsStreamMute(JNIEnv *env, jobject clazz)
{
	snd_mixer_t *handle;
	snd_mixer_elem_t *elem = open_master(&handle);
	if (!elem)
		return JNI_FALSE;
	int on = 1;
	if (snd_mixer_selem_has_playback_switch(elem))
		snd_mixer_selem_get_playback_switch(elem, SND_MIXER_SCHN_FRONT_LEFT, &on);
	snd_mixer_close(handle);
	return on ? JNI_FALSE : JNI_TRUE;
}
