/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#ifndef DIAMOND_GAMEPAD_MANAGED_GIP_H
#define DIAMOND_GAMEPAD_MANAGED_GIP_H

#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <unistd.h>
#include "gamepad-evdev.h"

/* The game has access only to app-runner's filtered uinput devices. The
 * virtual bus keeps the original J36 vendor, product and version. Never
 * convert other managed pads, host input nodes or system keys to this GIP ID. */
#define J36_MANAGED_PAD_NAME "Diamond managed controller"
#define J36_MANAGED_PAD_GUID "06000000542400000065000001000000"
#define J36_GIP_VENDOR 0x1209
#define J36_GIP_PRODUCT 0x0001
#define J36_GIP_REPORT_SIZE 18

struct j36_gip_input {
    struct pad_state state;
    struct input_absinfo ranges[4];
    uint8_t sequence;
    bool dropped;
};

static inline bool j36_managed_pad(const struct input_id *id, const char *name) {
    return id->bustype == BUS_VIRTUAL && id->vendor == 0x2454 &&
           id->product == 0x6500 && id->version == 1 && !strcmp(name,J36_MANAGED_PAD_NAME);
}

/* The caller owns the nonblocking descriptor. Publish the initial state even
 * when the pad is idle, so discovery never depends on a first button press. */
static inline int j36_gip_open(struct j36_gip_input *input, uint8_t report[J36_GIP_REPORT_SIZE]) {
    DIR *dir = opendir("/dev/input");
    if (!dir) return -1;
    int fd = -1;
    struct dirent *entry;
    while ((entry = readdir(dir))) {
        const char *node = entry->d_name;
        if (strncmp(node,"event",5) || !node[5] || node[5 + strspn(node+5,"0123456789")]) continue;
        fd = openat(dirfd(dir),node,O_RDONLY|O_NONBLOCK|O_NOFOLLOW|O_CLOEXEC);
        if (fd < 0) continue;
        struct input_id id;
        char name[128] = {0};
        if (ioctl(fd,EVIOCGID,&id) == 0 && ioctl(fd,EVIOCGNAME(sizeof name - 1),name) >= 0 &&
            j36_managed_pad(&id,name) && !pad_sample(fd,&input->state,input->ranges)) {
            input->dropped = false;
            input->sequence = 0;
            gip_report(&input->state,input->sequence++,report);
            break;
        }
        close(fd);
        fd = -1;
    }
    closedir(dir);
    return fd;
}

/* One complete 0x20 GIP packet per evdev frame. Retain partial frames across
 * reads. On overrun discard the incomplete frame and sample the managed pad
 * again at the next boundary, including any releases during capture. */
static inline int j36_gip_read(int fd, struct j36_gip_input *input, uint8_t report[J36_GIP_REPORT_SIZE]) {
    for (;;) {
        struct input_event event;
        ssize_t n = read(fd,&event,sizeof event);
        if (n < 0 && errno == EINTR) continue;
        if (n < 0 && errno == EAGAIN) return 0;
        if (n != sizeof event) return -1;
        if (event.type == EV_SYN && event.code == SYN_DROPPED) input->dropped = true;
        else if (event.type == EV_SYN && event.code == SYN_REPORT) {
            if (input->dropped && pad_sample(fd,&input->state,input->ranges)) return -1;
            input->dropped = false;
            gip_report(&input->state,input->sequence++,report);
            return J36_GIP_REPORT_SIZE;
        } else if (!input->dropped) pad_apply_event(&input->state,&event,input->ranges);
    }
}
#endif
