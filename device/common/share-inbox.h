/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#ifndef DIAMOND_SHARE_INBOX_H
#define DIAMOND_SHARE_INBOX_H
#include <endian.h>
#include <linux/loop.h>
#include <sys/ioctl.h>
#include <sys/file.h>
#include <sys/prctl.h>
#include <signal.h>
#include <sys/vfs.h>
#include "android-sd.h"

// The SD service validated the FAT32 BPB and, if present, the single
// partition. Recheck the extent on the pinned file descriptor below.
static uint64_t diamond_sector(const uint8_t *bytes) {
    uint32_t sector;
    memcpy(&sector,bytes,sizeof sector);
    return (uint64_t)le32toh(sector)*512;
}

static int diamond_inbox_loop(int image,const char *scratch,bool writable,bool managed) {
    struct stat st;
    uint8_t boot[512];
    if (fstat(image,&st) || !S_ISREG(st.st_mode) || st.st_nlink!=1 ||
        pread(image,boot,sizeof boot,0)!=sizeof boot || boot[510]!=0x55 || boot[511]!=0xaa) return -1;
    struct loop_info64 info={.lo_flags=LO_FLAGS_AUTOCLEAR | (writable ? 0 : LO_FLAGS_READ_ONLY)};
    info.lo_sizelimit=st.st_size;
    if (memcmp(boot+82,"FAT32   ",8) || boot[11] || boot[12]!=2) {
        if (boot[450]!=0x0b && boot[450]!=0x0c) return -1;
        info.lo_offset=diamond_sector(boot+454);
        info.lo_sizelimit=diamond_sector(boot+458);
        if (!info.lo_offset || !info.lo_sizelimit || info.lo_offset+info.lo_sizelimit>(uint64_t)st.st_size)
            return -1;
    }
    // Native SD services already have a mounted loop. Reuse the exact
    // backing inode and partition, never create a competing writable loop.
    // A service that is still remounting after eject gets another attempt.
    if (managed) {
        if (access("/run/diamond-sd-ready",F_OK)) return -1;
        for (int i=0;i<32;i++) {
            char path[64];
            snprintf(path,sizeof path,"/dev/loop%d",i);
            int loop=open(path,O_RDONLY|O_CLOEXEC|O_NOFOLLOW);
            if (loop<0) continue;
            struct loop_info64 check;
            struct stat block;
            bool match=!fstat(loop,&block) && S_ISBLK(block.st_mode) && block.st_rdev==makedev(7,i) &&
                !ioctl(loop,LOOP_GET_STATUS64,&check) && check.lo_device==st.st_dev && check.lo_inode==st.st_ino &&
                check.lo_offset==info.lo_offset && check.lo_sizelimit==info.lo_sizelimit &&
                (check.lo_flags&(LO_FLAGS_AUTOCLEAR|LO_FLAGS_READ_ONLY))==LO_FLAGS_AUTOCLEAR;
            int result=-1;
            if (match && !mkdir(scratch,0700))
                result=mount(path,scratch,"vfat",MS_NOEXEC|MS_NOSUID|MS_NODEV,
                             "utf8=1,uid=65534,gid=65534,dmask=0022,fmask=0022");
            close(loop);
            if (match) return result;
        }
        return -1;
    }
    // loop0 belongs to the apps image. Never detach a pre-existing loop.
    for (int i=1;i<8;i++) {
        char path[64];
        snprintf(path,sizeof path,"/dev/loop%d",i);
        if (access(path,F_OK)) snprintf(path,sizeof path,"/dev/block/loop%d",i);
        int loop=open(path,(writable ? O_RDWR : O_RDONLY)|O_CLOEXEC|O_NOFOLLOW);
        if (loop<0) continue;
        if (fstat(loop,&st) || !S_ISBLK(st.st_mode) || st.st_rdev!=makedev(7,i) ||
            ioctl(loop,LOOP_SET_FD,image)) { close(loop); continue; }
        struct loop_info64 check;
        int result=-1;
        if (!ioctl(loop,LOOP_SET_STATUS64,&info) && !ioctl(loop,LOOP_GET_STATUS64,&check) &&
            (check.lo_flags&(LO_FLAGS_AUTOCLEAR|LO_FLAGS_READ_ONLY))==info.lo_flags && check.lo_offset==info.lo_offset &&
            check.lo_sizelimit==info.lo_sizelimit && !mkdir(scratch,0700))
            result=mount(path,scratch,"vfat",(writable ? 0 : MS_RDONLY)|MS_NOEXEC|MS_NOSUID|MS_NODEV,
                         "utf8,uid=65534,gid=65534,dmask=0022,fmask=0022");
        if (result) ioctl(loop,LOOP_CLR_FD,0);
        close(loop);
        return result;
    }
    return -1;
}

