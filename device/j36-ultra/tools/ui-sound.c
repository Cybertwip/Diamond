// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Play a short interleaved stereo S16_LE cue through the kernel ALSA ABI.
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <sound/asound.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/ioctl.h>
#include <unistd.h>
#include "audio-output.h"

enum { PERIOD = 1024, FRAMES = 12288 };

static void mask(struct snd_pcm_hw_params *p, unsigned id, unsigned value)
{
    struct snd_mask *m = &p->masks[id - SNDRV_PCM_HW_PARAM_FIRST_MASK];
    memset(m, 0, sizeof(*m));
    m->bits[value / 32] = 1U << (value % 32);
}

static void interval(struct snd_pcm_hw_params *p, unsigned id, unsigned value)
{
    struct snd_interval *i = &p->intervals[id - SNDRV_PCM_HW_PARAM_FIRST_INTERVAL];
    *i = (struct snd_interval){ .min = value, .max = value, .integer = 1 };
}

static int configure(int fd)
{
    struct snd_pcm_hw_params p = {0};
    memset(p.masks, 0xff, sizeof(p.masks));
    for (unsigned i = 0; i < sizeof(p.intervals)/sizeof(p.intervals[0]); ++i)
        p.intervals[i].max = UINT_MAX;
    p.rmask = UINT_MAX;
    mask(&p, SNDRV_PCM_HW_PARAM_ACCESS, SNDRV_PCM_ACCESS_RW_INTERLEAVED);
    mask(&p, SNDRV_PCM_HW_PARAM_FORMAT, SNDRV_PCM_FORMAT_S16_LE);
    mask(&p, SNDRV_PCM_HW_PARAM_SUBFORMAT, SNDRV_PCM_SUBFORMAT_STD);
    interval(&p, SNDRV_PCM_HW_PARAM_CHANNELS, DIAMOND_OUTPUT_CHANNELS);
    interval(&p, SNDRV_PCM_HW_PARAM_RATE, DIAMOND_OUTPUT_RATE);
    interval(&p, SNDRV_PCM_HW_PARAM_PERIOD_SIZE, PERIOD);
    interval(&p, SNDRV_PCM_HW_PARAM_BUFFER_SIZE, FRAMES);
    if (ioctl(fd, SNDRV_PCM_IOCTL_HW_PARAMS, &p) < 0) return -1;
    struct snd_pcm_sw_params sw = {
        .tstamp_mode = SNDRV_PCM_TSTAMP_NONE, .period_step = 1,
        .avail_min = PERIOD, .start_threshold = PERIOD, .stop_threshold = FRAMES,
        .boundary = FRAMES
    };
    while (sw.boundary <= (LONG_MAX - FRAMES)/2) sw.boundary *= 2;
    if (ioctl(fd, SNDRV_PCM_IOCTL_SW_PARAMS, &sw) < 0) return -1;
    return ioctl(fd, SNDRV_PCM_IOCTL_PREPARE);
}

int main(int argc, char **argv)
{
    if (argc != 2) return 2;
    int16_t samples[FRAMES * 2];
    FILE *file = fopen(argv[1], "rb");
    if (!file) return 1;
    size_t count = fread(samples, sizeof(int16_t)*2, FRAMES, file);
    int valid = count == FRAMES && fgetc(file) == EOF && !ferror(file);
    fclose(file);
    if (!valid) return 1;
    int fd = open("/dev/snd/pcmC0D0p", O_WRONLY | O_NONBLOCK | O_CLOEXEC);
    if (fd < 0) return 1;
    int result = configure(fd);
    if (!result) {
        int flags = fcntl(fd, F_GETFL);
        if (flags < 0 || fcntl(fd, F_SETFL, flags & ~O_NONBLOCK) < 0)
            result = -1;
    }
    size_t written = 0;
    while (!result && written < FRAMES) {
        struct snd_xferi xfer = { .buf = samples + written*2, .frames = FRAMES-written };
        if (ioctl(fd, SNDRV_PCM_IOCTL_WRITEI_FRAMES, &xfer) < 0) {
            if (errno == EINTR) continue;
            result = -1;
        } else if (xfer.result <= 0) result = -1;
        else written += xfer.result;
    }
    if (!result) result = ioctl(fd, SNDRV_PCM_IOCTL_DRAIN);
    close(fd);
    return result != 0;
}
