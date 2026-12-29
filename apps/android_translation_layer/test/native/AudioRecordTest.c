// SPDX-License-Identifier: GPL-3.0-only
// Exercise the JNI capture path with simulated ALSA calls. No devices are opened.
#include <alsa/asoundlib.h>
#include <assert.h>
#include <errno.h>
#include <jni.h>
#include <limits.h>
#include <stdio.h>
#include "../../src/api-impl-jni/defines.h"

enum fault {
	NONE, OPEN, ANY, ACCESS, FORMAT, CHANNELS, RATE, BUFFER, ZERO_BUFFER,
	APPLY, GET_CHANNELS, WRONG_CHANNELS, PARAMS, ZERO_PERIOD, BAD_PERIOD,
	SW_CURRENT, THRESHOLD, AVAIL_MIN, SW_APPLY
};
static enum fault failure;
static int opened, closed, enabled = 1;
static unsigned int fake_channels, published;
static snd_pcm_uframes_t fake_period = 128, fake_requested;
static snd_pcm_t *const device = (snd_pcm_t *)&opened;
static int reads, releases, retry, pin_failed;
static jshort samples[6];

static int configure(enum fault step, snd_pcm_t *pcm)
{
	assert(pcm == device && opened == closed + 1);
	return failure == step ? -EINVAL : 0;
}

static int open_device(snd_pcm_t **pcm)
{
	assert(opened == closed);
	if (failure == OPEN)
		return -ENODEV;
	*pcm = device;
	opened++;
	return 0;
}

static void close_device(snd_pcm_t *pcm)
{
	assert(pcm == device && opened == closed + 1);
	closed++;
}

static jshort *pin(JNIEnv *env, jshortArray array, jboolean *copy)
{
	return pin_failed ? NULL : samples;
}

static void unpin(JNIEnv *env, jshortArray array, jshort *p, jint mode)
{
	assert(p == samples && mode == (retry ? 0 : JNI_ABORT));
	releases++;
}

static snd_pcm_sframes_t read_samples(snd_pcm_t *pcm, jshort *buffer, snd_pcm_uframes_t count)
{
	assert(pcm == device && count == 2 && buffer == samples + 1);
	if (++reads == 1)
		return -EPIPE;
	for (int i = 0; i < 4; i++)
		buffer[i] = i + 1;
	return count;
}

#undef snd_pcm_hw_params_alloca
#undef snd_pcm_sw_params_alloca
#define snd_pcm_hw_params_alloca(p) (*(p) = (snd_pcm_hw_params_t *)&fake_channels)
#define snd_pcm_sw_params_alloca(p) (*(p) = (snd_pcm_sw_params_t *)&fake_requested)
#define snd_pcm_open(p, name, stream, flags) open_device(p)
#define snd_pcm_close(p) close_device(p)
#define snd_pcm_hw_params_any(p, h) configure(ANY, p)
#define snd_pcm_hw_params_set_access(p, h, access) configure(ACCESS, p)
#define snd_pcm_hw_params_set_format(p, h, f) configure(FORMAT, p)
#define snd_pcm_hw_params_set_channels(p, h, n) (fake_channels = (n), configure(CHANNELS, p))
#define snd_pcm_hw_params_set_rate_near(p, h, r, dir) configure(RATE, p)
#define snd_pcm_hw_params_set_buffer_size_near(p, h, n) \
	(fake_requested = *(n), *(n) = failure == ZERO_BUFFER ? 0 : fake_requested, configure(BUFFER, p))
#define snd_pcm_hw_params(p, h) configure(APPLY, p)
#define snd_pcm_hw_params_get_channels(h, n) \
	(*(n) = failure == WRONG_CHANNELS ? fake_channels + 1 : fake_channels, failure == GET_CHANNELS ? -EINVAL : 0)
#define snd_pcm_get_params(p, cap, len) \
	(*(cap) = failure == BAD_PERIOD ? 1 : fake_period * 4, *(len) = failure == ZERO_PERIOD ? 0 : fake_period, configure(PARAMS, p))
