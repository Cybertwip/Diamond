/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
/* Shared by LK (uncached DRAM) and Linux (write-combined scanout). The caller
 * supplies splash_fill() for aligned XRGB8888 words. Never read scanout. */
#ifndef J36_SPLASH_DIAMOND_H
#define J36_SPLASH_DIAMOND_H

enum { SPLASH_WIDTH = 640, SPLASH_LEFT = 180, SPLASH_RIGHT = 460,
       SPLASH_TOP = 80, SPLASH_BOTTOM = 360 };

struct diamond_history {
	short left[SPLASH_BOTTOM - SPLASH_TOP], right[SPLASH_BOTTOM - SPLASH_TOP];
	int valid;
};

struct diamond_point { int x, y, z; };
struct diamond_edge { int first, end, x, step; };
struct diamond_facet { struct diamond_edge edge[3]; int light, opacity; };
struct diamond_cut { int x; unsigned int toggle; };

static inline int diamond_zoom(int zoom, int axis, unsigned int elapsed_us, int *fraction)
{
	int amount = __builtin_abs(axis) - 500;
	if (amount <= 0) { *fraction = 0; return zoom; }
	if (elapsed_us > 100000) elapsed_us = 100000;
	/* Full travel is 45 percentage points/s. Carry subpixel input between
	 * frames so a light tilt still moves at either 30 or 60 samples/s. */
	int motion = (axis < 0 ? amount : -amount) * 9 * (int)(elapsed_us / 10) + *fraction;
	zoom += motion / 719200;
	*fraction = motion % 719200;
	if (zoom <= 4500 || zoom >= 10000) *fraction = 0;
	return zoom < 4500 ? 4500 : zoom > 10000 ? 10000 : zoom;
}

static int diamond_sin(unsigned int phase)
{
	static const short sine[65] = {
		0,100,200,297,392,483,569,650,724,792,851,903,946,980,1004,1019,
		1024,1019,1004,980,946,903,851,792,724,650,569,483,392,297,200,100,
		0,-100,-200,-297,-392,-483,-569,-650,-724,-792,-851,-903,-946,-980,-1004,-1019,
		-1024,-1019,-1004,-980,-946,-903,-851,-792,-724,-650,-569,-483,-392,-297,-200,-100,0
	};
	unsigned int i = (phase & 1023) >> 4;
	int f = phase & 15;
	return (sine[i] * (16 - f) + sine[i + 1] * f) / 16;
}

/* Vertices have four fractional bits. Carry ten more while stepping an edge,
 * so each edge needs one division for its entire lifetime. */
static struct diamond_edge diamond_edge(struct diamond_point a, struct diamond_point b)
{
	struct diamond_edge e;
	if (a.y > b.y) { struct diamond_point tmp = a; a = b; b = tmp; }
	e.first = (a.y + 15) / 16;
	e.end = (b.y + 15) / 16;
	e.step = e.first == e.end ? 0 : (b.x - a.x) * 16384 / (b.y - a.y);
	e.x = a.x * 1024 + (e.first * 16 - a.y) * e.step / 16;
	return e;
}

static void diamond_project(struct diamond_facet facets[8], unsigned int phase, int zoom, int stage)
{
	static const short v[6][3] = {
		{0,-132,0}, {0,132,0}, {-108,0,0}, {0,0,-108}, {108,0,0}, {0,0,108}
	};
	static const unsigned char faces[8][3] = {
		{0,2,3}, {0,3,4}, {0,4,5}, {0,5,2}, {1,3,2}, {1,4,3}, {1,5,4}, {1,2,5}
	};
	struct diamond_point p[6];
	int order[8], depth[8], i, j;
	int s = diamond_sin(phase), c = diamond_sin(phase + 256);
	for (i = 0; i < 6; i++) {
		int x = v[i][0] * 16 * zoom / 10000, y = v[i][1] * 16 * zoom / 10000;
		int z = v[i][2] * 16 * zoom / 10000;
		int rx = (x * c + z * s) / 1024, rz = (-x * s + z * c) / 1024;
		int ty = (y * 989 - rz * 265) / 1024, tz = (y * 265 + rz * 989) / 1024;
		p[i].x = 320 * 16 + rx * 6720 / (6720 + tz);
		p[i].y = 218 * 16 + ty * 6720 / (6720 + tz);
		p[i].z = tz / 16;
	}
	for (i = 0; i < 8; i++) {
		depth[i] = p[faces[i][0]].z + p[faces[i][1]].z + p[faces[i][2]].z;
		for (j = i; j && depth[order[j-1]] < depth[i]; j--) order[j] = order[j-1];
		order[j] = i;
	}
	for (i = 0; i < 8; i++) {
		int f = order[i];
		struct diamond_point a = p[faces[f][0]], b = p[faces[f][1]], cpt = p[faces[f][2]];
		int light = 220 - depth[f] / 3 - (a.x + b.x + cpt.x - 960 * 16) / 160;
		facets[i].edge[0] = diamond_edge(a, b);
		facets[i].edge[1] = diamond_edge(b, cpt);
		facets[i].edge[2] = diamond_edge(cpt, a);
		facets[i].light = light < 112 ? 112 : light > 250 ? 250 : light;
		facets[i].opacity = f < stage ? 184 : 156;
	}
}

