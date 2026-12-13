/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#pragma once
#include <SDL.h>
#include "audio-output.h"

static SDL_AudioDeviceID open_media_audio(int samples)
{
    SDL_AudioSpec format = { .freq = DIAMOND_OUTPUT_RATE, .channels = DIAMOND_OUTPUT_CHANNELS,
                             .format = AUDIO_S16SYS, .samples = samples };
    // The dashboard's final selection sound can still own the hardware PCM.
    for (int attempt = 0; attempt < 6; ++attempt) {
        if (attempt) SDL_Delay(50);
        SDL_AudioDeviceID device = SDL_OpenAudioDevice(NULL, 0, &format, NULL, 0);
        if (device) return device;
    }
    return 0;
}
