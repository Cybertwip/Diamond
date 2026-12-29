#include <alsa/asoundlib.h>
#include <glib.h>

#include "audio.h"

int helper_hw_params_init(snd_pcm_t *pcm_handle, snd_pcm_hw_params_t *params, unsigned int rate, unsigned int channels, snd_pcm_format_t format)
{
	/* Never install a partially constrained configuration. readi/writei
	 * rely on the negotiated frame matching the caller's sample buffer. */
	int ret = snd_pcm_hw_params_any(pcm_handle, params);
	if (ret < 0)
		return ret;
	ret = snd_pcm_hw_params_set_access(pcm_handle, params, SND_PCM_ACCESS_RW_INTERLEAVED);
	if (ret < 0)
		return ret;
	ret = snd_pcm_hw_params_set_format(pcm_handle, params, format);
	if (ret < 0)
		return ret;
	ret = snd_pcm_hw_params_set_channels(pcm_handle, params, channels);
	if (ret < 0)
		return ret;
	return snd_pcm_hw_params_set_rate_near(pcm_handle, params, &rate, NULL);
}

int microphone_allowed(void)
{
	return getenv("ATL_UGLY_ENABLE_MICROPHONE") || g_file_test("/.flatpak-info", G_FILE_TEST_EXISTS);
}