static void diamond_cut(struct diamond_cut *cuts, int *count, int x, unsigned int mask)
{
	int i = (*count)++;
	while (i && cuts[i-1].x > x) { cuts[i] = cuts[i-1]; i--; }
	cuts[i].x = x;
	cuts[i].toggle = mask;
}

static unsigned int diamond_blend(unsigned int bg, unsigned int fg, unsigned int alpha)
{
	unsigned int rb = ((bg & 0xff00ff) * (256-alpha) + (fg & 0xff00ff) * alpha) >> 8;
	unsigned int g = ((bg & 0xff00) * (256-alpha) + (fg & 0xff00) * alpha) >> 8;
	return 0xff000000 | (rb & 0xff00ff) | (g & 0xff00);
}

static void diamond_draw(struct diamond_history *history, unsigned int *fb,
			 unsigned int phase, int zoom, unsigned int tint, int stage)
{
	struct diamond_facet facets[8];
	int y;
	diamond_project(facets, phase, zoom, stage);
	for (y = SPLASH_TOP; y < SPLASH_BOTTOM; y++) {
		struct diamond_cut cuts[32]; /* at most four transitions per triangle */
		unsigned int colors[8], mask = 0;
		int row = y - SPLASH_TOP, n = 0, i, start, end, x;
		int shade = 14 + (240 - __builtin_abs(y - 240)) / 30;
		unsigned int bg = 0xff000003 + shade * 0x010101;
		for (i = 0; i < 8; i++) {
			struct diamond_facet *f = &facets[i];
			int lo = SPLASH_RIGHT * 16384, hi = SPLASH_LEFT * 16384, j, blue;
			unsigned int bit = 1u << i;
			for (j = 0; j < 3; j++) {
				struct diamond_edge *e = &f->edge[j];
				if (y < e->first || y >= e->end) continue;
				if (e->x < lo) lo = e->x;
				if (e->x > hi) hi = e->x;
				e->x += e->step;
			}
			lo = (lo + 16383) / 16384;
			hi = hi / 16384 + 1;
			if (lo < SPLASH_LEFT) lo = SPLASH_LEFT;
			if (hi > SPLASH_RIGHT) hi = SPLASH_RIGHT;
			if (lo >= hi) continue;
			diamond_cut(cuts, &n, lo, bit | (bit << 8));
			diamond_cut(cuts, &n, hi, bit | (bit << 8));
			if (hi - lo > 2) {
				diamond_cut(cuts, &n, lo + 1, bit << 8);
				diamond_cut(cuts, &n, hi - 1, bit << 8);
			}
			shade = 48 - __builtin_abs(y - 145) / 2;
			shade = f->light + (shade > 0 ? shade : 0);
			if (shade > 255) shade = 255;
			blue = shade > 247 ? 255 : shade + 8;
			colors[i] = ((shade * ((tint >> 16) & 255) / 255) << 16) |
				((shade * ((tint >> 8) & 255) / 255) << 8) | (blue * (tint & 255) / 255);
		}
		start = n ? cuts[0].x : SPLASH_RIGHT;
		end = n ? cuts[n-1].x : SPLASH_LEFT;
		x = history->valid ? history->left[row] : SPLASH_LEFT;
		if (x > start) x = start;
		if (history->valid && history->right[row] > end) end = history->right[row];
		if (!history->valid) end = SPLASH_RIGHT;
		history->left[row] = start;
		history->right[row] = n ? cuts[n-1].x : SPLASH_LEFT;
		for (i = 0; x < end;) {
			unsigned int color = bg, layers = mask & 255;
			int next = i < n ? cuts[i].x : end;
			while (layers) {
				int f = __builtin_ctz(layers);
				int rim = mask & (256u << f), alpha = facets[f].opacity;
				if (rim) alpha = alpha > 178 ? 240 : alpha + 62;
				color = diamond_blend(color, rim ? 0xeaf3ff : colors[f], alpha);
				layers &= layers - 1;
			}
			if (x < next) splash_fill(fb + y * SPLASH_WIDTH + x, color, next - x);
			x = next;
			while (i < n && cuts[i].x == x) mask ^= cuts[i++].toggle;
		}
	}
	history->valid = 1;
}
#endif
