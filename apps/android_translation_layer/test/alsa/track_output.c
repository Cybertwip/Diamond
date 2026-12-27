// SPDX-License-Identifier: GPL-3.0-only
/* Test-only PCM for AudioTrackTest. ALSA owns the queue and start threshold.
 * The optional capture file starts with a big-endian frame index controlled
 * by the test, followed by the interleaved S16_LE samples sent to ALSA. */
#include <alsa/asoundlib.h>
#include <alsa/pcm_external.h>
#include <arpa/inet.h>
#include <sys/eventfd.h>
#include <unistd.h>

static int start(snd_pcm_ioplug_t *io)
{
	fprintf(stderr, "PCM start queued=%lu capacity=%lu\n",
	        (unsigned long)(io->appl_ptr - io->hw_ptr), (unsigned long)io->buffer_size);
	return 0;
}

static int stop(snd_pcm_ioplug_t *io)
{
	return 0;
}

static int pause_track(snd_pcm_ioplug_t *io, int enable)
{
	return 0;
}

static snd_pcm_sframes_t pointer(snd_pcm_ioplug_t *io)
{
	FILE *capture = io->private_data;
	uint32_t frame;
	if (capture && pread(fileno(capture), &frame, sizeof(frame), 0) == sizeof(frame))
		return ntohl(frame) % io->buffer_size;
	return 0;
}

static int prepare(snd_pcm_ioplug_t *io)
{
	FILE *capture = io->private_data;
	if (capture) {
		uint32_t frame = 0;
		if (pwrite(fileno(capture), &frame, sizeof(frame), 0) != sizeof(frame) ||
		    fseek(capture, 0, SEEK_END) != 0)
			return -EIO;
	}
	return 0;
}

static snd_pcm_sframes_t transfer(snd_pcm_ioplug_t *io, const snd_pcm_channel_area_t *areas,
                                 snd_pcm_uframes_t offset, snd_pcm_uframes_t size)
{
	FILE *capture = io->private_data;
	if (capture) {
		const uint8_t *src = (const uint8_t *)areas[0].addr + (areas[0].first + offset * areas[0].step) / 8;
		if (fwrite(src, io->channels * sizeof(int16_t), size, capture) != size || fflush(capture) != 0)
			return -EIO;
	}
	fprintf(stderr, "PCM write frames=%lu state=%s\n", (unsigned long)size, snd_pcm_state_name(io->state));
	return size;
}

static int finish(snd_pcm_ioplug_t *io)
{
	if (io->private_data)
		fclose(io->private_data);
	close(io->poll_fd);
	free(io);
	return 0;
}

static const snd_pcm_ioplug_callback_t callbacks = {
	.prepare = prepare,
	.start = start, .stop = stop, .pointer = pointer, .transfer = transfer, .pause = pause_track, .close = finish,
};

SND_PCM_PLUGIN_DEFINE_FUNC(atlfixture)
{
	snd_pcm_ioplug_t *io = calloc(1, sizeof(*io));
	if (!io)
		return -ENOMEM;
	io->version = SND_PCM_IOPLUG_VERSION;
	io->name = "ATL test output";
	io->poll_fd = eventfd(0, EFD_NONBLOCK | EFD_CLOEXEC);
	if (io->poll_fd < 0) {
		int error = -errno;
		free(io);
		return error;
	}
	io->poll_events = POLLIN;
	io->callback = &callbacks;
	const char *path = getenv("ATL_TEST_PCM");
	if (path && !(io->private_data = fopen(path, "w+b"))) {
		int error = -errno;
		finish(io);
		return error;
	}
	int rc = snd_pcm_ioplug_create(io, name, stream, mode);
	if (rc < 0) {
		finish(io);
		return rc;
	}
	const unsigned int access = SND_PCM_ACCESS_RW_INTERLEAVED, format = SND_PCM_FORMAT_S16_LE;
	if ((rc = snd_pcm_ioplug_set_param_list(io, SND_PCM_IOPLUG_HW_ACCESS, 1, &access)) < 0 ||
	    (rc = snd_pcm_ioplug_set_param_list(io, SND_PCM_IOPLUG_HW_FORMAT, 1, &format)) < 0 ||
	    (rc = snd_pcm_ioplug_set_param_minmax(io, SND_PCM_IOPLUG_HW_CHANNELS, 1, 2)) < 0 ||
	    (rc = snd_pcm_ioplug_set_param_minmax(io, SND_PCM_IOPLUG_HW_RATE, 8000, 96000)) < 0 ||
	    (rc = snd_pcm_ioplug_set_param_minmax(io, SND_PCM_IOPLUG_HW_BUFFER_BYTES, 64, 65536)) < 0 ||
	    (rc = snd_pcm_ioplug_set_param_minmax(io, SND_PCM_IOPLUG_HW_PERIOD_BYTES, 16, 16384)) < 0 ||
	    (rc = snd_pcm_ioplug_set_param_minmax(io, SND_PCM_IOPLUG_HW_PERIODS, 2, 16)) < 0) {
		snd_pcm_ioplug_delete(io);
		return rc;
	}
	*pcmp = io->pcm;
	return 0;
}
SND_PCM_PLUGIN_SYMBOL(atlfixture);