// The USB worker holds a request lock while changing modes and an
// exclusive writer lock until the host ejects. Always take the request
// lock first, including when Windows opens during a USB transition.
#define DIAMOND_PUBLIC_LOCK "/run/diamond-sd-public-lock"
static pid_t diamond_inbox_worker;

static bool diamond_local_writer(int request,int writer,bool managed) {
    if (flock(request,LOCK_SH|LOCK_NB)) return false;
    // Service-managed sessions reuse the same mounted filesystem. Independent
    // loop mounts must instead have exactly one writer. USB is exclusive.
    bool held=!flock(writer,(managed ? LOCK_SH : LOCK_EX)|LOCK_NB);
    flock(request,LOCK_UN);
    return held;
}

static int diamond_mount_inbox(int image,const char *scratch,
                           const struct diamond_sd_profile *inbox,size_t count,bool writable,bool managed) {
    if (diamond_inbox_loop(image,scratch,writable,managed)) {
        rmdir(scratch);
        return -1;
    }
    int root=open(scratch,O_DIRECTORY|O_RDONLY|O_CLOEXEC|O_NOFOLLOW);
    int result=root<0 ? -1 : 0;
    // All collection binds must move together under one writer lease.
    for (size_t i=0; !result && i<count; ++i)
        result=diamond_bind_inbox(root,inbox[i].target,inbox[i].name,false);
    if (root>=0) close(root);
    if (result || strcmp(inbox->name,"windows")) {
        if (umount2(scratch,MNT_DETACH)) return -1;
        rmdir(scratch);
    }
    return result;
}

// The FAT superblock must be read-only before the gadget can take over.
// A busy installer keeps the lock until it finishes its outstanding writes.
// Wine's separate ext4 profile remains writable throughout the transition.
static bool diamond_yield_inbox(const char *scratch,int image,int writer) {
    int root=open(scratch,O_DIRECTORY|O_RDONLY|O_CLOEXEC|O_NOFOLLOW);
    if (root<0) return false;
    struct statfs fs;
    bool safe=!syncfs(root) &&
        !mount(NULL,scratch,NULL,MS_REMOUNT|MS_RDONLY|MS_NOEXEC|MS_NOSUID|MS_NODEV,NULL) &&
        !fstatfs(root,&fs) && (fs.f_flags&MS_RDONLY) && !fsync(image);
    close(root);
    return safe && !flock(writer,LOCK_UN);
}

static void diamond_drop_inbox(const char *scratch,const struct diamond_sd_profile *inboxes,size_t count) {
    for (size_t n=0; n<count; ++n) {
        const struct diamond_sd_profile *inbox=&inboxes[n];
        const char *names[]={inbox->name,!strcmp(inbox->name,"virtua")?"games":NULL};
        for (unsigned i=0;i<2 && names[i];i++) {
            char target[PATH_MAX];
            if (snprintf(target,sizeof target,"%s/%s",inbox->target,names[i])>=(int)sizeof target) continue;
            if (!umount2(target,MNT_DETACH) || errno==EINVAL) rmdir(target);
        }
    }
    if (!umount2(scratch,MNT_DETACH) || errno==EINVAL) rmdir(scratch);
}

