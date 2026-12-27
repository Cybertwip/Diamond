/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
/* Run on Linux. Exercise PAD1 -> evdev -> managed player one -> GIP.
 * Pipes stand in for the two kernel devices. No root or controller needed. */
#define _GNU_SOURCE
#include <assert.h>
#include <stdlib.h>
#include "../tools/app-input-proxy.h"
#include "../tools/stream-pad.h"
#include "../tools/gamepad-managed-gip.h"

struct InputDevice {
    struct app_input_proxy proxy;
    int fd;
    bool primary, stream;
};
#include "../tools/app-player.h"

static struct InputDevice pads[2];
static struct j36_gip_input game;
static struct stream_pad remote;
static int wire[2], guest[2];
static uint8_t report[J36_GIP_REPORT_SIZE];

static void receive(void)
{
    assert(j36_gip_read(guest[0],&game,report)==J36_GIP_REPORT_SIZE);
    assert(report[0]==0x20 && report[3]==14);
}

static void local(unsigned type,unsigned code,int value)
{
    struct input_event event={.type=type,.code=code,.value=value};
    player_event(pads,2,0,&event,false);
    event=(struct input_event){.type=EV_SYN,.code=SYN_REPORT};
    player_event(pads,2,0,&event,false);
    receive();
}

static void stream(const uint8_t state[8],bool captured)
{
    assert(!stream_pad_apply(&remote,state));
    struct input_event event;
    do{
        assert(read(wire[0],&event,sizeof event)==sizeof event);
        player_event(pads,2,1,&event,captured);
    }while(event.type!=EV_SYN);
    if(captured)assert(!j36_gip_read(guest[0],&game,report));
    else receive();
}

int main(void)
{
    assert(!pipe2(wire,O_NONBLOCK) && !pipe2(guest,O_NONBLOCK));
    remote.fd=wire[1];
    pads[0].proxy.fd=guest[1];
    pads[0].primary=true;
    pads[1].proxy.fd=-1;
    pads[1].stream=true;
    for(int i=0;i<2;i++){
        struct app_input_proxy *p=&pads[i].proxy;
        for(int b=0;b<17;b++)proxy_bit(p->keys,stream_keys[b],true);
        for(int a=0;a<4;a++){
            int range=i?127:4096;
            proxy_bit(p->axes,stream_axes[a],true);
            p->ranges[stream_axes[a]]=(struct input_absinfo){.minimum=-range,.maximum=range};
            if(!i)game.ranges[a]=p->ranges[stream_axes[a]];
        }
    }
    const uint8_t zero[8]={0};
    const uint8_t a[8]={0x10};
    const uint8_t all[8]={0xff,0xff,1,0,129,127,127,129};
    stream(all,false);
    assert(game.state.buttons==0xfffc);
    assert(game.state.triggers[0]==1023 && game.state.triggers[1]==1023);
    assert(game.state.axes[0]==-32768 && game.state.axes[1]==32767);
    assert(game.state.axes[2]==32767 && game.state.axes[3]==-32768);
    stream(zero,false);
    assert(!game.state.buttons && !game.state.triggers[0] && !game.state.axes[2]);

    /* An alert swallows a press and its eventual release. */
    stream(a,true);
    stream(zero,false);
    assert(!game.state.buttons);
    stream(a,false);
    assert(game.state.buttons==0x10);
    local(EV_KEY,BTN_SOUTH,1);
    stream(zero,false);
    assert(game.state.buttons==0x10);
    local(EV_ABS,ABS_X,2048);
    stream(all,false);
    assert(game.state.axes[0]==-32768);
    player_release(pads,2,1);
    receive();
    assert(game.state.buttons==0x10 && game.state.axes[0]==16383);
    assert(!game.state.triggers[0] && !game.state.axes[3]);
    local(EV_KEY,BTN_SOUTH,0);
    assert(!game.state.buttons);

    /* Guide belongs to the dashboard. No management key reaches the guest. */
    struct input_event menu={.type=EV_KEY,.code=BTN_MODE,.value=1};
    player_event(pads,2,1,&menu,false);
    struct input_event output;
    assert(read(guest[0],&output,sizeof output)<0 && errno==EAGAIN);
    (void)player_stream_source;(void)proxy_open;(void)proxy_close;(void)app_gamepad;
    return 0;
}
