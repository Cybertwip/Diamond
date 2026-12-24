// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Diamond Linux zram adapter for the RAM64 firmware/hyper.c word codec.
// Linux owns page lifetime, same-value pages, raw storage and memory limits.
// Each stream has its own dictionary. No allocations in the swap path.
#include <linux/kernel.h>
#include <linux/slab.h>
#include <linux/string.h>
#include "zcomp.h"

#define HISTORY 4096
#define MAX_WORDS 16384

static int hyper_setup(struct zcomp_params *params)
{
	return params->dict_sz ? -EINVAL : 0;
}

static void hyper_release(struct zcomp_params *params)
{
}

static int hyper_create(struct zcomp_params *params, struct zcomp_ctx *ctx)
{
	ctx->context = kmalloc_array(HISTORY, sizeof(u16), GFP_KERNEL);
	return ctx->context ? 0 : -ENOMEM;
}

static void hyper_destroy(struct zcomp_ctx *ctx)
{
	kfree(ctx->context);
	ctx->context = NULL;
}

static int hyper_compress(struct zcomp_params *params, struct zcomp_ctx *ctx,
			  struct zcomp_req *req)
{
	const u32 *src = (const u32 *)req->src;
	u32 *dst = (u32 *)req->dst;
	u16 *history = ctx->context;
	size_t words = req->src_len / 4;
	unsigned int i = 0, out = 0, lit = 0;

	if (!words || words > MAX_WORDS || req->src_len % 4 ||
	    req->dst_len < req->src_len)
		return -EINVAL;
	memset(history, 0, HISTORY * sizeof(*history));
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
	req->dst_len = out * 4;
	return 0;
raw:
	// zram uses a page-sized result to select its own raw representation.
	req->dst_len = req->src_len;
	return 0;
}

static int hyper_decompress(struct zcomp_params *params, struct zcomp_ctx *ctx,
			    struct zcomp_req *req)
{
	size_t words = req->dst_len / 4, size = req->src_len / 4;
	u32 *dst = (u32 *)req->dst;
	unsigned int i = 0, out = 0;

	if (req->src_len % 4 || req->dst_len % 4 || !size ||
	    words > MAX_WORDS || size >= words)
		return -EINVAL;
	while (i < size) {
		u32 code;
		unsigned int distance, run;

		// A compressed object may start at an unaligned address.
		memcpy(&code, req->src + 4 * i++, 4);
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
			memcpy(dst + out, req->src + 4 * i, 4 * run);
			i += run;
			out += run;
		}
	}
	return out == words ? 0 : -EINVAL;
}

const struct zcomp_ops backend_hyperram = {
	.name = "hyperram",
	.setup_params = hyper_setup,
	.release_params = hyper_release,
	.create_ctx = hyper_create,
	.destroy_ctx = hyper_destroy,
	.compress = hyper_compress,
	.decompress = hyper_decompress,
};
