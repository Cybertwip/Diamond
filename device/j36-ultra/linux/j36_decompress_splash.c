// SPDX-License-Identifier: GPL-2.0-only
/* The ARM decompressor runs with interrupts masked and no scheduler. Advance
 * LK's diamond at DEFLATE block boundaries. Keep the entire gzip input and
 * output history available to the boot inflater in a single call. */
#include <linux/libfdt_env.h>
#include <libfdt.h>
#include "misc.h"

struct {
	unsigned int *pixels;
	unsigned int start_tick, last_tick, phase, tint;
	int zoom;
	char *phase_arg;
} j36_boot_frame;

static void splash_fill(unsigned int *dst, unsigned int color, int words)
{
	while (words--)
		*dst++ = color;
}
#include "j36_splash_diamond.h"
struct diamond_history j36_boot_history;

static unsigned int ticks(void)
{
	/* CNT(P)CT is accessible with or without the zImage identity map. */
	unsigned int low, high;

	asm volatile("mrrc p15, 0, %0, %1, c14" : "=r"(low), "=r"(high));
	return low;
}

static char *argument(char *args, const char *name)
{
	size_t n = strlen(name);
	while (*args) {
		while (*args == ' ') args++;
		if (!strncmp(args, name, n)) return args + n;
		while (*args && *args != ' ') args++;
	}
	return NULL;
}

static unsigned int number(const char *p)
{
	unsigned int value = 0;
	while (p && *p >= '0' && *p <= '9' && value < 1024)
		value = 10 * value + (*p++ - '0');
	return value;
}

void j36_decompress_splash_setup(void *fdt)
{
	static const unsigned int colors[] = { 0xf8ffff, 0x5fff91, 0xff5a69, 0x55a0ff, 0xffe150 };
	int chosen, fb, len;
	char *args, *phase;
	const fdt32_t *reg;
	unsigned int face, zoom;

	if (!fdt || fdt_check_header(fdt) || fdt_node_check_compatible(fdt, 0, "j36,j36-ultra"))
		return;
	fb = fdt_node_offset_by_compatible(fdt, -1, "simple-framebuffer");
	reg = fdt_getprop(fdt, fb, "reg", &len);
	if (!reg || len != 8 || fdt32_to_cpu(reg[0]) != 0x82700000 ||
	    fdt32_to_cpu(reg[1]) != 640 * 480 * 4)
		return;
	chosen = fdt_path_offset(fdt, "/chosen");
	args = fdt_getprop_w(fdt, chosen, "bootargs", &len);
	if (!args || len < 1 || args[len-1]) return;
	phase = argument(args, "mixos.phase=");
	if (!phase || strlen(phase) < 4 || (phase[4] && phase[4] != ' ')) return;
	j36_boot_frame.phase_arg = phase;
	j36_boot_frame.phase = number(phase) & 1023;
	zoom = number(argument(args, "mixos.zoom="));
	j36_boot_frame.zoom = (zoom >= 45 && zoom <= 100 ? zoom : 85) * 100;
	face = number(argument(args, "mixos.splash="));
	j36_boot_frame.tint = colors[face < 5 ? face : 0];
	j36_boot_frame.start_tick = j36_boot_frame.last_tick = ticks();
	j36_boot_frame.pixels = (unsigned int *)0x82700000;
}

void j36_decompress_splash_poll(void)
{
	unsigned int now, elapsed, phase;
	int row, i;

	if (!j36_boot_frame.pixels) return;
	now = ticks();
	if (now - j36_boot_frame.last_tick < 26000000 / 60) return;
	elapsed = now - j36_boot_frame.start_tick;
	phase = (j36_boot_frame.phase + ((elapsed / 26) % 3141593) * 1024U / 3141593) & 1023;
	j36_boot_frame.last_tick = now;
	diamond_draw(&j36_boot_history, j36_boot_frame.pixels, phase, j36_boot_frame.zoom, j36_boot_frame.tint, 6);
	/* The zImage identity map may cache this DRAM. Clean the dirty scanout
	 * range to the point of coherency for RDMA; the Cortex-A7 line is 64 B. */
	for (row = SPLASH_TOP; row < SPLASH_BOTTOM; row++) {
		unsigned long p = (unsigned long)(j36_boot_frame.pixels + row * SPLASH_WIDTH + SPLASH_LEFT) & ~63UL;
		unsigned long end = (unsigned long)(j36_boot_frame.pixels + row * SPLASH_WIDTH + SPLASH_RIGHT);
		for (; p < end; p += 64)
			asm volatile("mcr p15, 0, %0, c7, c10, 1" : : "r"(p) : "memory");
	}
	asm volatile("dsb sy" : : : "memory");
	for (i = 3; i >= 0; --i) {
		j36_boot_frame.phase_arg[i] = '0' + phase % 10;
		phase /= 10;
	}
}
