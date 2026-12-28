// SPDX-License-Identifier: GPL-3.0-only
// Mixer lifecycle and coalescing tests. No physical mixer or input devices are accessed.
#include <assert.h>
#include <alsa/asoundlib.h>
#include <gio/gio.h>

static int fail, opened, closed, writes, submitted;
static long level;
static GTaskThreadFunc worker;
static snd_mixer_t *const mixer = (snd_mixer_t *)&opened;
static snd_mixer_elem_t *const control = (snd_mixer_elem_t *)&closed;
static int set_level(snd_mixer_elem_t *elem, long value);

#define snd_mixer_open(h, mode) (fail == 1 ? -1 : (++opened, *(h) = mixer, 0))
#define snd_mixer_close(h) (++closed)
#define snd_mixer_attach(h, device) (fail == 2 ? -1 : 0)
#define snd_mixer_selem_register(h, opts, classp) (fail == 3 ? -1 : 0)
#define snd_mixer_load(h) (fail == 4 ? -1 : 0)
#define snd_mixer_find_selem(h, sid) (fail == 5 ? NULL : control)
#define snd_mixer_selem_has_playback_volume(elem) (fail != 6)
#define snd_mixer_selem_get_playback_volume_range(elem, lo, hi) (fail == 7 ? -1 : (*(lo) = 20, *(hi) = 220, 0))
#define snd_mixer_selem_get_playback_volume(elem, channel, value) (fail == 8 ? -1 : (*(value) = level, 0))
#define snd_mixer_selem_set_playback_volume_all set_level
#define g_task_run_in_thread(task, func) (++submitted, worker = func)
#define g_task_return_boolean(task, value) ((void)0)
#include "../../src/api-impl-jni/audio/android_media_AudioManager.c"

#define SET(v) Java_android_media_AudioManager_nativeSetStreamVolume(NULL, NULL, v)
#define GET() Java_android_media_AudioManager_nativeGetStreamVolume(NULL, NULL)
static int set_level(snd_mixer_elem_t *elem, long value)
{
	assert(elem == control);
	level = value;
	if (++writes == 1) {
		assert(value == 180);
		SET(32);
		SET(42);
	}
	return 0;
}

int main(void)
{
	assert(extcon_headphones("USB=1\nHEADPHONE=1\n") == 1);
	assert(extcon_headphones("HEADPHONE=0") == 0);
	assert(extcon_headphones("MICROPHONE=1\n") == -1);
	assert(extcon_headphones("HEADPHONE=10") == -1);
	for (fail = 1; fail <= 7; fail++) {
		SET(50);
		worker(NULL, NULL, NULL, NULL);
		assert(!writer_running && opened == closed && writes == 0);
		assert(GET() == -1 && opened == closed);
	}
	assert(GET() == -1 && opened == closed);
	fail = submitted = 0;
	SET(20);
	SET(80);
	worker(NULL, NULL, NULL, NULL);
	assert(submitted == 1 && writes == 2 && !writer_running);
	assert(GET() == 42 && opened == closed);
	return 0;
}
