"""Exercise production notification pixels and input gate without hardware."""
from pathlib import Path
import os
import subprocess
import tempfile
import unittest


SOURCE = r'''
#define _GNU_SOURCE
#include <assert.h>
#include <stdarg.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>
#include <linux/input.h>

static int fixture_ioctl(int fd, unsigned long command, ...);
#define ioctl fixture_ioctl
#include "app-input-proxy.h"
#undef ioctl
#include "notification-overlay.h"

static int fixture_ioctl(int fd, unsigned long command, ...)
{
    (void)fd;
    va_list args;va_start(args,command);void *data=va_arg(args,void *);va_end(args);
    if(_IOC_NR(command)==0x18) {
        memset(data,0,_IOC_SIZE(command));proxy_bit(data,BTN_SOUTH,true);return 0;
    }
    if(_IOC_NR(command)==0x40+ABS_X) {
        struct input_absinfo *axis=data;
        *axis=(struct input_absinfo){.minimum=-1000,.maximum=1000,.flat=40,.value=800};return 0;
    }
    errno=ENOTTY;return -1;
}

static void test_pixels(void)
{
    const unsigned width=7,height=5;const size_t stride=36;
    char destination[180],pixels[24];memset(destination,0x55,sizeof destination);memset(pixels,0x1a,sizeof pixels);
    struct notification_header h={.magic=NOTIFICATION_MAGIC,.version=1,.sequence=17,
        .canvas_width=width,.canvas_height=height,.x=2,.y=1,.width=3,.height=2,.bytes=sizeof pixels};
    assert(notification_copy(destination,sizeof destination,stride,width,height,&h,pixels,sizeof pixels));
    for(unsigned y=0;y<height;y++)for(unsigned x=0;x<stride;x++) {
        bool changed=y>=1&&y<3&&x>=8&&x<20;
        assert((unsigned char)destination[y*stride+x]==(changed?0x1a:0x55));
    }
    assert(!notification_copy(destination,sizeof destination-1,stride,width,height,&h,pixels,sizeof pixels));
    assert(!notification_copy(destination,sizeof destination,width*4-1,width,height,&h,pixels,sizeof pixels));
    assert(!notification_valid(&h,width,height,sizeof h+sizeof pixels-1));
    h.x=UINT32_MAX;assert(!notification_valid(&h,width,height,sizeof h+sizeof pixels));
    h.x=2;h.width=UINT32_MAX;assert(!notification_valid(&h,width,height,sizeof h+sizeof pixels));
    h=(struct notification_header){.magic=NOTIFICATION_MAGIC,.version=1,.canvas_width=width,.canvas_height=height};
    assert(notification_valid(&h,width,height,sizeof h));
    h.bytes=4;assert(!notification_valid(&h,width,height,sizeof h+4));
    h.bytes=0;h.canvas_width=width+1;assert(!notification_valid(&h,width,height,sizeof h));
}

static void test_controls(void)
{
    int pipefd[2];assert(pipe(pipefd)==0);
    struct app_input_proxy proxy={.fd=pipefd[1]};
    proxy_bit(proxy.keys,BTN_SOUTH,true);proxy_bit(proxy.keys,BTN_EAST,true);proxy_bit(proxy.axes,ABS_X,true);
    proxy.ranges[ABS_X]=(struct input_absinfo){.minimum=-1000,.maximum=1000,.flat=40};
    proxy_capture(&proxy,-1);
    struct input_event released[4];assert(read(pipefd[0],released,sizeof released)==sizeof released);
    assert(released[0].type==EV_KEY&&released[0].code==BTN_SOUTH&&!released[0].value);
    assert(released[1].type==EV_KEY&&released[1].code==BTN_EAST&&!released[1].value);
    assert(released[2].type==EV_ABS&&released[2].code==ABS_X&&!released[2].value);
    assert(released[3].type==EV_SYN&&released[3].code==SYN_REPORT);
    struct input_event key={.type=EV_KEY,.code=BTN_SOUTH,.value=1};
    assert(!proxy_event_allowed(&proxy,&key,true)); // captured press
    assert(!proxy_event_allowed(&proxy,&key,false)); // held across close
    key.value=0;assert(!proxy_event_allowed(&proxy,&key,false)); // release belongs to alert
    key.value=1;assert(proxy_event_allowed(&proxy,&key,false)); // fresh game press
    key.value=0;assert(proxy_event_allowed(&proxy,&key,false));
    key.code=KEY_VOLUMEUP;assert(!proxy_event_allowed(&proxy,&key,false));
    struct input_event axis={.type=EV_ABS,.code=ABS_X,.value=900};
    assert(!proxy_event_allowed(&proxy,&axis,true));
    assert(!proxy_event_allowed(&proxy,&axis,false));
    axis.value=0;assert(!proxy_event_allowed(&proxy,&axis,false));
    axis.value=300;assert(proxy_event_allowed(&proxy,&axis,false));
    struct input_absinfo unsigned_axis={.minimum=0,.maximum=255};
    assert(proxy_neutral(&unsigned_axis,ABS_Z,true)==0); // trigger with RX/RY right stick
    assert(proxy_neutral(&unsigned_axis,ABS_Z,false)==127); // Sony-style right stick
    close(pipefd[0]);close(pipefd[1]);
}
int main(void)
{
    (void)proxy_open;(void)proxy_close;(void)app_gamepad;
    test_pixels();test_controls();puts("pixel bounds, pitch, neutralization, button and axis quarantine passed");return 0;
}
'''


class Notifications(unittest.TestCase):
    def test_stream_player_one(self):
        source = Path(__file__).with_name("stream_player.c")
        with tempfile.TemporaryDirectory(prefix="diamond-player-") as directory:
            binary = Path(directory) / "player"
            subprocess.run([os.environ.get("CC", "cc"), "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
                            str(source), "-o", str(binary)], check=True)
            subprocess.run([str(binary)], check=True, timeout=5)

    def test_production_pixel_protocol_and_input_gate(self):
        tools = Path(__file__).resolve().parents[1] / "tools"
        with tempfile.TemporaryDirectory(prefix="diamond-notifications-") as directory:
            source = Path(directory) / "fixture.c"
            binary = Path(directory) / "fixture"
            source.write_text(SOURCE)
            subprocess.run([os.environ.get("CC", "cc"), "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
                            "-I", str(tools), str(source), "-o", str(binary)], check=True)
            subprocess.run([str(binary)], check=True)


if __name__ == "__main__":
    unittest.main()
