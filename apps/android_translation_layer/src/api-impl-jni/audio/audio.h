#pragma once

#include <alsa/asoundlib.h>

#define PCM_DEVICE "default"

int helper_hw_params_init(snd_pcm_t *pcm_handle, snd_pcm_hw_params_t *params, unsigned int rate, unsigned int channels, snd_pcm_format_t format);

/* In a Flatpak the microphone is PulseAudio's (--socket=pulseaudio); outside only with ATL_UGLY_ENABLE_MICROPHONE */
int microphone_allowed(void);
