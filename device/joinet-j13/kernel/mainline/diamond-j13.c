// SPDX-License-Identifier: GPL-2.0-only
// Joinet J13 GS702C. Inherit the loader's scanout without reprogramming
// the LCD, backlight, clocks, pin mux or DMA addresses.
#include <linux/init.h>
#include <linux/io.h>
#include <linux/memblock.h>
#include <linux/platform_data/simplefb.h>
#include <linux/platform_device.h>
#include <linux/sizes.h>
#include <asm/early_ioremap.h>
#include <asm/mach/arch.h>

#define J13_DE		0xb02f0000
#define J13_WIDTH	1024
#define J13_HEIGHT	600
#define J13_STRIDE	(J13_WIDTH * 4)
#define J13_BYTES	(J13_STRIDE * J13_HEIGHT)

static phys_addr_t j13_scanout __initdata;

static void __init j13_reserve(void)
{
	void __iomem *de = early_ioremap(J13_DE, SZ_4K);
	unsigned int plane;
	u32 enabled = 0;

	if (!de)
		return;
	// PATH1 and PATH2 can both be off during a recovery boot.
	if (readl(de + 0x108))
		enabled |= readl(de + 0x100);
	if (readl(de + 0x148))
		enabled |= readl(de + 0x140);
	for (plane = 0; plane < 2; ++plane) {
		void __iomem *video = de + 0x220 + plane * 0x80;
		phys_addr_t base;

		if (!(enabled & BIT(plane)))
			continue;
		// ISIZE encodes width and height minus one. STR is in 8-byte units.
		if (readl(video + 4) != (((J13_HEIGHT - 1) << 16) | (J13_WIDTH - 1)) ||
		    readl(video + 0x48) != J13_STRIDE / 8)
			continue;
		base = readl(video + 0x30);
		if (base < SZ_32M || !IS_ALIGNED(base, PAGE_SIZE) ||
		    base > SZ_512M - J13_BYTES ||
		    !memblock_is_region_memory(base, J13_BYTES) ||
		    memblock_is_region_reserved(base, J13_BYTES))
			continue;
		if (!memblock_mark_nomap(base, J13_BYTES))
			j13_scanout = base;
		break;
	}
	early_iounmap(de, SZ_4K);
	if (!j13_scanout)
		pr_warn("J13: no verified boot framebuffer\n");
}

static int __init j13_display(void)
{
	struct resource mem = DEFINE_RES_MEM(j13_scanout, J13_BYTES);
	const struct simplefb_platform_data fb = {
		.width = J13_WIDTH, .height = J13_HEIGHT,
		.stride = J13_STRIDE, .format = "a8b8g8r8",
	};

	if (!j13_scanout)
		return 0;
	return PTR_ERR_OR_ZERO(platform_device_register_resndata(NULL, "simple-framebuffer",
				PLATFORM_DEVID_NONE, &mem, 1, &fb, sizeof(fb)));
}
device_initcall(j13_display);

static const char *const j13_compat[] __initconst = { "joinet,j13", NULL };

DT_MACHINE_START(DIAMOND_J13, "Joinet J13")
	.dt_compat = j13_compat,
	.reserve = j13_reserve,
MACHINE_END
