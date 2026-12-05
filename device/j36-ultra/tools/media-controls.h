/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#ifndef MIXOS_MEDIA_CONTROLS_H
#define MIXOS_MEDIA_CONTROLS_H
#include <stdbool.h>
#include <stdlib.h>

enum { PLAY_PAUSE, BACKWARD, FORWARD, CLOSE, MEDIA_ACTIONS };
enum { BUTTON_SPACING=52, BUTTON_WIDTH=49, BUTTON_HEIGHT=32 };
typedef void (*media_span)(void *,int,int,int,unsigned);

static bool media_symbol(int action,int x,int y,bool paused)
{
    if (action==PLAY_PAUSE)
        return paused ? x>=-4 && x<=7 && 2*abs(y)<=7-x :
               abs(y)<=6 && (abs(x-3)<=1 || abs(x+3)<=1);
    if (action==CLOSE) return abs(x)<=6 && abs(abs(x)-abs(y))<=1;
    if (action==BACKWARD) x=-x;
    if (x>0) x-=7;
    return x>=-6 && x<=0 && abs(y)<=-x;
}

static void draw_media_controls(void *surface,media_span span,int width,int height,int focus,bool paused)
{
    int left=(width-MEDIA_ACTIONS*BUTTON_SPACING)/2, top=height-BUTTON_HEIGHT-8;
    if (left<0 || top<0) return;
    for (int i=0;i<MEDIA_ACTIONS;++i) {
        unsigned background=i==focus ? 0x2679b8 : 0x263041;
        for (int y=0;y<BUTTON_HEIGHT;++y) {
            int start=0;
            bool ink=false;
            for (int x=0;x<=BUTTON_WIDTH;++x) {
                bool next=x<BUTTON_WIDTH && media_symbol(i,x-24,y-BUTTON_HEIGHT/2,paused);
                if (next!=ink || x==BUTTON_WIDTH) {
                    if (x>start) span(surface,left+i*BUTTON_SPACING+start,top+y,x-start,ink?0xffffff:background);
                    start=x; ink=next;
                }
            }
        }
    }
}
#endif
