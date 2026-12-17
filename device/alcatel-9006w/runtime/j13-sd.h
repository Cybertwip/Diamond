/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
// The J13's SD service has exclusive access to ext4 via fuse2fs.
// Acquire the lease before cloning mounts. The parent holds it until
// the app and its children have exited, including when the app parks.
#ifndef DIAMOND_J13_SD_H
#define DIAMOND_J13_SD_H
#include <linux/loop.h>
#include <sys/ioctl.h>
#include <sys/file.h>
#include <sys/vfs.h>
#include "../../common/android-sd.h"

#define J13_CARD "/storage/.diamond-card"
#define J13_LEASE "/run/diamond-sd-lease"
#define J13_GRANT "/run/diamond-sd-profiles"

static bool j13_card_source(dev_t dev) {
    FILE *file=fopen("/proc/self/mountinfo","re");
    if (!file) return false;
    char *line=NULL;
    size_t size=0;
    bool valid=false;
    while (getline(&line,&size,file)>0) {
        unsigned ma,mi;
        char source[128], path[128], root[128];
        char *type=strstr(line," - fuse.ext4 ");
        if (!type || sscanf(line,"%*u %*u %u:%u %127s %127s",&ma,&mi,root,path)!=4 ||
            makedev(ma,mi)!=dev || strcmp(root,"/") || strcmp(path,J13_CARD) ||
            sscanf(type," - fuse.ext4 %127s",source)!=1) continue;
        struct stat st;
        valid=!lstat(source,&st) && S_ISBLK(st.st_mode) && diamond_sd_device(st.st_rdev);
        break;
    }
    free(line);
    fclose(file);
    return valid;
}

static int j13_card_root(void) {
    int marker=open(J13_GRANT,O_RDONLY|O_NOFOLLOW|O_NONBLOCK|O_CLOEXEC);
    if (marker<0) return -1;
    struct stat meta;
    char grant[64],expected[64];
    ssize_t n=-1;
    if (!fstat(marker,&meta) && S_ISREG(meta.st_mode) && !meta.st_uid && !(meta.st_mode&0022))
        n=read(marker,grant,sizeof grant);
    close(marker);
    if (n<=0) return -1;
    int card=open(J13_CARD,O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC);
    if (card<0) return -1;
    struct statfs fs;
    if (!fstat(card,&meta) && !fstatfs(card,&fs) && fs.f_type==FUSE_SUPER_MAGIC &&
        !(fs.f_flags&MS_RDONLY) &&
        snprintf(expected,sizeof expected,"%u:%u\n",major(meta.st_dev),minor(meta.st_dev))==n &&
        !memcmp(expected,grant,n) && j13_card_source(meta.st_dev)) return card;
    close(card);
    errno=ENODEV;
    return -1;
}

static int j13_request_profiles(void) {
    int lease=open(J13_LEASE,O_RDWR|O_CREAT|O_NOFOLLOW|O_CLOEXEC,0600);
    if (lease<0) return -1;
    // The headless Wine server and a foreground launcher can both hold the
    // same validated mount. The SD worker probes for the last reader.
    if (flock(lease,LOCK_SH)) { close(lease); return -1; }
    for (unsigned i=0; i<280; i++) {
        int card=j13_card_root();
        if (card>=0) { close(card); return lease; }
        usleep(25000);
    }
    close(lease);
    errno=ETIMEDOUT;
    return -1;
}

// The SD service validated the FAT32 BPB and, if present, the single
// partition. Recheck the extent on the pinned file descriptor below.
static uint64_t j13_sector(const uint8_t *bytes) {
    uint32_t sector;
    memcpy(&sector,bytes,sizeof sector);
    return (uint64_t)le32toh(sector)*512;
}

static int j13_inbox_loop(int image,const char *scratch,bool writable) {
    struct stat st;
    uint8_t boot[512];
    if (fstat(image,&st) || !S_ISREG(st.st_mode) || st.st_nlink!=1 ||
        pread(image,boot,sizeof boot,0)!=sizeof boot || boot[510]!=0x55 || boot[511]!=0xaa) return -1;
    struct loop_info64 info={.lo_flags=LO_FLAGS_AUTOCLEAR | (writable ? 0 : LO_FLAGS_READ_ONLY)};
    info.lo_sizelimit=st.st_size;
    if (memcmp(boot+82,"FAT32   ",8) || boot[11] || boot[12]!=2) {
        if (boot[450]!=0x0b && boot[450]!=0x0c) return -1;
        info.lo_offset=j13_sector(boot+454);
        info.lo_sizelimit=j13_sector(boot+458);
        if (!info.lo_offset || !info.lo_sizelimit || info.lo_offset+info.lo_sizelimit>(uint64_t)st.st_size)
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

static int j13_bind_inbox(int card,const char *scratch,const struct diamond_sd_profile *inbox) {
    // A host may be changing FAT metadata. Installed apps and their
    // private profiles remain available while the computer owns FAT.
    FILE *mode=fopen("/run/diamond-usb-mode-state","re");
    if (mode) {
        char value[32];
        bool pc=fgets(value,sizeof value,mode) && !strcmp(value,"pc\n");
        fclose(mode);
        if (pc) return 0;
    }
    int dir=openat(card,"storage",O_DIRECTORY|O_RDONLY|O_CLOEXEC|O_NOFOLLOW);
    if (dir<0) return 0;
    bool writable=!strcmp(inbox->name,"windows");
    int writer=-1;
    if (writable) {
        // The mode text alone cannot exclude a simultaneous USB switch.
        // Hold this descriptor in the supervisor until its namespace exits.
        writer=open("/run/diamond-sd-public-lock",O_RDWR|O_CREAT|O_CLOEXEC|O_NOFOLLOW,0600);
        if (writer<0 || flock(writer,LOCK_EX|LOCK_NB)) {
            if (writer>=0) close(writer);
            close(dir);
            return 0;
        }
    }
    int image=openat(dir,"share.img",(writable ? O_RDWR : O_RDONLY)|O_NONBLOCK|O_CLOEXEC|O_NOFOLLOW);
    close(dir);
    struct stat base,st;
    bool available=image>=0 && !fstat(card,&base) && !fstat(image,&st) && base.st_dev==st.st_dev &&
        !j13_inbox_loop(image,scratch,writable);
    if (image>=0) close(image);
    if (!available) {
        if (writer>=0) close(writer);
        return 0;
    }
    int root=open(scratch,O_DIRECTORY|O_RDONLY|O_CLOEXEC|O_NOFOLLOW);
    int result=0;
    if (root>=0) {
        result=diamond_bind_inbox(root,inbox->target,inbox->name,false);
        close(root);
    }
    if (umount2(scratch,MNT_DETACH)) return -1;
    return result;
}

static int j13_bind_profiles(const char *scratch,uid_t uid,const struct diamond_sd_profile *profiles,
                             size_t count,const struct diamond_sd_profile *inbox) {
    int card=j13_card_root();
    if (card<0) return -1;
    int result=0;
    for (size_t i=0;i<count;i++) {
        if (diamond_bind_sd_profile(card,profiles[i].target,uid,profiles[i].name)) {
            result=-1;
            break;
        }
    }
    if (!result && inbox) result=j13_bind_inbox(card,scratch,inbox);
    close(card);
    return result;
}
#endif
