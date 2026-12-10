/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef DIAMOND_PIXI7_SPLASH_H
#define DIAMOND_PIXI7_SPLASH_H

#include <linux/kconfig.h>
#include <linux/types.h>

struct fb_info;
struct device;

#if IS_ENABLED(CONFIG_DRM_DIAMOND_PIXI7_SPLASH)
int diamond_pixi7_splash_guard(struct device *dev);
bool diamond_pixi7_splash_prepare(struct fb_info *info);
#else
static inline int diamond_pixi7_splash_guard(struct device *dev)
{
	return 0;
}
static inline bool diamond_pixi7_splash_prepare(struct fb_info *info)
{
	return false;
}
#endif
#endif
