/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#ifndef DIAMOND_CAMERA_PROBE_H
#define DIAMOND_CAMERA_PROBE_H
#include <stdint.h>
#include <linux/videodev2.h>

/* A codec, metadata node or output-only interface is not a camera. */
static inline int diamond_camera_capture(const struct v4l2_capability *c)
{
    uint32_t caps = (c->capabilities & V4L2_CAP_DEVICE_CAPS) ?
                    c->device_caps : c->capabilities;
    return !!(caps & (V4L2_CAP_VIDEO_CAPTURE | V4L2_CAP_VIDEO_CAPTURE_MPLANE)) &&
           !!(caps & (V4L2_CAP_STREAMING | V4L2_CAP_READWRITE)) &&
           !(caps & (V4L2_CAP_VIDEO_M2M | V4L2_CAP_VIDEO_M2M_MPLANE));
}
#endif
