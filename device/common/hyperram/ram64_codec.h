// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// RAM64/dram/hyper.c packet format, with one dictionary per Linux page.
// A page-sized result selects the original bytes. Zero means invalid input.
#ifndef DIAMOND_RAM64_CODEC_H
#define DIAMOND_RAM64_CODEC_H

#define RAM64_HISTORY 4096
#define RAM64_MAX_WORDS 16384

static inline size_t ram64_encode(const u32 *src, size_t bytes, u32 *dst, u16 *history)
{
	size_t words = bytes / 4;
	unsigned int i = 0, out = 0, lit = 0;

	if (!words || words > RAM64_MAX_WORDS || bytes % 4)
		return 0;
	memset(history, 0, RAM64_HISTORY * sizeof(*history));
	while (i < words) {
		u32 hash = (src[i] * 2654435761U) >> 20;
		unsigned int prev = history[hash], run = 0;

		history[hash] = i + 1;
		if (prev) {
			prev--;
			while (i + run < words && src[i + run] == src[prev + run])
				run++;
		}
		if (run >= 3) {
			dst[out++] = ((i - prev) << 16) | run;
			lit = 0;
			i += run;
		} else {
			if (!lit) {
				if (out + 2 >= words)
					goto raw;
				dst[out++] = 0;
				lit = out;
			}
			dst[lit - 1]++;
			dst[out++] = src[i++];
		}
		if (out >= words)
			goto raw;
	}
	return out * 4;
raw:
	return bytes;
}

static inline int ram64_decode(const unsigned char *src, size_t length, u32 *dst, size_t bytes)
{
	size_t words = bytes / 4, size = length / 4;
	unsigned int i = 0, out = 0;

	if (length % 4 || bytes % 4 || !size ||
	    words > RAM64_MAX_WORDS || size >= words)
		return -EINVAL;
	while (i < size) {
		u32 code;
		unsigned int distance, run;

		// A compressed object may start at an unaligned address.
		memcpy(&code, src + 4 * i++, 4);
		distance = code >> 16;
		run = code & 65535;
		if (!run || run > words - out || distance > out)
			return -EINVAL;
		if (distance) {
			while (run--) {
				dst[out] = dst[out - distance];
				out++;
			}
		} else {
			if (run > size - i)
				return -EINVAL;
			memcpy(dst + out, src + 4 * i, 4 * run);
			i += run;
			out += run;
		}
	}
	return out == words ? 0 : -EINVAL;
}

#endif
