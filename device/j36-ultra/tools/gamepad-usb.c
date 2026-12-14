/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#define _GNU_SOURCE
#include <dirent.h>
#include <endian.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/input.h>
#include <linux/usb/functionfs.h>
#include <poll.h>
#include <pthread.h>
#include <signal.h>
#include <stdatomic.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/ioctl.h>
#include <sys/mount.h>
#include <sys/prctl.h>
#include <sys/stat.h>
#include <sys/vfs.h>
#include <linux/magic.h>
#include <time.h>
#include <unistd.h>
#include "gamepad-reports.h"

#ifndef CONFIGFS_MAGIC
#define CONFIGFS_MAGIC 0x62656570
#endif
#define CONFIG "/sys/kernel/config"
#define ROOT CONFIG "/usb_gadget/diamond-pad"
#ifndef FFS_PARENT
#define FFS_PARENT "/run/j36"
#endif
#define FFS FFS_PARENT "/gip"
#ifndef TOUCH_REPORT_PATH
#define TOUCH_REPORT_PATH "/run/diamond-usb-touch-pad"
#endif
static volatile sig_atomic_t stopping;
static void stop(int sig) { (void)sig; stopping=1; }
static int put(const char *path,const void *buf,size_t len) {
    int fd=open(path,O_WRONLY|O_CLOEXEC);
    if(fd<0)return -1;
    ssize_t n=write(fd,buf,len);int e=errno;close(fd);errno=e;
    return n==(ssize_t)len?0:-1;
}
static int attr(const char *path,const char *s) { return put(path,s,strlen(s)); }
static int directory(const char *p) { return mkdir(p,0755)==0 || errno==EEXIST ? 0:-1; }

static int clean(void) {
    if(chdir(ROOT))return errno==ENOENT?0:-1;
    attr("UDC","\n");
    unlink("os_desc/c.1");
    unlink("configs/c.1/compat");
    unlink("configs/c.1/pad");
    umount(FFS);
    rmdir("configs/c.1"); rmdir("functions/ffs.gip"); rmdir("functions/hid.pad");
    rmdir("strings/0x409");
    if(chdir("/"))return -1;
    return rmdir(ROOT);
}
struct descriptors {
    struct usb_interface_descriptor interface;
    struct usb_endpoint_descriptor_no_audio in,out;
} __attribute__((packed));

static int functionfs(int fd) {
    struct {
        struct usb_functionfs_descs_head_v2 header;
        uint32_t fs,hs,os;
        struct descriptors speed[2];
        struct usb_os_desc_header ms;
        struct usb_ext_compat_desc compat;
    } __attribute__((packed)) d={0};
    d.header.magic=htole32(FUNCTIONFS_DESCRIPTORS_MAGIC_V2);
    d.header.length=htole32(sizeof d);
    d.header.flags=htole32(FUNCTIONFS_HAS_FS_DESC|FUNCTIONFS_HAS_HS_DESC|FUNCTIONFS_HAS_MS_OS_DESC);
    d.fs=d.hs=htole32(3); d.os=htole32(1);
    for(unsigned i=0;i<2;i++){
        struct descriptors *p=&d.speed[i];
        p->interface=(struct usb_interface_descriptor){
            .bLength=USB_DT_INTERFACE_SIZE,.bDescriptorType=USB_DT_INTERFACE,.bNumEndpoints=2,
            .bInterfaceClass=USB_CLASS_VENDOR_SPEC,.bInterfaceSubClass=0x47,.bInterfaceProtocol=0xd0};
        p->in=(struct usb_endpoint_descriptor_no_audio){
            .bLength=USB_DT_ENDPOINT_SIZE,.bDescriptorType=USB_DT_ENDPOINT,
            .bEndpointAddress=USB_DIR_IN|1,.bmAttributes=USB_ENDPOINT_XFER_INT,
            .wMaxPacketSize=htole16(64),.bInterval=i?6:4};
        p->out=p->in;p->out.bEndpointAddress=2;
    }
    d.ms.dwLength=htole32(sizeof d.ms+sizeof d.compat);
    d.ms.bcdVersion=htole16(0x0100);d.ms.wIndex=htole16(4);d.ms.bCount=1;
    d.compat.Reserved1=1;memcpy(d.compat.CompatibleID,"WINUSB",6);
    if(write(fd,&d,sizeof d)!=(ssize_t)sizeof d)return -1;
    struct usb_functionfs_strings_head strings={htole32(FUNCTIONFS_STRINGS_MAGIC),htole32(sizeof strings),0,0};
    return write(fd,&strings,sizeof strings)==sizeof strings?0:-1;
}

