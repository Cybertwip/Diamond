/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
/* For transports that already own pairing and diagnostics. Only the trusted
 * parent sends commands over stdin. FD 3 carries the binary transfer after
 * READY. Never read a command or accept a storage path from that descriptor. */
#define _GNU_SOURCE
#define _FILE_OFFSET_BITS 64
#define DIAMOND_DEBUG_TABLET
#include <dirent.h>
#include <poll.h>
#include <stdio.h>
#include <stdlib.h>
#include <linux/magic.h>
#include <sys/vfs.h>
#include "../j36-ultra/tools/debug-app.h"

static int debug_guest_ready(enum debug_app_kind kind) { return kind==DEBUG_APP_LINUX; }

static int send_all(int fd, const char *p, int n)
{
    /* Short packets work with controllers that lose writes past 2 KiB. */
    while (n>0) {
        struct pollfd event={.fd=fd,.events=POLLOUT};
        int ready=poll(&event,1,3000);
        if (ready<0 && errno==EINTR) continue;
        /* A disconnected tty can report writable and hung up together.
         * Return control to the serial owner to open a fresh session. */
        if (ready<=0 || (event.revents & (POLLHUP | POLLERR | POLLNVAL)) ||
            !(event.revents & POLLOUT)) return -1;
        ssize_t count=write(fd,p,n>480 ? 480 : n);
        if (count<0 && (errno==EAGAIN || errno==EINTR)) continue;
        if (count<=0) return -1;
        p+=count;
        n-=count;
        if (n) usleep(2000);
    }
    return 0;
}
#include "../j36-ultra/tools/debug-files.h"

static int store_dir(const char *path, mode_t mode)
{
    int fd=directory_at(AT_FDCWD,path,0);
    struct stat st;
    struct statfs fs;
    if (fd<0 || fstat(fd,&st) || st.st_uid || (st.st_mode&07777)!=mode ||
        fstatfs(fd,&fs) || fs.f_type!=EXT4_SUPER_MAGIC || (fs.f_flags&ST_RDONLY)) {
        if (fd>=0) close(fd);
        return -1;
    }
    return fd;
}

/* A temporary deployment can be retired by its manifest. Never stop a
 * running process, remove a replacement generation or address normal apps.
 * Only the paired transfer service can populate these two private trees. */
static int discard_temporary(int apps,int files,char *args)
{
    char *id=strchr(args,' ');
    if (!id || id-args!=64) return -1;
    *id++=0;
    const char hex[]="0123456789abcdef";
    if (strspn(args,hex)!=64 || strncmp(id,"temp-",5) ||
        strlen(id)!=37 || strspn(id+5,hex)!=32) return -1;
    int dir=directory_at(apps,id,0);
    if (dir<0) return -1;
    int manifest=openat(dir,".mixdbg-manifest",O_RDONLY|O_CLOEXEC|O_NOFOLLOW);
    int result=-1;
    if (manifest>=0 && !flock(dir,LOCK_EX|LOCK_NB) && matches_digest(manifest,args)) {
        struct stat st;
        remove_app_at(files,id);
        if (fstatat(files,id,&st,AT_SYMLINK_NOFOLLOW)<0 && errno==ENOENT) {
            remove_app_at(apps,id);
            if (fstatat(apps,id,&st,AT_SYMLINK_NOFOLLOW)<0 && errno==ENOENT) result=0;
        }
    }
    if (manifest>=0) close(manifest);
    close(dir);
    return result;
}

int main(void)
{
    umask(0022);
    const struct debug_paths paths={DEBUG_FILES,DEBUG_APPS,DEBUG_LAUNCH};
    if (geteuid() || fcntl(3,F_GETFD)<0 || access("/run/diamond-apps-ready",F_OK) ||
        access("/run/diamond-usb-debug/persistent",F_OK)) return 1;
    int root=store_dir(DEBUG_ROOT,0700), apps=store_dir(paths.apps,0755), files=store_dir(paths.files,0700);
    if (root<0 || apps<0 || files<0 || flock(apps,LOCK_EX|LOCK_NB)) return 1;
    close(root);
    DIR *entries=fdopendir(dup(apps));
    if (!entries) return 1;
    struct dirent *e;
    while ((e=readdir(entries))) {
        if (!strncmp(e->d_name,".mixdbg-pkg-",12)) remove_app_at(apps,e->d_name);
        if (!strncmp(e->d_name,".mixdbg-old-",12) && recover_app(apps,e->d_name)) return 1;
    }
    closedir(entries);
    struct package_upload package={0};
    char line[1024];
    int result=0;
    while (!result && write(STDOUT_FILENO,".",1)==1 && fgets(line,sizeof line,stdin)) {
        char *end=strchr(line,'\n');
        if (!end) break;
        *end=0;
        if (!*line) discard_package(&package);
        else if (!strncmp(line,"DISCARD ",8)) {
            int failed=discard_temporary(apps,files,line+8);
            result=v2_reply(3,failed ? "ERR" : "OK",failed ? "Temporary deployment unavailable" : "");
        }
        else if (!strncmp(line,"BEGINKIND ",10))
            result=v2_reply(3,"ERR","This bridge accepts native applications only");
        else result=transfer(3,line,&paths,&package);
    }
    discard_package(&package);
    close(files);
    close(apps);
    return result!=0;
}