static void diamond_watch_inbox(int image,int request,int writer,const char *scratch,
                               const struct diamond_sd_profile *inbox,size_t count,bool local,bool managed) {
    for (;;) {
        usleep(150000);
        if (local) {
            if (!flock(request,LOCK_SH|LOCK_NB)) {
                flock(request,LOCK_UN);
            } else if (errno==EWOULDBLOCK) {
                if (managed) {
                    // The service owns the base mount and waits for
                    // AUTOCLEAR before writing the LUN. Release our binds.
                    diamond_drop_inbox(scratch,inbox,count);
                    if (!flock(writer,LOCK_UN)) local=false;
                } else if (diamond_yield_inbox(scratch,image,writer)) {
                    local=false;
                }
            }
        } else if (diamond_local_writer(request,writer,managed)) {
            // Discard old FAT metadata before making host edits writable.
            diamond_drop_inbox(scratch,inbox,count);
            if (!diamond_mount_inbox(image,scratch,inbox,count,true,managed)) local=true;
            else flock(writer,LOCK_UN);
        }
    }
}

static inline int diamond_bind_fat_inboxes(int card,const char *scratch,const struct diamond_sd_profile *inbox,size_t count,
                                  bool managed,bool program) {
    int dir=openat(card,"storage",O_DIRECTORY|O_RDONLY|O_CLOEXEC|O_NOFOLLOW);
    if (dir<0) return 0;
    bool windows=program && !strcmp(inbox->name,"windows");
    int image=openat(dir,"share.img",(windows && !managed ? O_RDWR : O_RDONLY)|O_NONBLOCK|O_CLOEXEC|O_NOFOLLOW);
    close(dir);
    if (image<0) return 0;
    int request=-1,writer=-1,result=0;
    struct stat base,st;
    if (fstat(card,&base) || fstat(image,&st) || base.st_dev!=st.st_dev ||
        !S_ISREG(st.st_mode) || st.st_nlink!=1) goto done;
    if (windows || managed) {
        request=open(DIAMOND_PUBLIC_LOCK ".request",O_RDWR|O_CREAT|O_CLOEXEC|O_NOFOLLOW,0600);
        writer=open(DIAMOND_PUBLIC_LOCK,O_RDWR|O_CREAT|O_CLOEXEC|O_NOFOLLOW,0600);
        if (request<0 || writer<0) goto done;
    }
    bool local=writer>=0 && diamond_local_writer(request,writer,managed);
    if ((!managed || local) && diamond_mount_inbox(image,scratch,inbox,count,local,managed)) {
        if (!managed) goto done;
        flock(writer,LOCK_UN);
        local=false;
    }
    if (writer<0) goto done;
    // Dashboard suspension stops the entire foreground group. This mount
    // worker must still be able to yield the disk while the tiles are parked.
    pid_t parent=getpid();
    diamond_inbox_worker=fork();
    if (!diamond_inbox_worker) {
        if (prctl(PR_SET_PDEATHSIG,SIGKILL) || getppid()!=parent || setpgid(0,0)) _exit(1);
        diamond_watch_inbox(image,request,writer,scratch,inbox,count,local,managed);
        _exit(1);
    }
    // Keep the same lock description alive in the supervisor as a guard
    // against an unexpected worker exit while FAT is writable.
    if (diamond_inbox_worker<0) result=-1;
    else writer=-1;
done:
    if (request>=0) close(request);
    if (writer>=0) close(writer);
    close(image);
    return result;
}

static inline int diamond_bind_fat_inbox(int card,const char *scratch,const struct diamond_sd_profile *inbox,
                                         bool managed,bool program) {
    return diamond_bind_fat_inboxes(card,scratch,inbox,1,managed,program);
}

#endif