static int builtin(void) {
    DIR *dir=opendir("/dev/input");if(!dir)return -1;
    struct dirent *e;int fd=-1;
    while((e=readdir(dir))){
        if(strncmp(e->d_name,"event",5))continue;
        fd=openat(dirfd(dir),e->d_name,O_RDONLY|O_NONBLOCK|O_CLOEXEC);
        struct input_id id;
        if(fd>=0 && !ioctl(fd,EVIOCGID,&id) && id.bustype==BUS_HOST && id.vendor==0x2454 && id.product==0x6500)break;
        if(fd>=0)close(fd);
        fd=-1;
    }
    closedir(dir);return fd;
}
static bool held(const uint8_t *keys,unsigned code) { return keys[code/8]&(1u<<(code%8)); }
static const unsigned buttons[] = {
    BTN_START, BTN_SELECT, BTN_SOUTH, BTN_EAST, BTN_NORTH, BTN_WEST,
    BTN_DPAD_UP, BTN_DPAD_DOWN, BTN_DPAD_LEFT, BTN_DPAD_RIGHT,
    BTN_TL, BTN_TR, BTN_THUMBL, BTN_THUMBR
};
static const unsigned axes[] = {ABS_X, ABS_Y, ABS_RX, ABS_RY};

static int16_t normalize(int value, const struct input_absinfo *axis) {
    int64_t min = axis->minimum, max = axis->maximum, mid = (min + max) / 2;
    if (value <= min) return INT16_MIN;
    if (value >= max) return INT16_MAX;
    return value < mid ? (int16_t)((value-mid)*32768/(mid-min))
                       : (int16_t)((value-mid)*32767/(max-mid));
}

static int sample(int fd, struct pad_state *s, struct input_absinfo ranges[4]) {
    uint8_t keys[(KEY_CNT+7)/8]={0};
    if (ioctl(fd,EVIOCGKEY(sizeof keys),keys)<0) return -1;
    s->buttons=0;
    for (unsigned i=0; i<sizeof buttons/sizeof *buttons; i++)
        if (held(keys,buttons[i])) s->buttons |= 1u<<(i+2);
    s->triggers[0]=held(keys,BTN_TL2)?1023:0;
    s->triggers[1]=held(keys,BTN_TR2)?1023:0;
    for (unsigned i=0; i<4; i++) {
        if (ioctl(fd,EVIOCGABS(axes[i]),&ranges[i])<0 || ranges[i].maximum <= ranges[i].minimum)
            return -1;
        s->axes[i]=normalize(ranges[i].value,&ranges[i]);
    }
    return 0;
}

static void apply_event(struct pad_state *s, const struct input_event *e,
                        const struct input_absinfo ranges[4]) {
    if (e->type == EV_KEY) {
        for (unsigned i=0; i<sizeof buttons/sizeof *buttons; i++) {
            if (e->code != buttons[i]) continue;
            uint16_t mask=1u<<(i+2);
            if (e->value) s->buttons |= mask;
            else s->buttons &= ~mask;
        }
        if (e->code==BTN_TL2 || e->code==BTN_TR2) s->triggers[e->code==BTN_TR2]=e->value?1023:0;
    } else if (e->type==EV_ABS) {
        for (unsigned i=0; i<4; i++)
            if (e->code==axes[i]) s->axes[i]=normalize(e->value,&ranges[i]);
    }
}

