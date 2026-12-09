/* SPDX-License-Identifier: GPL-2.0-only */
/* Shared with the host bounds/stride test. No device access or allocation. */
#ifndef DIAMOND_PIXI7_SPLASH_PIXELS_H
#define DIAMOND_PIXI7_SPLASH_PIXELS_H

#define DIAMOND_SPLASH_WIDTH 600u
#define DIAMOND_SPLASH_HEIGHT 1024u
#define DIAMOND_SPLASH_RGB_BYTES (DIAMOND_SPLASH_WIDTH * DIAMOND_SPLASH_HEIGHT * 3u)

static int diamond_splash_copy(unsigned char *target, unsigned long target_size,
		unsigned long stride, const unsigned char *rgb, unsigned long rgb_size)
{
	unsigned long x, y;

	if (!target || !rgb || rgb_size != DIAMOND_SPLASH_RGB_BYTES ||
	    stride < DIAMOND_SPLASH_WIDTH * 4u ||
	    stride > target_size / DIAMOND_SPLASH_HEIGHT)
		return -1;

	for (y = 0; y < DIAMOND_SPLASH_HEIGHT; ++y) {
		unsigned char *out = target + y * stride;
		const unsigned char *in = rgb + y * DIAMOND_SPLASH_WIDTH * 3u;

		for (x = 0; x < DIAMOND_SPLASH_WIDTH; ++x) {
			out[4 * x] = in[3 * x + 2];
			out[4 * x + 1] = in[3 * x + 1];
			out[4 * x + 2] = in[3 * x];
			out[4 * x + 3] = 255;
		}
	}
	return 0;
}
#endif
