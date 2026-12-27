/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#ifndef DIAMOND_APP_PLAYER_H
#define DIAMOND_APP_PLAYER_H

/* Stream shares the built-in controller. Keep its evdev identity and file
 * stable even for games which only open player one once at launch. USB pads
 * physically connected to the handheld still have independent proxies. */
static bool player_stream_source(struct app_input_proxy *source,int fd)
{
    if(ioctl(fd,EVIOCGBIT(EV_KEY,sizeof source->keys),source->keys)<0 ||
       ioctl(fd,EVIOCGBIT(EV_ABS,sizeof source->axes),source->axes)<0)return false;
    for(unsigned code=0;code<ABS_CNT;code++)if(input_bit(source->axes,code)){
        if(ioctl(fd,EVIOCGABS(code),&source->ranges[code])<0 ||
           source->ranges[code].minimum!=-127 || source->ranges[code].maximum!=127)return false;
    }
    return true;
}

static void player_write(struct InputDevice *inputs,unsigned count,unsigned index,
                         unsigned type,unsigned code,int value)
{
    struct InputDevice *source=&inputs[index];
    struct app_input_proxy *target=NULL;
    for(unsigned i=0;i<count;i++)if(inputs[i].primary){
        target=&inputs[i].proxy;
        break;
    }
    if(!target)return;
    if(type==EV_KEY){
        /* Menu is owned by the Dashboard, even while a game is running. */
        if(code>=KEY_CNT || code==BTN_MODE || !input_bit(target->keys,code) || value==2)return;
        proxy_bit(source->proxy.down,code,value!=0);
        for(unsigned i=0;i<count;i++)if(inputs[i].primary || inputs[i].stream)
            value|=input_bit(inputs[i].proxy.down,code);
    }else if(type==EV_ABS){
        if(code!=ABS_X && code!=ABS_Y && code!=ABS_RX && code!=ABS_RY)return;
        if(!input_bit(target->axes,code))return;
        /* Both sources are signed and centered at zero. Convert PAD1 to the
         * physical J36 range before choosing the stronger input per axis. */
        if(source->stream){
            int span=target->ranges[code].maximum;
            value=(int)((int64_t)value*span/127);
        }
        source->proxy.position[code]=value;
        for(unsigned i=0;i<count;i++)if(inputs[i].primary || inputs[i].stream){
            int other=inputs[i].proxy.position[code];
            if(abs(other)>abs(value))value=other;
        }
    }else if(type!=EV_SYN || code!=SYN_REPORT)return;
    (void)proxy_write(target,type,code,value);
}

/* A USB disconnect can destroy the input node before evdev delivers its
 * release report. Release only that source, preserving local holds. */
static void player_release(struct InputDevice *inputs,unsigned count,unsigned index)
{
    struct app_input_proxy *source=&inputs[index].proxy;
    for(unsigned code=0;code<KEY_CNT;code++)if(input_bit(source->down,code))
        player_write(inputs,count,index,EV_KEY,code,0);
    for(unsigned code=0;code<ABS_CNT;code++)if(source->position[code])
        player_write(inputs,count,index,EV_ABS,code,0);
    player_write(inputs,count,index,EV_SYN,SYN_REPORT,0);
}

static void player_event(struct InputDevice *inputs,unsigned count,unsigned index,
                         const struct input_event *event,bool captured)
{
    struct InputDevice *input=&inputs[index];
    struct app_input_proxy *proxy=&input->proxy;
    if(event->type==EV_SYN && event->code==SYN_DROPPED){
        if(input->stream || input->primary)player_release(inputs,count,index);
        /* A source reset must not neutralize the other player's held keys. */
        int fd=proxy->fd;
        if(input->primary)proxy->fd=-1;
        proxy_capture(proxy,input->fd);
        proxy->fd=fd;
        return;
    }
    if(!proxy_event_allowed(proxy,event,captured))return;
    if(input->primary || input->stream)
        player_write(inputs,count,index,event->type,event->code,event->value);
    else (void)proxy_write(proxy,event->type,event->code,event->value);
}
#endif
