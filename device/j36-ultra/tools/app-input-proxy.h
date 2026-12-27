/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#ifndef DIAMOND_APP_INPUT_PROXY_H
#define DIAMOND_APP_INPUT_PROXY_H
#include <dirent.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/sysmacros.h>
#include <linux/uinput.h>
#include "app-gamepads.h"

/* A managed game sees this virtual controller, never the host evdev cdev.
 * This lets a notification neutralize held controls before swallowing input.
 * Controls used by the overlay remain quarantined until physically released. */
struct app_input_proxy {
    int fd;
    unsigned long keys[INPUT_WORDS(KEY_CNT)], axes[INPUT_WORDS(ABS_CNT)];
    unsigned long quarantine[INPUT_WORDS(KEY_CNT)];
    struct input_absinfo ranges[ABS_CNT];
    bool axis_quarantine[ABS_CNT];
    bool separate_right_stick;
    /* Source state for the built-in pad and Stream, before combining them. */
    unsigned long down[INPUT_WORDS(KEY_CNT)];
    int position[ABS_CNT];
};
static void proxy_bit(unsigned long *bits,unsigned code,bool value)
{
    unsigned long mask=1ul<<(code%INPUT_WORD_BITS);
    if(value) bits[code/INPUT_WORD_BITS]|=mask;else bits[code/INPUT_WORD_BITS]&=~mask;
}
static int proxy_neutral(const struct input_absinfo *axis,unsigned code,bool separate_right_stick)
{
    if(code==ABS_HAT0X||code==ABS_HAT0Y||code==ABS_HAT1X||code==ABS_HAT1Y)
        return 0;
    /* Single-ended trigger axes rest at their lower endpoint. */
    if((code==ABS_BRAKE||code==ABS_GAS||((code==ABS_Z||code==ABS_RZ)&&separate_right_stick))&&axis->minimum>=0)
        return axis->minimum;
    return (int)(((int64_t)axis->minimum+axis->maximum)/2);
}
static bool proxy_centered(const struct input_absinfo *axis,unsigned code,int value,bool separate_right_stick)
{
    int64_t span=(int64_t)axis->maximum-axis->minimum;
    int64_t dead=axis->flat>0?axis->flat:span/12;
    if(code>=ABS_HAT0X&&code<=ABS_HAT3Y)dead=0;
    int64_t distance=(int64_t)value-proxy_neutral(axis,code,separate_right_stick);
    return distance>=-dead&&distance<=dead;
}
static bool proxy_event_allowed(struct app_input_proxy *proxy,const struct input_event *event,bool captured)
{
    if(event->type==EV_KEY&&event->code<KEY_CNT&&input_bit(proxy->keys,event->code)) {
        if(captured){proxy_bit(proxy->quarantine,event->code,event->value!=0);return false;}
        if(input_bit(proxy->quarantine,event->code)) {
            if(!event->value)proxy_bit(proxy->quarantine,event->code,false);
            return false;
        }
        return true;
    }
    if(event->type==EV_ABS&&event->code<ABS_CNT&&input_bit(proxy->axes,event->code)) {
        bool neutral=proxy_centered(&proxy->ranges[event->code],event->code,event->value,proxy->separate_right_stick);
        if(captured){proxy->axis_quarantine[event->code]=!neutral;return false;}
        if(proxy->axis_quarantine[event->code]){if(neutral)proxy->axis_quarantine[event->code]=false;return false;}
        return true;
    }
    return event->type==EV_SYN&&event->code==SYN_REPORT&&!captured;
}
static bool proxy_write(struct app_input_proxy *proxy,unsigned short type,unsigned short code,int value)
{
    struct input_event event={.type=type,.code=code,.value=value};
    ssize_t written;do{written=write(proxy->fd,&event,sizeof event);}while(written<0&&errno==EINTR);
    return written==(ssize_t)sizeof event;
}
static void proxy_capture(struct app_input_proxy *proxy,int host)
{
    memset(proxy->down,0,sizeof proxy->down);
    memset(proxy->position,0,sizeof proxy->position);
    unsigned long held[INPUT_WORDS(KEY_CNT)]={0};
    (void)ioctl(host,EVIOCGKEY(sizeof held),held);
    for(unsigned code=0;code<KEY_CNT;code++)if(input_bit(proxy->keys,code)) {
        proxy_bit(proxy->quarantine,code,input_bit(held,code));
        if(proxy->fd>=0)(void)proxy_write(proxy,EV_KEY,code,0);
    }
    for(unsigned code=0;code<ABS_CNT;code++)if(input_bit(proxy->axes,code)) {
        struct input_absinfo current=proxy->ranges[code];
        (void)ioctl(host,EVIOCGABS(code),&current);
        proxy->axis_quarantine[code]=!proxy_centered(&proxy->ranges[code],code,current.value,proxy->separate_right_stick);
        if(proxy->fd>=0)(void)proxy_write(proxy,EV_ABS,code,proxy_neutral(&proxy->ranges[code],code,proxy->separate_right_stick));
    }
    if(proxy->fd>=0)(void)proxy_write(proxy,EV_SYN,SYN_REPORT,0);
}
static int proxy_open(struct app_input_proxy *proxy,int host,int host_devices,int virtual_devices,int private_input,const char *name)
{
    memset(proxy,0,sizeof *proxy);proxy->fd=-1;
    int fd=openat(host_devices,"uinput",O_RDWR|O_NONBLOCK|O_CLOEXEC|O_NOFOLLOW);
    if(fd<0)return -1;
    struct uinput_setup setup={0};
    if(ioctl(host,EVIOCGID,&setup.id)<0||
       ioctl(host,EVIOCGBIT(EV_KEY,sizeof proxy->keys),proxy->keys)<0||
       ioctl(host,EVIOCGBIT(EV_ABS,sizeof proxy->axes),proxy->axes)<0)goto failed;
    setup.id.bustype=BUS_VIRTUAL;
    proxy->separate_right_stick=input_bit(proxy->axes,ABS_RX)&&input_bit(proxy->axes,ABS_RY);
    snprintf(setup.name,sizeof setup.name,"Diamond managed controller");
    if(ioctl(fd,UI_SET_EVBIT,EV_KEY)<0||ioctl(fd,UI_SET_EVBIT,EV_ABS)<0)goto failed;
    for(unsigned code=0;code<KEY_CNT;code++)if(input_bit(proxy->keys,code)&&ioctl(fd,UI_SET_KEYBIT,code)<0)goto failed;
    for(unsigned code=0;code<ABS_CNT;code++)if(input_bit(proxy->axes,code)) {
        struct uinput_abs_setup axis={.code=code};
        if(ioctl(host,EVIOCGABS(code),&axis.absinfo)<0||ioctl(fd,UI_SET_ABSBIT,code)<0)goto failed;
        proxy->ranges[code]=axis.absinfo;axis.absinfo.value=proxy_neutral(&axis.absinfo,code,proxy->separate_right_stick);
        if(ioctl(fd,UI_ABS_SETUP,&axis)<0)goto failed;
    }
    if(ioctl(fd,UI_DEV_SETUP,&setup)<0||ioctl(fd,UI_DEV_CREATE)<0)goto failed;
    char sysname[80]={0},path[512];
    if(ioctl(fd,UI_GET_SYSNAME(sizeof sysname),sysname)<0||strncmp(sysname,"input",5)||
       strspn(sysname+5,"0123456789")!=strlen(sysname+5))goto destroy;
    /* Use the supervisor's pinned sysfs directory. Some guests (including
     * launchers without a DRM node) have no sysfs mount of their own. */
    snprintf(path,sizeof path,"input/%s",sysname);
    int sysdir=openat(virtual_devices,path,O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC);
    if(sysdir<0)goto destroy;
    DIR *directory=fdopendir(sysdir);if(!directory){close(sysdir);goto destroy;}
    dev_t device=0;struct dirent *entry;
    while((entry=readdir(directory))) {
        if(strncmp(entry->d_name,"event",5)||!entry->d_name[5]||strspn(entry->d_name+5,"0123456789")!=strlen(entry->d_name+5))continue;
        snprintf(path,sizeof path,"%s/dev",entry->d_name);
        int info=openat(sysdir,path,O_RDONLY|O_NOFOLLOW|O_CLOEXEC);
        if(info<0)continue;
        FILE *dev=fdopen(info,"r");if(!dev){close(info);continue;}
        unsigned major_number,minor_number;
        if(fscanf(dev,"%u:%u",&major_number,&minor_number)==2)device=makedev(major_number,minor_number);
        fclose(dev);if(device)break;
    }
    closedir(directory);if(!device){errno=ENODEV;goto destroy;}
    if(mknodat(private_input,name,S_IFCHR|0400,device)<0)goto destroy;
    int node=openat(private_input,name,O_RDONLY|O_NONBLOCK|O_NOFOLLOW|O_CLOEXEC);
    if(node<0||fchown(node,0,65534)<0||fchmod(node,0660)<0){if(node>=0)close(node);unlinkat(private_input,name,0);goto destroy;}
    close(node);proxy->fd=fd;proxy_capture(proxy,host);return 0;
destroy:
    (void)ioctl(fd,UI_DEV_DESTROY);
failed:
    {int error=errno;close(fd);errno=error;return -1;}
}
static void proxy_close(struct app_input_proxy *proxy)
{
    if(proxy->fd>=0){(void)ioctl(proxy->fd,UI_DEV_DESTROY);close(proxy->fd);proxy->fd=-1;}
}
#endif