// Synchronous FunctionFS endpoint reads may sleep until the host sends a packet.
// Keep that wait independent of the input endpoint and evdev.
struct output_reader { int endpoint, notify; };
static void *read_output(void *arg) {
    const struct output_reader *reader=arg;
    uint8_t p[64];
    for (;;) {
        ssize_t n=read(reader->endpoint,p,sizeof p);
        if (n>=5 && p[0]==5 && p[1]==0x20 && p[4]==0) {
            if(write(reader->notify,p,1)<0 && errno!=EAGAIN && errno!=EINTR) return NULL;
        } else if (n<=0) {
            usleep(16000);
        }
    }
    return NULL;
}
static int64_t now_ms(void) {
    struct timespec t;clock_gettime(CLOCK_MONOTONIC,&t);return (int64_t)t.tv_sec*1000+t.tv_nsec/1000000;
}
/* The touchscreen dashboard owns this atomically replaced root-only state.
 * A missing/stale/malformed report always releases every control. */
static void touch_state(struct pad_state *state) {
    memset(state,0,sizeof *state);
    int fd=open(TOUCH_REPORT_PATH,O_RDONLY|O_NOFOLLOW|O_NONBLOCK|O_CLOEXEC);
    if(fd<0)return;
    struct stat st;struct timespec now;uint8_t b[14];
    if(!fstat(fd,&st)&&S_ISREG(st.st_mode)&&st.st_uid==0&&!(st.st_mode&0022)&&st.st_size==14&&
       !clock_gettime(CLOCK_REALTIME,&now)&&now.tv_sec>=st.st_mtim.tv_sec&&
       now.tv_sec-st.st_mtim.tv_sec<=1&&read(fd,b,sizeof b)==sizeof b){
        state->buttons=(uint16_t)(b[0]|(b[1]<<8));
        for(unsigned i=0;i<2;i++) {
            uint16_t v=(uint16_t)(b[2+i*2]|(b[3+i*2]<<8));
            state->triggers[i]=v>1023?1023:v;
        }
        for(unsigned i=0;i<4;i++)state->axes[i]=(int16_t)(b[6+i*2]|(b[7+i*2]<<8));
    }
    close(fd);
}
/* FunctionFS may cancel a pending setup or endpoint request as the
 * same host resets/reconfigures its port. Keep the gadget bound so the
 * next ENABLE can reset the GIP handshake without changing USB modes. */
