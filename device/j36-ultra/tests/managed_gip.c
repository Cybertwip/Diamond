/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
/* Linux: cc -std=c11 -Wall -Wextra -Werror managed_gip.c -o /tmp/managed-gip && /tmp/managed-gip */
#define _GNU_SOURCE
#include <assert.h>
#include <linux/input.h>
#include <string.h>
#include <sys/ioctl.h>

/* Model an overrun that lost all releases except Select. */
static int snapshot(int fd, unsigned long request, void *out) {
    (void)fd;
    if (request == EVIOCGKEY((KEY_CNT+7)/8)) {
        memset(out,0,_IOC_SIZE(request));
        ((unsigned char *)out)[BTN_SELECT/8] = 1u << (BTN_SELECT%8);
        return 0;
    }
    assert(request == EVIOCGABS(ABS_X) || request == EVIOCGABS(ABS_Y) ||
           request == EVIOCGABS(ABS_RX) || request == EVIOCGABS(ABS_RY));
    *(struct input_absinfo *)out = (struct input_absinfo){.minimum=-4096,.maximum=4096};
    return 0;
}
#define ioctl snapshot
#include "../tools/gamepad-managed-gip.h"
#undef ioctl

static void send_event(int fd, unsigned short type, unsigned short code, int value) {
    struct input_event e = {.type=type,.code=code,.value=value};
    assert(write(fd,&e,sizeof e) == sizeof e);
}

int main(void) {
    struct input_id id = {BUS_VIRTUAL,0x2454,0x6500,1};
    assert(j36_managed_pad(&id,"Diamond managed controller"));
    assert(!j36_managed_pad(&id,"J36 Ultra built-in gamepad"));
    id.bustype = BUS_HOST;
    assert(!j36_managed_pad(&id,J36_MANAGED_PAD_NAME));
    id.bustype = BUS_VIRTUAL;
    id.product++;
    assert(!j36_managed_pad(&id,J36_MANAGED_PAD_NAME));

    int fds[2];
    assert(pipe2(fds,O_NONBLOCK) == 0);
    struct j36_gip_input pad = {.sequence=255};
    for (int i=0; i<4; ++i) pad.ranges[i] = (struct input_absinfo){.minimum=-4096,.maximum=4096};
    const unsigned keys[] = {
        BTN_START,BTN_SELECT,BTN_A,BTN_B,BTN_X,BTN_Y,BTN_DPAD_UP,BTN_DPAD_DOWN,
        BTN_DPAD_LEFT,BTN_DPAD_RIGHT,BTN_TL,BTN_TR,BTN_THUMBL,BTN_THUMBR
    };
    uint8_t report[18];
    for (unsigned i=0; i<sizeof keys/sizeof keys[0]; ++i) {
        send_event(fds[1],EV_KEY,keys[i],1);
        assert(!j36_gip_read(fds[0],&pad,report)); /* no torn reports */
        send_event(fds[1],EV_SYN,SYN_REPORT,0);
        send_event(fds[1],EV_KEY,keys[i],0);
        send_event(fds[1],EV_SYN,SYN_REPORT,0);
        assert(j36_gip_read(fds[0],&pad,report) == 18);
        assert(report[0] == 0x20 && !report[1] && report[2] == (uint8_t)(255+2*i) && report[3] == 14);
        assert((unsigned)(report[4] | report[5]<<8) == (1u << (i+2)));
        assert(j36_gip_read(fds[0],&pad,report) == 18);
        assert(report[2] == 2*i && !report[4] && !report[5]);
    }
    send_event(fds[1],EV_KEY,KEY_MENU,1);
    send_event(fds[1],EV_KEY,BTN_TL2,1);
    send_event(fds[1],EV_KEY,BTN_TR2,1);
    send_event(fds[1],EV_ABS,ABS_X,-4096);
    send_event(fds[1],EV_ABS,ABS_Y,-4096);
    send_event(fds[1],EV_ABS,ABS_RX,4096);
    send_event(fds[1],EV_ABS,ABS_RY,4096);
    send_event(fds[1],EV_SYN,SYN_REPORT,0);
    assert(j36_gip_read(fds[0],&pad,report) == 18);
    const uint8_t payload[] = {0,0,255,3,255,3,0,128,255,127,255,127,1,128};
    assert(!memcmp(report+4,payload,sizeof payload));

    send_event(fds[1],EV_SYN,SYN_DROPPED,0);
    send_event(fds[1],EV_KEY,BTN_A,1);
    send_event(fds[1],EV_SYN,SYN_REPORT,0);
    assert(j36_gip_read(fds[0],&pad,report) == 18);
    assert(report[4] == 8);
    for (int i=5; i<18; ++i) assert(!report[i]);
    close(fds[1]);
    assert(j36_gip_read(fds[0],&pad,report) < 0);
    close(fds[0]);
    return 0;
}