#define snd_pcm_sw_params_current(p, sw) configure(SW_CURRENT, p)
#define snd_pcm_sw_params_set_start_threshold(p, sw, n) (assert((n) == fake_period * 4), configure(THRESHOLD, p))
#define snd_pcm_sw_params_set_avail_min(p, sw, n) (assert((n) == fake_period), configure(AVAIL_MIN, p))
#define snd_pcm_sw_params(p, sw) configure(SW_APPLY, p)
#define snd_pcm_prepare(p) configure(ANY, p)
#define snd_pcm_start(p) ((void)configure(ANY, p))
#define snd_pcm_drop(p) ((void)configure(ANY, p))
#define snd_pcm_readi read_samples
#define snd_pcm_recover(p, error, silent) (retry ? configure(ANY, p) : -ENODEV)

#include "../../src/api-impl-jni/audio/audio.c"

#define microphone_allowed() enabled
#undef _SET_INT_FIELD
#define _SET_INT_FIELD(object, field, value) (published = (value))
#include "../../src/api-impl-jni/audio/android_media_AudioRecord.c"

#define CREATE(mask, format, bytes) Java_android_media_AudioRecord_native_1constructor(NULL, NULL, 1, 16000, mask, format, bytes)
#define PROBE(mask, format) Java_android_media_AudioRecord_getMinBufferSize(NULL, NULL, 16000, mask, format)

int main(void)
{
	assert(PROBE(0, 2) == android_media_AudioRecord_ERROR_BAD_VALUE);
	assert(PROBE(16, 0) == android_media_AudioRecord_ERROR_BAD_VALUE);
	assert(!CREATE(12, 2, 3));
	enabled = 0;
	assert(!CREATE(16, 2, 1024) && !opened);
	enabled = 1;

	// Every failed stage leaves the Java recorder uninitialized. A failed
	// probe must also release a device if it successfully opened one.
	for (failure = OPEN; failure <= SW_APPLY; failure++) {
		assert(!CREATE(16, 2, 1024));
		assert(!published && opened == closed);
		if (failure != BUFFER && failure != ZERO_BUFFER && failure < SW_CURRENT) {
			assert(PROBE(16, 2) == android_media_AudioRecord_ERROR);
			assert(opened == closed);
		}
	}
	failure = NONE;
	assert(PROBE(16, 2) == 256);
	assert(PROBE(12, 2) == 512);
	assert(PROBE(3, 3) == 256);
	assert(PROBE(0x30, 4) == 1024);
	fake_period = INT_MAX / 4 + 1UL;
	assert(PROBE(12, 2) == android_media_AudioRecord_ERROR);
	assert(opened == closed);

	fake_period = 128;
	jlong handle = CREATE(12, 2, 2048);
	assert(handle && published == 2 && fake_requested == 512);
	Java_android_media_AudioRecord_native_1record(NULL, NULL, handle);
	const struct JNINativeInterface_ functions = {
		.GetShortArrayElements = pin, .ReleaseShortArrayElements = unpin,
	};
	JNIEnv env = &functions;
	pin_failed = 1;
	assert(Java_android_media_AudioRecord_native_1read(&env, NULL, handle, (jshortArray)samples, 1, 2) == 0);
	assert(reads == 0 && releases == 0);
	pin_failed = 0;
	assert(Java_android_media_AudioRecord_native_1read(&env, NULL, handle, (jshortArray)samples, 1, 2) == 0);
	assert(reads == 1 && releases == 1);
	retry = 1;
	reads = 0;
	assert(Java_android_media_AudioRecord_native_1read(&env, NULL, handle, (jshortArray)samples, 1, 2) == 2);
	assert(reads == 2 && releases == 2);
	assert(samples[0] == 0 && samples[1] == 1 && samples[4] == 4 && samples[5] == 0);
	Java_android_media_AudioRecord_native_1stop(NULL, NULL, handle);
	enabled = 0;
	Java_android_media_AudioRecord_native_1release(NULL, NULL, handle);
	assert(opened == closed);
	puts("PCM configuration failures, size queries and capture teardown passed");
	return 0;
}
