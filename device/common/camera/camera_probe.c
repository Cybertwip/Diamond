/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
/* Enumerates usable Linux V4L2 capture nodes. No streaming or recording. */
#define _GNU_SOURCE
#include <stdio.h>
#include <string.h>
#include <fcntl.h>
#include <unistd.h>
#include <sys/stat.h>
#include <sys/ioctl.h>
#include <time.h>
#include "camera_probe.h"

static void json_string(const unsigned char *s, size_t n)
{
    putchar('"');
    for (size_t i=0; i<n && s[i]; ++i) {
        unsigned char c=s[i];
        if (c=='"' || c=='\\') printf("\\%c",c);
        else if(c<32 || c>=127) printf("\\u%04x",(unsigned)c);
        else putchar(c);
    }
    putchar('"');
}
int main(void)
{
    int first=1;
    puts("[");
    for (unsigned i=0;i<64;++i) {
        char path[32]; struct stat st; struct v4l2_capability cap;
        snprintf(path,sizeof(path),"/dev/video%u",i);
        int fd=open(path,O_RDONLY|O_NONBLOCK|O_CLOEXEC|O_NOFOLLOW);
        if(fd<0) continue;
        memset(&cap,0,sizeof(cap));
        int ok=fstat(fd,&st)==0 && S_ISCHR(st.st_mode) &&
               ioctl(fd,VIDIOC_QUERYCAP,&cap)==0 && diamond_camera_capture(&cap);
        close(fd);
        if(!ok) continue;
        if(!first) puts(",");
        first=0;
        printf("{\"node\":\"%s\",\"name\":",path);
        json_string(cap.card,sizeof(cap.card));
        printf(",\"driver\":"); json_string(cap.driver,sizeof(cap.driver));
        printf(",\"usb_uvc\":%s}",strncmp((const char *)cap.driver,"uvcvideo",sizeof(cap.driver))==0?"true":"false");
    }
    puts("\n]");
    return 0;
}
