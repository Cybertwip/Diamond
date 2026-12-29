#include <alsa/asoundlib.h>
#include <errno.h>
#include <limits.h>

#include "../defines.h"
#include "audio.h"

#include "../generated_headers/android_media_AudioRecord.h"

/* ALSA always supplies signed 16-bit samples. AudioRecord converts these
 * to the requested PCM format, so buffer sizes use the caller's units. */
static unsigned int capture_frame_size(jint config, jint encoding, unsigned int *channels)
{
	switch (config) {
		case 1: /* CHANNEL_IN_DEFAULT */
		case 2: /* CHANNEL_CONFIGURATION_MONO */
		case 0x10: /* CHANNEL_IN_MONO */
			*channels = 1;
			break;
		case 3: /* CHANNEL_CONFIGURATION_STEREO */
		case 0xc: /* CHANNEL_IN_STEREO */
		case 0x30: /* CHANNEL_IN_FRONT | CHANNEL_IN_BACK */
			*channels = 2;
			break;
		default:
			return 0;
	}
	switch (encoding) {
		case 1: /* ENCODING_DEFAULT */
		case 2: return *channels * 2;
		case 3: return *channels;
		case 4: return *channels * 4;
		default: return 0;
	}
}

/* A zero request probes the period only. No caller gets an open handle
 * unless ALSA returned a usable configuration for the requested channels. */
static snd_pcm_t *open_capture(unsigned int rate, unsigned int channels, snd_pcm_uframes_t requested,
                               snd_pcm_uframes_t *period)
{
	snd_pcm_t *pcm;
	snd_pcm_hw_params_t *params;
	snd_pcm_uframes_t capacity;
	unsigned int actual_channels;

	if (snd_pcm_open(&pcm, PCM_DEVICE, SND_PCM_STREAM_CAPTURE, requested ? 0 : SND_PCM_NONBLOCK) < 0)
		return NULL;

	snd_pcm_hw_params_alloca(&params);
	if (helper_hw_params_init(pcm, params, rate, channels, SND_PCM_FORMAT_S16_LE) < 0 ||
	    (requested && (snd_pcm_hw_params_set_buffer_size_near(pcm, params, &requested) < 0 || !requested)) ||
	    snd_pcm_hw_params(pcm, params) < 0 ||
	    snd_pcm_hw_params_get_channels(params, &actual_channels) < 0 || actual_channels != channels ||
	    snd_pcm_get_params(pcm, &capacity, period) < 0 || !*period || *period > capacity)
		goto fail;

	if (requested) {
		snd_pcm_sw_params_t *sw;
		snd_pcm_sw_params_alloca(&sw);
		if (snd_pcm_sw_params_current(pcm, sw) < 0 ||
		    snd_pcm_sw_params_set_start_threshold(pcm, sw, capacity - capacity % *period) < 0 ||
		    snd_pcm_sw_params_set_avail_min(pcm, sw, *period) < 0 ||
		    snd_pcm_sw_params(pcm, sw) < 0)
			goto fail;
	}
	return pcm;

fail:
	snd_pcm_close(pcm);
	return NULL;
}

JNIEXPORT jlong JNICALL Java_android_media_AudioRecord_native_1constructor(JNIEnv *env, jobject this, jint streamType, jint rate, jint channel_config, jint audioFormat, jint buffer_size)
{
	unsigned int channels;
	unsigned int frame_size = capture_frame_size(channel_config, audioFormat, &channels);
	if (!frame_size || rate <= 0 || buffer_size <= 0 || buffer_size % frame_size || !microphone_allowed())
		return 0;

	snd_pcm_uframes_t period;
	snd_pcm_t *pcm = open_capture(rate, channels, buffer_size / frame_size, &period);
	if (!pcm)
		return 0;
	_SET_INT_FIELD(this, "channels", channels);
	return _INTPTR(pcm);
}

JNIEXPORT jint JNICALL Java_android_media_AudioRecord_getMinBufferSize(JNIEnv *env, jclass this_class, jint sampleRateInHz, jint channelConfig, jint audioFormat)
{
	unsigned int channels;
	unsigned int frame_size = capture_frame_size(channelConfig, audioFormat, &channels);
	if (!frame_size || sampleRateInHz <= 0)
		return android_media_AudioRecord_ERROR_BAD_VALUE;

	snd_pcm_uframes_t period;
	snd_pcm_t *pcm = open_capture(sampleRateInHz, channels, 0, &period);
	if (!pcm)
		return android_media_AudioRecord_ERROR;
	snd_pcm_close(pcm);
	if (period > INT_MAX / frame_size)
		return android_media_AudioRecord_ERROR;
	return (jint)(period * frame_size);
}

JNIEXPORT void JNICALL Java_android_media_AudioRecord_native_1record(JNIEnv *env, jobject this, jlong pcm_handle_ptr)
{
	if (!microphone_allowed())
		return;

	snd_pcm_t *pcm_handle = _PTR(pcm_handle_ptr);
	if (snd_pcm_prepare(pcm_handle) >= 0)
		snd_pcm_start(pcm_handle);
}

JNIEXPORT void JNICALL Java_android_media_AudioRecord_native_1stop(JNIEnv *env, jobject this, jlong pcm_handle_ptr)
{
	/* Interrupt a pending read before release waits for it to leave ALSA. */
	snd_pcm_drop(_PTR(pcm_handle_ptr));
}

JNIEXPORT jint JNICALL Java_android_media_AudioRecord_native_1read(JNIEnv *env, jobject this, jlong pcm_handle_ptr, jshortArray audio_data, jint offset_in_shorts, jint frames_to_read)
{
	if (!microphone_allowed() || frames_to_read <= 0)
		return 0;

	snd_pcm_t *pcm_handle = _PTR(pcm_handle_ptr);
	jshort *buffer = (*env)->GetShortArrayElements(env, audio_data, NULL);
	if (!buffer)
		return 0;

	snd_pcm_sframes_t frames_read = snd_pcm_readi(pcm_handle, buffer + offset_in_shorts, frames_to_read);
	if (frames_read == -EPIPE && snd_pcm_recover(pcm_handle, -EPIPE, 1) >= 0)
		frames_read = snd_pcm_readi(pcm_handle, buffer + offset_in_shorts, frames_to_read);
	(*env)->ReleaseShortArrayElements(env, audio_data, buffer, frames_read > 0 ? 0 : JNI_ABORT);
	return frames_read > 0 ? (jint)frames_read : 0;
}

JNIEXPORT void JNICALL Java_android_media_AudioRecord_native_1release(JNIEnv *env, jobject this, jlong pcm_handle_ptr)
{
	if (pcm_handle_ptr)
		snd_pcm_close(_PTR(pcm_handle_ptr));
}
