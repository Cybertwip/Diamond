// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
#ifndef DIAMOND_VIDEO_SCANOUT_H
#define DIAMOND_VIDEO_SCANOUT_H

#include <stdatomic.h>
#include <stdint.h>
#include <stddef.h>
#include <sys/mman.h>

// Single producer and consumer, each owning one slot. Exchanging their
// slot with the middle slot publishes/acquires an entire XRGB8888 frame.
struct video_scanout {
    _Atomic unsigned middle;
    unsigned char pixels[];
};
enum { VIDEO_NEW_FRAME = 4 };
static inline size_t video_mapping_size(unsigned width, unsigned height) {
    return sizeof(struct video_scanout) + 3 * (size_t)width * height * 4;
}
static inline unsigned char *video_slot(struct video_scanout *video, unsigned index, size_t bytes) {
    return video->pixels + index * bytes;
}
static inline unsigned video_publish(struct video_scanout *video, unsigned back) {
    return atomic_exchange_explicit(&video->middle,back | VIDEO_NEW_FRAME,memory_order_acq_rel) & 3;
}
static inline int video_acquire(struct video_scanout *video, unsigned *front) {
    if (!(atomic_load_explicit(&video->middle,memory_order_relaxed) & VIDEO_NEW_FRAME)) return 0;
    unsigned next=atomic_exchange_explicit(&video->middle,*front,memory_order_acq_rel) & 3;
    if (next >= 3) return 0;
    *front=next;
    return 1;
}
#endif
