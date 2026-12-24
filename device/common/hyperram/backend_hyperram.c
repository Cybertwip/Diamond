// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Diamond Linux zram adapter for the RAM64 dram/hyper.c word codec.
// Linux owns page lifetime, same-value pages, raw storage and memory limits.
// Each stream has its own dictionary. No allocations in the swap path.
#include <linux/kernel.h>
#include <linux/slab.h>
#include <linux/string.h>
#include "zcomp.h"

#include "../ram64_codec.h"

static int hyper_setup(struct zcomp_params *params)
{
	return params->dict_sz ? -EINVAL : 0;
}

static void hyper_release(struct zcomp_params *params)
{
}

static int hyper_create(struct zcomp_params *params, struct zcomp_ctx *ctx)
{
	ctx->context = kmalloc_array(RAM64_HISTORY, sizeof(u16), GFP_KERNEL);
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
	if (req->dst_len < req->src_len)
		return -EINVAL;
	req->dst_len = ram64_encode((const u32 *)req->src, req->src_len,
				    (u32 *)req->dst, ctx->context);
	return req->dst_len ? 0 : -EINVAL;
}

static int hyper_decompress(struct zcomp_params *params, struct zcomp_ctx *ctx,
			    struct zcomp_req *req)
{
	return ram64_decode(req->src, req->src_len, (u32 *)req->dst, req->dst_len);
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
