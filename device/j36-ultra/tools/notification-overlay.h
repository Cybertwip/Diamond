/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#ifndef DIAMOND_NOTIFICATION_OVERLAY_H
#define DIAMOND_NOTIFICATION_OVERLAY_H
#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>
#include <string.h>

#define NOTIFICATION_MAGIC UINT32_C(0x31414c44)
#define NOTIFICATION_MAX_BYTES (16u*1024u*1024u)
/* Little-endian v1; pixels are tightly packed X8R8G8B8. Zero dimensions close
 * an overlay. No file path, process identifier or input action is accepted. */
struct notification_header {
    uint32_t magic,version,sequence,canvas_width,canvas_height,x,y,width,height,bytes;
};
static bool notification_valid(const struct notification_header *h,unsigned width,unsigned height,size_t file_size)
{
    if(h->magic!=NOTIFICATION_MAGIC||h->version!=1||h->canvas_width!=width||h->canvas_height!=height||
       !width||!height||width>4096||height>4096||file_size<sizeof *h)return false;
    if(!h->width||!h->height)
        return !h->x&&!h->y&&!h->width&&!h->height&&!h->bytes&&file_size==sizeof *h;
    if(h->x>=width||h->y>=height||h->width>width-h->x||h->height>height-h->y)return false;
    uint64_t bytes=(uint64_t)h->width*h->height*4;
    return bytes<=NOTIFICATION_MAX_BYTES&&h->bytes==bytes&&file_size==sizeof *h+bytes;
}
static bool notification_copy(char *destination,size_t destination_size,size_t stride,
    unsigned width,unsigned height,const struct notification_header *h,const char *pixels,size_t size)
{
    if(!notification_valid(h,width,height,sizeof *h+size)||!h->bytes||!pixels||
       stride<(size_t)width*4||height>destination_size/stride)return false;
    for(unsigned row=0;row<h->height;row++)
        memcpy(destination+(size_t)(h->y+row)*stride+(size_t)h->x*4,
            pixels+(size_t)row*h->width*4,(size_t)h->width*4);
    return true;
}
#endif
