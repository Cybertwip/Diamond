// SPDX-License-Identifier: GPL-2.0-only
/* Prepare the first MSM fbdev scanout before exposing it to userspace.
 * The OEM framebuffer is never mapped or written. A complete copy of the
 * same Microsoft artwork replaces it at the first ordinary DRM modeset.
 * No worker repaints after this one-time initialization.
 */
#include <linux/fb.h>
#include <linux/of.h>
#include <linux/slab.h>
#include <linux/zlib.h>
#include "diamond-pixi7-splash.h"
#include "diamond-pixi7-splash-pixels.h"
#include "diamond-pixi7-splash-data.h"

bool diamond_pixi7_splash_prepare(struct fb_info *info)
{
	unsigned char *rgb;
	int length, ret;

	if (!of_machine_is_compatible("alcatel,9006w"))
		return false;
	/* This board has one native 600x1024 XRGB/ARGB8888 framebuffer. Do not
	 * infer another layout from its address or reinterpret an unknown format.
	 */
	if (!info || !info->screen_buffer ||
	    info->var.xres != DIAMOND_SPLASH_WIDTH ||
	    info->var.yres != DIAMOND_SPLASH_HEIGHT ||
	    info->var.xoffset || info->var.yoffset ||
	    info->var.bits_per_pixel != 32 ||
	    info->var.red.offset != 16 || info->var.red.length != 8 ||
	    info->var.green.offset != 8 || info->var.green.length != 8 ||
	    info->var.blue.offset || info->var.blue.length != 8 ||
	    info->var.red.msb_right || info->var.green.msb_right ||
	    info->var.blue.msb_right || info->var.transp.msb_right ||
	    (info->var.transp.length &&
	     (info->var.transp.offset != 24 || info->var.transp.length != 8))) {
		pr_warn("diamond-splash: unsupported initial fbdev layout; retained display until userspace\n");
		return false;
	}
	rgb = kvmalloc(DIAMOND_SPLASH_RGB_BYTES, GFP_KERNEL);
	if (!rgb)
		return false;
	length = zlib_inflate_blob(rgb, DIAMOND_SPLASH_RGB_BYTES,
			diamond_pixi7_splash_deflate, sizeof(diamond_pixi7_splash_deflate));
	ret = length == DIAMOND_SPLASH_RGB_BYTES ?
		diamond_splash_copy(info->screen_buffer, info->screen_size,
			info->fix.line_length, rgb, length) : -EINVAL;
	kvfree(rgb);
	if (ret) {
		pr_warn("diamond-splash: initial artwork preparation failed: %d\n", ret);
		return false;
	}
	wmb();
	pr_info("diamond-splash: Microsoft frame prepared before first DRM commit\n");
	return true;
}
