/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#ifndef DIAMOND_STREAM_PAD_H
#define DIAMOND_STREAM_PAD_H
#include <stdint.h>
#include <string.h>
#include <unistd.h>
#ifdef __linux__
#include <fcntl.h>
#include <linux/uinput.h>
#include <sys/ioctl.h>
#endif

/* PAD1 is one complete state per authenticated frame request. There is no
 * arbitrary key, command or evdev passthrough. A session owns its controller. */
struct stream_pad { int fd; uint8_t state[8]; };
static inline int stream_pad_valid(const uint8_t *s) {
    return s[2] <= 1 && !s[3] && !memchr(s+4, 128, 4);
}
static inline int stream_pad_decode(const char *hex, uint8_t *state) {
    if (strlen(hex)!=16) return -1;
    for (int i=0; i<16; ++i) {
        unsigned c=(unsigned char)hex[i];
        if (c>='0' && c<='9') c-='0';
        else if ((c|32u)>='a' && (c|32u)<='f') c=(c|32u)-'a'+10;
        else return -1;
        if (i&1) state[i/2]|=c;
        else state[i/2]=c<<4;
    }
    return stream_pad_valid(state) ? 0 : -1;
}
#ifdef __linux__
static const unsigned short stream_keys[17]={
    BTN_DPAD_UP,BTN_DPAD_DOWN,BTN_DPAD_LEFT,BTN_DPAD_RIGHT,
    BTN_SOUTH,BTN_EAST,BTN_NORTH,BTN_WEST,BTN_TL,BTN_TR,BTN_TL2,BTN_TR2,
    BTN_SELECT,BTN_START,BTN_MODE,BTN_THUMBL,BTN_THUMBR
};
static const unsigned short stream_axes[4]={ABS_X,ABS_Y,ABS_RX,ABS_RY};

static inline int stream_pad_open(void) {
    int fd=open("/dev/uinput",O_WRONLY|O_NONBLOCK|O_CLOEXEC|O_NOFOLLOW);
    if (fd<0) return -1;
    /* Present a USB-style pad like the handheld HID output. BUS_VIRTUAL
     * is reserved for app-runner's private, filtered child controllers. */
    struct uinput_setup setup={.id={BUS_USB,0,0,1},.name="Diamond Stream gamepad"};
    if (ioctl(fd,UI_SET_EVBIT,EV_KEY)<0 || ioctl(fd,UI_SET_EVBIT,EV_ABS)<0) goto fail;
    for (int i=0;i<17;++i) if (ioctl(fd,UI_SET_KEYBIT,stream_keys[i])<0) goto fail;
    for (int i=0;i<4;++i) {
        struct uinput_abs_setup a={.code=stream_axes[i],.absinfo={.minimum=-127,.maximum=127,.flat=8}};
        if (ioctl(fd,UI_SET_ABSBIT,a.code)<0 || ioctl(fd,UI_ABS_SETUP,&a)<0) goto fail;
    }
    if (ioctl(fd,UI_DEV_SETUP,&setup)<0 || ioctl(fd,UI_DEV_CREATE)<0) goto fail;
    return fd;
fail:
    close(fd);
    return -1;
}

static inline int stream_pad_apply(struct stream_pad *pad, const uint8_t *state) {
    if (!stream_pad_valid(state)) return -1;
    if (pad->fd<0 && (pad->fd=stream_pad_open())<0) return -1;
    if (!memcmp(state,pad->state,8)) return 0;
    struct input_event events[22];
    unsigned n=0;
    for (int i=0;i<17;++i) {
        unsigned mask=1u<<(i%8);
        if ((state[i/8]^pad->state[i/8])&mask)
            events[n++]=(struct input_event){.type=EV_KEY,.code=stream_keys[i],.value=!!(state[i/8]&mask)};
    }
    for (int i=0;i<4;++i)
        if (state[4+i]!=pad->state[4+i])
            events[n++]=(struct input_event){.type=EV_ABS,.code=stream_axes[i],.value=(int8_t)state[4+i]};
    events[n++]=(struct input_event){.type=EV_SYN,.code=SYN_REPORT};
    ssize_t bytes=n*sizeof(*events);
    if (write(pad->fd,events,bytes)!=bytes) return -1;
    memcpy(pad->state,state,8);
    return 0;
}
#else
static inline int stream_pad_apply(struct stream_pad *pad,const uint8_t *state) {
    (void)pad; (void)state; return -1;
}
#endif
static inline void stream_pad_close(struct stream_pad *pad) {
    if (pad->fd<0) return;
    (void)stream_pad_apply(pad,(const uint8_t[8]){0});
    close(pad->fd);
    pad->fd=-1;
    memset(pad->state,0,8);
}
#endif