static bool endpoint_reset(int error) {
    return error==EIDRM || error==ESHUTDOWN || error==ENODEV ||
           error==ECONNRESET || error==ECONNABORTED || error==EPIPE;
}
// FunctionFS can block an IN write indefinitely when no driver polls that
// interface. Keep at most one GIP packet in flight so HID stays responsive.
struct gip_writer {
    int ep,queue[2];
    atomic_bool busy;
    atomic_int error;
};
static void *write_gip(void *arg) {
    struct gip_writer *w=arg;
    uint8_t packet[18];
    for(;;){
        ssize_t n=read(w->queue[0],packet,sizeof packet);
        if(n<0 && errno==EINTR)continue;
        if(n!=sizeof packet)return NULL;
        n=write(w->ep,packet,sizeof packet);
        if(n!=sizeof packet && !(n<0 && (endpoint_reset(errno)||errno==EAGAIN||errno==EINTR)))
            atomic_store(&w->error,n<0?errno:EIO);
        atomic_store(&w->busy,false);
    }
}
static ssize_t queue_gip(struct gip_writer *w,const uint8_t packet[18]) {
    int error=atomic_load(&w->error);
    if(error){errno=error;return -1;}
    if(atomic_exchange(&w->busy,true)){errno=EAGAIN;return -1;}
    ssize_t n=write(w->queue[1],packet,18);
    if(n!=18)atomic_store(&w->busy,false);
    return n;
}
static int open_hid(void) {
    // devtmpfs/mdev may publish the node after the UDC has bound.
    for(int i=0;i<40 && !stopping;i++){
        int fd=open("/dev/hidg0",O_WRONLY|O_NONBLOCK|O_CLOEXEC);
        if(fd>=0 || (errno!=ENOENT && errno!=ENODEV))return fd;
        usleep(25000);
    }
    return -1;
}
static int serve(struct gip_writer *writer,int control,int hid,int out,int pad,bool touch) {
    bool gip=writer!=NULL;
    struct pad_state state={0};
    uint8_t seq=0;
    bool enabled=!gip, powered=false, dirty=true;
    int64_t last=0;
    int64_t hid_last=0;
    bool hid_dirty=true, release=false;
    struct input_absinfo ranges[4];
    bool dropped=false;
    if(!touch&&sample(pad,&state,ranges))return -1;
    while(!stopping){
        if(touch){struct pad_state latest;touch_state(&latest);if(memcmp(&latest,&state,sizeof state)){state=latest;dirty=hid_dirty=true;}}
        // Finish publishing a complete input frame before consuming another.
        // hidg can return EAGAIN until the previous interrupt IN completes.
        bool pending=dirty && enabled && (!gip || powered);
        struct pollfd fds[]={{pending?-1:pad,POLLIN,0},{control,POLLIN,0},{enabled?out:-1,POLLIN,0}};
        int rc=poll(fds,3,pending?1:16);
        if(rc<0){if(errno==EINTR)continue;return -1;}
        if(fds[0].revents&(POLLHUP|POLLERR))return -1;
        if(fds[0].revents&POLLIN){
            struct input_event e;
            if(read(pad,&e,sizeof e)!=sizeof e)return -1;
            if(e.type==EV_SYN && e.code==SYN_DROPPED) dropped=true;
            else if(e.type==EV_SYN && e.code==SYN_REPORT) {
                if(dropped && sample(pad,&state,ranges)) return -1;
                dropped=false;
                dirty=hid_dirty=true;
            } else if(!dropped) apply_event(&state,&e,ranges);
        }
        if(fds[1].revents&POLLIN){
            struct usb_functionfs_event e;
            ssize_t n=read(control,&e,sizeof e);
            if(n<0 && (errno==EAGAIN || errno==EINTR || endpoint_reset(errno))) {
                continue;
            }
            if(n!=sizeof e)return -1;
            if(e.type==FUNCTIONFS_ENABLE){enabled=true;powered=false;dirty=true;last=0;seq=0;hid_dirty=true;release=false;}
            else if(e.type==FUNCTIONFS_DISABLE || e.type==FUNCTIONFS_UNBIND)enabled=false;
            else if(e.type==FUNCTIONFS_SETUP){
                /* Stall requests not implemented by this interface. */
                uint8_t tmp;
                ssize_t result=(e.u.setup.bRequestType&USB_DIR_IN)?read(control,&tmp,0):write(control,&tmp,0);
                if(result<0 && errno!=EL2HLT && !endpoint_reset(errno) && errno!=EINTR && errno!=EAGAIN) return -1;
            }
        }
        if(enabled && (fds[2].revents&POLLIN)){
            uint8_t byte;
            if(read(out,&byte,1)==1){powered=true;dirty=true;release=true;}
        }
        int64_t now=now_ms();
        if(gip && enabled){
            // A host without a GIP driver uses the standard HID interface
            // on this same configuration. Release it when GIP takes over.
            if(release || (!powered && (hid_dirty || now-hid_last>=250))){
                uint8_t data[15];
                struct pad_state neutral={0};
                hid_report(release?&neutral:&state,data);
                ssize_t sent=write(hid,data,sizeof data);
                if(sent==sizeof data){hid_dirty=false;release=false;hid_last=now;}
                else if(sent<0 && !endpoint_reset(errno) && errno!=EAGAIN && errno!=EINTR)return -1;
            }
        }
        if(!enabled || (!dirty && now-last<250))continue;
        uint8_t report[18]={0};size_t n;
        if(gip && !powered){
            if(now-last<250)continue;
            report[0]=2;report[1]=0x20;report[2]=seq;report[3]=14;n=18;
        } else if(gip){gip_report(&state,seq,report);n=18;}
        else {hid_report(&state,report);n=15;}
        ssize_t sent=gip?queue_gip(writer,report):write(hid,report,n);
        if(sent==(ssize_t)n){seq++;dirty=false;last=now;}
        else if(sent<0 && endpoint_reset(errno)) {dirty=false;last=now;}
        else if(sent<0 && errno!=EAGAIN && errno!=EINTR)return -1;
    }
    return 0;
}
int main(int argc,char **argv) {
    if(argc==2 && !strcmp(argv[1],"--clean")){return clean()?1:0;}
    bool touch=argc==5&&!strcmp(argv[4],"touch");
    if((argc!=4&&!touch) || (strcmp(argv[1],"gip") && strcmp(argv[1],"hid")))return 2;
    bool gip=!strcmp(argv[1],"gip");
    struct sigaction sa={.sa_handler=stop};sigaction(SIGTERM,&sa,NULL);sigaction(SIGINT,&sa,NULL);
    struct statfs mounted;
    if((statfs(CONFIG,&mounted) || mounted.f_type!=CONFIGFS_MAGIC) && mount("configfs",CONFIG,"configfs",MS_NOSUID|MS_NODEV|MS_NOEXEC,NULL) && errno!=EBUSY){perror("configfs");return 1;}
    if(clean()){perror("previous USB gamepad");return 1;}
    int rc=1,control=-1,hid=-1,out=-1,pad=-1,notify[2]={-1,-1};
    struct gip_writer writer={.ep=-1,.queue={-1,-1}};
    struct output_reader reader;
    pthread_t thread,tx;
    bool listening=false,writing=false;
    const char *fn=gip?"functions/ffs.gip":"functions/hid.pad";
    if(directory(ROOT)||chdir(ROOT)||attr("idVendor","0x1209")||attr("idProduct",gip?"0x0001":"0x0002")||
       directory("strings/0x409")||attr("strings/0x409/manufacturer","Diamond")||
       attr("strings/0x409/product",touch?(gip?"Diamond Touch GIP Gamepad":"Diamond Touch Gamepad"):(gip?"Virtua J36 GIP Gamepad":"Virtua J36 Gamepad"))||
       attr("strings/0x409/serialnumber",argv[3])||directory("configs/c.1")||
       attr("configs/c.1/MaxPower",touch?"500":"100")||directory(fn))goto done;
    if(gip){
        if(directory(FFS_PARENT)||directory(FFS)||mount("gip",FFS,"functionfs",MS_NOSUID|MS_NODEV,NULL)||
           (control=open(FFS "/ep0",O_RDWR|O_NONBLOCK|O_CLOEXEC))<0||functionfs(control)||
           attr("os_desc/use","1")||attr("os_desc/b_vendor_code","0x21")||attr("os_desc/qw_sign","MSFT100")||
           symlink(ROOT "/configs/c.1","os_desc/c.1"))goto done;
    }
    if((gip && directory("functions/hid.pad"))||
              attr("functions/hid.pad/protocol","0")||attr("functions/hid.pad/subclass","0")||
              attr("functions/hid.pad/report_length","15")||
              put("functions/hid.pad/report_desc",hid_descriptor,sizeof hid_descriptor))goto done;
    if(symlink(gip?ROOT "/functions/ffs.gip":ROOT "/functions/hid.pad","configs/c.1/pad")||
       (gip && symlink(ROOT "/functions/hid.pad","configs/c.1/compat"))||
       (!touch&&(pad=builtin())<0)||attr("UDC",argv[2]))goto done;
    hid=open_hid();
    if(hid<0)goto done;
    if(gip){
        writer.ep=open(FFS "/ep1",O_WRONLY|O_NONBLOCK|O_CLOEXEC);
        out=open(FFS "/ep2",O_RDONLY|O_NONBLOCK|O_CLOEXEC);
        if(writer.ep<0 || out<0 || pipe2(notify,O_CLOEXEC|O_NONBLOCK) || pipe2(writer.queue,O_CLOEXEC))goto done;
        reader=(struct output_reader){out,notify[1]};
        int err=pthread_create(&thread,NULL,read_output,&reader);
        if(err){errno=err;goto done;}
        listening=true;
        err=pthread_create(&tx,NULL,write_gip,&writer);
        if(err){errno=err;goto done;}
        writing=true;
    }
    rc=serve(gip?&writer:NULL,control,hid,notify[0],pad,touch)?1:0;
done:
    if(rc)perror("Diamond USB controller");
    if(writing){pthread_cancel(tx);pthread_join(tx,NULL);}
    if(listening){pthread_cancel(thread);pthread_join(thread,NULL);}
    if(notify[0]>=0){close(notify[0]);close(notify[1]);}
    if(writer.queue[0]>=0){close(writer.queue[0]);close(writer.queue[1]);}
    if(writer.ep>=0)close(writer.ep);
    if(hid>=0)close(hid);
    if(out>=0)close(out);
    if(control>=0)close(control);
    if(pad>=0)close(pad);
    return clean()?1:rc;
}
