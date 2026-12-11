// SPDX-License-Identifier: GPL-2.0-only
/* Prepare the first MSM fbdev scanout before exposing it to userspace.
 * The OEM framebuffer is never mapped or written. A complete copy of the
 * same Microsoft artwork replaces it at the first ordinary DRM modeset.
 * No worker repaints after this one-time initialization.
 */
#include <linux/backlight.h>
#include <linux/fb.h>
#include <linux/of.h>
#include <linux/mutex.h>
#include <linux/slab.h>
#include <linux/zlib.h>
#include "diamond-pixi7-splash.h"
#include "diamond-pixi7-splash-pixels.h"
#include "diamond-pixi7-splash-data.h"

/* Stage only the exact built-in RGB artwork, never firmware framebuffer
 * memory. Inflate while the old frame can still be visible, before starting
 * the mandatory guarded MDSS/MDP/DSI takeover.
 */
static DEFINE_MUTEX(diamond_splash_cache_lock);
static unsigned char *diamond_splash_cached_rgb;
static bool diamond_splash_warm_attempted;

static unsigned char *diamond_splash_decode(void)
{
	unsigned char *rgb = kvmalloc(DIAMOND_SPLASH_RGB_BYTES, GFP_KERNEL);
	int length;

	if (!rgb)
		return NULL;
	length = zlib_inflate_blob(rgb, DIAMOND_SPLASH_RGB_BYTES,
			diamond_pixi7_splash_deflate, sizeof(diamond_pixi7_splash_deflate));
	if (length != DIAMOND_SPLASH_RGB_BYTES) {
		kvfree(rgb);
		return NULL;
	}
	return rgb;
}

static void diamond_splash_predecode_once(void)
{
	mutex_lock(&diamond_splash_cache_lock);
	if (!diamond_splash_warm_attempted) {
		diamond_splash_warm_attempted = true;
		diamond_splash_cached_rgb = diamond_splash_decode();
	}
	mutex_unlock(&diamond_splash_cache_lock);
}

static unsigned char *diamond_splash_take_decoded(void)
{
	unsigned char *rgb;

	mutex_lock(&diamond_splash_cache_lock);
	diamond_splash_warm_attempted = true;
	rgb = diamond_splash_cached_rgb;
	diamond_splash_cached_rgb = NULL;
	mutex_unlock(&diamond_splash_cache_lock);
	return rgb;
}

int diamond_pixi7_splash_guard(struct device *dev)
{
	struct device_node *panel_node, *backlight_node, *supplier_node;
	bool mdss;
	struct backlight_device *backlight;
	int ret;

	if (!of_machine_is_compatible("alcatel,9006w"))
		return 0;
	mdss = of_device_is_compatible(dev->of_node, "qcom,mdss");
	if (!mdss && !of_device_is_compatible(dev->of_node, "qcom,msm8916-mdp5"))
		return 0;
	/* The MDSS caller runs before resetting the boot stream or creating
	 * MDP/DSI children. Its explicit backlight supplier link makes the
	 * driver core wait before parent PM attachment. MDP5 repeats the guard
	 * before its later timing/IOMMU handoff. No OEM pixels are rewritten.
	 */
	panel_node = of_find_compatible_node(NULL, NULL, "alcatel,9006w-hx8279a");
	if (!panel_node)
		return dev_err_probe(dev, -ENODEV, "Diamond takeover panel is missing\n");
	if (!of_device_is_available(panel_node)) {
		of_node_put(panel_node);
		return dev_err_probe(dev, -ENODEV, "Diamond takeover panel is disabled\n");
	}
	backlight_node = of_parse_phandle(panel_node, "backlight", 0);
	of_node_put(panel_node);
	if (!backlight_node)
		return dev_err_probe(dev, -EINVAL, "Diamond takeover backlight link is missing\n");
	if (mdss) {
		supplier_node = of_parse_phandle(dev->of_node, "backlight", 0);
		if (supplier_node != backlight_node) {
			of_node_put(supplier_node);
			of_node_put(backlight_node);
			return dev_err_probe(dev, -EINVAL,
				"Diamond MDSS backlight supplier differs from panel\n");
		}
		of_node_put(supplier_node);
	}
	backlight = of_find_backlight_by_node(backlight_node);
	of_node_put(backlight_node);
	if (!backlight)
		return dev_err_probe(dev, -EPROBE_DEFER, "Diamond takeover backlight is not bound\n");
	diamond_splash_predecode_once();
	ret = backlight_disable(backlight);
	put_device(&backlight->dev);
	if (ret)
		return dev_err_probe(dev, ret, "Diamond takeover backlight guard failed\n");
	/* Only drm_panel_enable restores illumination, after this board's panel
	 * enable callback observes two fresh vblanks. No timeout releases it.
	 */
	dev_info(dev, "Diamond takeover backlight guarded until complete scanout\n");
	return 0;
}

bool diamond_pixi7_splash_prepare(struct fb_info *info)
{
	unsigned char *rgb;
	int ret;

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
		kvfree(diamond_splash_take_decoded());
		pr_warn("diamond-splash: unsupported initial fbdev layout; takeover backlight remains guarded\n");
		return false;
	}
	rgb = diamond_splash_take_decoded();
	if (!rgb)
		rgb = diamond_splash_decode();
	if (!rgb) {
		pr_warn("diamond-splash: unable to decode initial artwork\n");
		return false;
	}
	ret = diamond_splash_copy(info->screen_buffer, info->screen_size,
				  info->fix.line_length, rgb, DIAMOND_SPLASH_RGB_BYTES);
	kvfree(rgb);
	if (ret) {
		pr_warn("diamond-splash: initial artwork preparation failed: %d\n", ret);
		return false;
	}
	wmb();
	pr_info("diamond-splash: Microsoft frame prepared before first DRM commit\n");
	return true;
}
