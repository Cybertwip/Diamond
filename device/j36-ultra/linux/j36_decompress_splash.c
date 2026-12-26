// SPDX-License-Identifier: GPL-2.0-only
/* Keep the loader's panel IRQ and controls active during decompression. */
#include <linux/libfdt_env.h>
#include <libfdt.h>
#include "misc.h"

struct {
	unsigned int *pixels;
	unsigned long long start_tick;
	unsigned int last_tick, phase, tint, hold_ms;
	int zoom;
	char *phase_arg, *zoom_arg, *face_arg, *unpack_arg;
	int irq_active;
} j36_boot_frame;

static void splash_fill(unsigned int *dst, unsigned int color, int words)
{
	while (words--)
		*dst++ = color;
}
#include "j36_splash_diamond.h"
struct diamond_history j36_boot_history;

static unsigned long long ticks(void)
{
	/* CNT(P)CT is accessible with or without the zImage identity map. */
	unsigned int low, high;

	asm volatile("mrrc p15, 0, %0, %1, c14" : "=r"(low), "=r"(high));
	return ((unsigned long long)high << 32) | low;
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

#define LK_SPLASH 0x81e00800UL
#define LK_START ((void (*)(void))(LK_SPLASH+8))
#define LK_POLL  ((void (*)(void))(LK_SPLASH+12))
#define LK_STOP  ((void (*)(unsigned int *))(LK_SPLASH+16))

void j36_decompress_splash_setup(void *fdt, unsigned long heap_end)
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
	phase = argument(args, "diamond.phase=");
	if (!phase || strlen(phase) < 4 || (phase[4] && phase[4] != ' ')) return;
	j36_boot_frame.phase_arg = phase;
	j36_boot_frame.phase = number(phase) & 1023;
	zoom = number(argument(args, "diamond.zoom="));
	j36_boot_frame.zoom = (zoom >= 45 && zoom <= 100 ? zoom : 85) * 100;
	face = number(argument(args, "diamond.splash="));
	j36_boot_frame.tint = colors[face < 5 ? face : 0];
	j36_boot_frame.unpack_arg = argument(args, "diamond.unpack_ms=");
	j36_boot_frame.start_tick = ticks();
	j36_boot_frame.last_tick = j36_boot_frame.start_tick;
	j36_boot_frame.pixels = (unsigned int *)0x82700000;
    {
        char *field = argument(args, "diamond.lk_ms=");
        unsigned int ms = 0, n = 0;
        while (field && n < 6 && field[n] >= '0' && field[n] <= '9') {
            ms = ms * 10 + field[n++] - '0';
        }
        j36_boot_frame.hold_ms = ms < 5000 ? 5000 - ms : 0;
    }
    j36_boot_frame.zoom_arg = argument(args,"diamond.zoom=");
    j36_boot_frame.face_arg = argument(args,"diamond.splash=");
    /* The relocated zImage, its output, stack and heap must all fit below LK.
     * The loader's IRQ stack and vectors survive the ARM boot ABI handoff. */
    unsigned long vbar, control, aux;
    asm volatile("mrc p15,0,%0,c12,c0,0" : "=r"(vbar));
    asm volatile("mrc p15,0,%0,c1,c0,0" : "=r"(control));
    asm volatile("mrc p15,0,%0,c1,c0,1" : "=r"(aux));
    char *cache = argument(args,"diamond.unpack_cache=");
    if (cache && cache[0]=='0' && (!cache[1] || cache[1]==' ') &&
        (control & 5)==5 && (aux & (1<<6))) cache[0]='1';
    if (number(argument(args,"diamond.frameirq="))==1 && !(control & (1<<13)) &&
        vbar>=0x81e00000 && vbar<LK_SPLASH && heap_end>0x80008000 && heap_end<=0x81e00000 &&
        *(volatile unsigned int *)LK_SPLASH==0x4a365301 &&
        *(volatile unsigned int *)(LK_SPLASH+4)==vbar) {
        j36_boot_frame.irq_active=1;
        LK_START();
    }
}

void j36_decompress_splash_poll(void)
{
	unsigned int now, elapsed, phase;
	int row, i, full;

	if (!j36_boot_frame.pixels) return;
    if (j36_boot_frame.irq_active) { LK_POLL(); return; }
	now = ticks();
	if (now - j36_boot_frame.last_tick < 26000000 / 60) return;
	elapsed = now - j36_boot_frame.start_tick;
	if (elapsed / 26000 < j36_boot_frame.hold_ms) return;
	phase = (j36_boot_frame.phase + ((elapsed / 26) % 3141593) * 1024U / 3141593) & 1023;
	j36_boot_frame.last_tick = now;
	full = !j36_boot_history.valid;
	diamond_draw(&j36_boot_history, j36_boot_frame.pixels, phase, j36_boot_frame.zoom, j36_boot_frame.tint, 6);
	/* The zImage identity map may cache this DRAM. Clean the dirty scanout
	 * range to the point of coherency for RDMA; the Cortex-A7 line is 64 B. */
	for (row = full ? 0 : SPLASH_TOP; row < (full ? 480 : SPLASH_BOTTOM); row++) {
		unsigned long p = (unsigned long)(j36_boot_frame.pixels + row * SPLASH_WIDTH + (full ? 0 : SPLASH_LEFT)) & ~63UL;
		unsigned long end = (unsigned long)(j36_boot_frame.pixels + row * SPLASH_WIDTH + (full ? SPLASH_WIDTH : SPLASH_RIGHT));
		for (; p < end; p += 64)
			asm volatile("mcr p15, 0, %0, c7, c10, 1" : : "r"(p) : "memory");
	}
	asm volatile("dsb sy" : : : "memory");
	for (i = 3; i >= 0; --i) {
		j36_boot_frame.phase_arg[i] = '0' + phase % 10;
		phase /= 10;
	}
}

static void set_digits(char *field, int width, unsigned int value)
{
    int i;
    unsigned long line, end;
    if (!field || width <= 0) return;
    for (i=0;i<width;i++) if (field[i]<'0' || field[i]>'9') return;
    if (field[width] && field[width]!=' ') return;
    end = (unsigned long)(field + width);
    while (width) { field[--width]='0'+value%10; value/=10; }
    /* The boot arguments live in the appended FDT, outside the unpacked
     * kernel. Publish the final digits before zImage drops its cached map.
     * A field can straddle two Cortex-A7 cache lines. */
    for (line = (unsigned long)field & ~63UL; line < end; line += 64)
        asm volatile("mcr p15, 0, %0, c7, c10, 1" : : "r"(line) : "memory");
    asm volatile("dsb sy" : : : "memory");
}

void j36_decompress_splash_finish(void)
{
    unsigned int style[3];
    if (j36_boot_frame.unpack_arg) {
        /* 26 MHz physical counter. Shift before dividing to cover several
         * minutes without requiring a 64-bit division helper in zImage. */
        unsigned int elapsed = (ticks() - j36_boot_frame.start_tick) >> 3;
        set_digits(j36_boot_frame.unpack_arg, 6, elapsed / 3250);
    }
    if (!j36_boot_frame.irq_active) return;
    LK_STOP(style);
    j36_boot_frame.irq_active=0;
    set_digits(j36_boot_frame.phase_arg,4,style[0]);
    set_digits(j36_boot_frame.zoom_arg,3,style[1]);
    set_digits(j36_boot_frame.face_arg,1,style[2]);
}
