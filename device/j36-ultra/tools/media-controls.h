/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#ifndef DIAMOND_MEDIA_CONTROLS_H
#define DIAMOND_MEDIA_CONTROLS_H
#include <stdbool.h>
#include <stdlib.h>

/* Numeric order is also used by the input router. The screen uses the same
 * clockwise focus order on every renderer: rewind, play, forward, close. */
enum { BACKWARD, PLAY_PAUSE, FORWARD, CLOSE, MEDIA_ACTIONS };
struct media_rect { int x, y, w, h; };
struct media_controls {
    struct media_rect panel, buttons[MEDIA_ACTIONS];
    int radius;
};
typedef void (*media_span)(void *,int,int,int,unsigned);

static inline bool media_contains(struct media_rect a,int x,int y)
{
    return x>=a.x && y>=a.y && x-a.x<a.w && y-a.y<a.h;
}

static inline struct media_controls media_controls_layout(int w,int h)
{
    struct media_controls l={0};
    if (w<136 || h<116) return l;
    int wide=w>=472;
    int bw=wide?68:42,gap=wide?10:5,bh=wide?52:42;
    int padding=wide?12:6,bottom=wide?18:8;
    int panel_width=MEDIA_ACTIONS*bw+(MEDIA_ACTIONS-1)*gap+2*padding;
    if (panel_width>w-8) {
        gap=4; padding=4; bw=(w-8-2*padding-(MEDIA_ACTIONS-1)*gap)/MEDIA_ACTIONS;
        panel_width=MEDIA_ACTIONS*bw+(MEDIA_ACTIONS-1)*gap+2*padding;
    }
    l.radius=wide?13:9;
    l.panel=(struct media_rect){(w-panel_width)/2,h-bottom-bh-2*padding,panel_width,bh+2*padding};
    for (int i=0;i<MEDIA_ACTIONS;++i)
        l.buttons[i]=(struct media_rect){l.panel.x+padding+i*(bw+gap),l.panel.y+padding,bw,bh};
    return l;
}

static inline int media_action_at(struct media_controls l,int x,int y)
{
    for (int i=0;i<MEDIA_ACTIONS;++i)
        if (media_contains(l.buttons[i],x,y)) return i;
    return -1;
}

static inline int media_clamp_seek(int x,int left,int width)
{
    if (width<=0 || x<=left) return 0;
    return x-left>=width ? width : x-left;
}

static inline bool media_symbol(int action,int x,int y,bool paused)
{
    if (action==PLAY_PAUSE)
        return paused ? x>=-5 && x<=8 && 2*abs(y)<=8-x :
               abs(y)<=7 && (abs(x-4)<=1 || abs(x+4)<=1);
    if (action==CLOSE) return abs(x)<=6 && abs(abs(x)-abs(y))<=1;
    if (action==FORWARD) x=-x;
    /* Twin transport chevrons, not skip-track glyphs. */
    return abs(y)<=6 && (abs((x+4)-abs(y))<=1 || abs((x-3)-abs(y))<=1);
}

static inline void media_round_rect(void *s,media_span span,struct media_rect a,int radius,unsigned rgb)
{
    if (a.w<=0 || a.h<=0) return;
    if (radius>a.w/2) radius=a.w/2;
    if (radius>a.h/2) radius=a.h/2;
    for (int y=0;y<a.h;++y) {
        int edge=y<a.h-1-y?y:a.h-1-y;
        int inset=0;
        if (edge<radius) {
            int dy=radius-edge;
            while (inset<radius && (radius-inset)*(radius-inset)+dy*dy>radius*radius)
                ++inset;
        }
        if (a.w>2*inset) span(s,a.x+inset,a.y+y,a.w-2*inset,rgb);
    }
}

static inline void draw_media_controls(void *surface,media_span span,int width,int height,
                                       int focus,bool paused,bool can_seek)
{
    struct media_controls l=media_controls_layout(width,height);
    if (!l.panel.w) return;
    media_round_rect(surface,span,l.panel,l.radius+3,0x3b4a5b);
    l.panel.x++; l.panel.y++; l.panel.w-=2; l.panel.h-=2;
    media_round_rect(surface,span,l.panel,l.radius+2,0x101925);
    for (int i=0;i<MEDIA_ACTIONS;++i) {
        struct media_rect b=l.buttons[i];
        bool enabled=can_seek || (i!=FORWARD && i!=BACKWARD);
        unsigned bg=i==PLAY_PAUSE ? 0x8ae6d6 : 0x212e40;
        if (i==focus && enabled) {
            media_round_rect(surface,span,b,l.radius,0xdbfff7);
            b.x+=2;b.y+=2;b.w-=4;b.h-=4;
        }
        media_round_rect(surface,span,b,l.radius,enabled?bg:0x18232f);
        unsigned ink=!enabled?0x62778a : i==PLAY_PAUSE?0x082622 : 0xe4eef5;
        for (int y=-8;y<=8;++y) {
            int start=-12;
            bool drawing=false;
            for (int x=-12;x<=13;++x) {
                bool next=x<13 && media_symbol(i,x,y,paused);
                if (drawing && !next) span(surface,b.x+b.w/2+start,b.y+b.h/2+y,x-start,ink);
                if (!drawing && next) start=x;
                drawing=next;
            }
        }
    }
}
#endif
