/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/input.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/ioctl.h>
#include <time.h>
#include <unistd.h>

static int held(const uint8_t *keys,unsigned code) { return !!(keys[code/8]&(1u<<(code%8))); }
static int axis(int fd,unsigned code,int trigger) {
    struct input_absinfo a;
    if (ioctl(fd, EVIOCGABS(code), &a) || a.maximum<=a.minimum) return 0;
    int64_t offset=(int64_t)a.value-a.minimum, span=(int64_t)a.maximum-a.minimum;
    if (trigger) return offset*2>span;
    int v=offset*254/span-127;
    return v>127?127:v < -127?-127:v>=-18&&v<=18?0:v;
}

// Read only kernel-classified USB/Bluetooth gamepad nodes. Querying state
// also recovers automatically from missed events and SYN_DROPPED.
int stream_pad_sample(uint8_t *report,char *name,size_t capacity) {
    static int fd=-1;
    static struct timespec next;
    uint8_t keys[(KEY_CNT+7)/8]={0};
    if (fd<0) {
        struct timespec now;
        clock_gettime(CLOCK_MONOTONIC,&now);
        if (now.tv_sec<next.tv_sec || (now.tv_sec==next.tv_sec && now.tv_nsec<next.tv_nsec)) return 0;
        next=now; ++next.tv_sec;
        for (unsigned i=0;i<128;++i) {
            char path[64];
            snprintf(path,sizeof path,"/dev/input/event%u",i);
            int test=open(path,O_RDONLY|O_NONBLOCK|O_CLOEXEC|O_NOFOLLOW);
            if (test<0) continue;
            struct input_id id;
            struct input_absinfo range;
            if (!ioctl(test,EVIOCGID,&id) && (id.bustype==BUS_USB || id.bustype==BUS_BLUETOOTH) &&
                ioctl(test,EVIOCGBIT(EV_KEY,sizeof keys),keys)>0 && held(keys,BTN_SOUTH) &&
                held(keys,BTN_EAST) && !held(keys,KEY_A) && !held(keys,BTN_TOUCH) &&
                (!ioctl(test,EVIOCGABS(ABS_X),&range) || held(keys,BTN_DPAD_UP) ||
                 !ioctl(test,EVIOCGABS(ABS_HAT0X),&range))) {fd=test;break;}
            close(test);
        }
        if (fd<0) return 0;
    }
    if (ioctl(fd,EVIOCGKEY(sizeof keys),keys)<0) { close(fd);fd=-1;return 0; }
    if (ioctl(fd,EVIOCGNAME(capacity),name)<0) snprintf(name,capacity,"Gamepad");
    unsigned buttons[]={BTN_DPAD_UP,BTN_DPAD_DOWN,BTN_DPAD_LEFT,BTN_DPAD_RIGHT,
        BTN_SOUTH,BTN_EAST,BTN_NORTH,BTN_WEST,BTN_TL,BTN_TR,BTN_TL2,BTN_TR2,
        BTN_SELECT,BTN_START,BTN_MODE,BTN_THUMBL,BTN_THUMBR};
    for (unsigned i=0;i<17;++i)
        if (held(keys,buttons[i])) report[i/8]|=1u<<(i%8);
    int x=axis(fd,ABS_HAT0X,0), y=axis(fd,ABS_HAT0Y,0);
    report[0]|=(y<0)|((y>0)<<1)|((x<0)<<2)|((x>0)<<3);
    struct input_absinfo range;
    int rx=!ioctl(fd,EVIOCGABS(ABS_RX),&range) && !ioctl(fd,EVIOCGABS(ABS_RY),&range);
    report[1]|=(axis(fd,rx?ABS_Z:ABS_BRAKE,1)<<2)|(axis(fd,rx?ABS_RZ:ABS_GAS,1)<<3);
    report[4]=axis(fd,ABS_X,0); report[5]=axis(fd,ABS_Y,0);
    report[6]=axis(fd,rx?ABS_RX:ABS_Z,0); report[7]=axis(fd,rx?ABS_RY:ABS_RZ,0);
    return 1;
}

// Resolve the stable ALSA runtime ABI at playback time. A missing sound
// service must never prevent launching a headless video viewer.
struct sound {
    void *lib,*pcm;
    long (*writei)(void*,const void*,unsigned long);
    int (*recover)(void*,int,int);
    int (*close)(void*);
    int (*drop)(void*);
};
#include <stdlib.h>
void stream_sound_close(struct sound *s) {
    if (s->pcm) { s->drop(s->pcm); s->close(s->pcm); }
    if (s->lib) dlclose(s->lib);
    free(s);
}

struct sound *stream_sound_open(void) {
    struct sound *s=calloc(1,sizeof *s);
    if (!s) return NULL;
    s->lib=dlopen("libasound.so.2",RTLD_NOW|RTLD_LOCAL);
    if (!s->lib) { free(s);return NULL; }
    int (*open_pcm)(void**,const char*,int,int)=dlsym(s->lib,"snd_pcm_open");
    int (*params)(void*,int,int,unsigned,unsigned,int,unsigned)=dlsym(s->lib,"snd_pcm_set_params");
    s->writei=dlsym(s->lib,"snd_pcm_writei");
    s->recover=dlsym(s->lib,"snd_pcm_recover");
    s->close=dlsym(s->lib,"snd_pcm_close");
    s->drop=dlsym(s->lib,"snd_pcm_drop");
    if (!open_pcm || !params || !s->writei || !s->recover || !s->drop || !s->close ||
        open_pcm(&s->pcm,"default",0,0)<0 || params(s->pcm,2,3,2,48000,1,40000)<0) {
        stream_sound_close(s);return NULL;
    }
    return s;
}
int stream_sound_write(struct sound *s,const int16_t *pcm,unsigned long frames) {
    while (frames) {
        long n=s->writei(s->pcm,pcm,frames);
        if (n<0 && s->recover(s->pcm,n,1)>=0) n=s->writei(s->pcm,pcm,frames);
        if (n<=0) return -1;
        frames-=n;pcm+=n*2;
    }
    return 0;
}
