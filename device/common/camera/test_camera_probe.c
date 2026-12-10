/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#include <assert.h>
#include <time.h>
#include "camera_probe.h"
int main(void) {
    struct v4l2_capability c={0};
    c.capabilities=V4L2_CAP_VIDEO_CAPTURE|V4L2_CAP_STREAMING;
    assert(diamond_camera_capture(&c));
    c.capabilities=V4L2_CAP_VIDEO_CAPTURE_MPLANE|V4L2_CAP_READWRITE;
    assert(diamond_camera_capture(&c));
    c.capabilities=V4L2_CAP_VIDEO_OUTPUT|V4L2_CAP_STREAMING;
    assert(!diamond_camera_capture(&c));
    c.capabilities=V4L2_CAP_DEVICE_CAPS|V4L2_CAP_VIDEO_CAPTURE|V4L2_CAP_STREAMING;
    c.device_caps=V4L2_CAP_META_CAPTURE|V4L2_CAP_STREAMING;
    assert(!diamond_camera_capture(&c));
    c.device_caps=V4L2_CAP_VIDEO_CAPTURE|V4L2_CAP_STREAMING|V4L2_CAP_VIDEO_M2M;
    assert(!diamond_camera_capture(&c));
    c.device_caps=V4L2_CAP_VIDEO_CAPTURE|V4L2_CAP_STREAMING;
    assert(diamond_camera_capture(&c));
    c.device_caps=V4L2_CAP_VIDEO_CAPTURE;
    assert(!diamond_camera_capture(&c));
    return 0;
}
