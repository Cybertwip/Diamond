/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#ifndef DIAMOND_ANDROID_SD_H
#define DIAMOND_ANDROID_SD_H
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mount.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <unistd.h>

/* Only actual SD cards, never eMMC, loop devices or the RAM fallback.
 * This runs in an already private mount namespace, before dropping uid.
 * Use an existing writable ext4 mount if available. Otherwise mount the
 * single unambiguous SD volume privately. Never format or repair media. */
static bool diamond_sd_device(dev_t dev) {
    char path[PATH_MAX], real[PATH_MAX], type[8];
    snprintf(path,sizeof path,"/sys/dev/block/%u:%u",major(dev),minor(dev));
    if(!realpath(path,real)) return false;
    if(snprintf(path,sizeof path,"%s/partition",real)>=(int)sizeof path) return false;
    if(!access(path,F_OK)) {
        char *slash=strrchr(real,'/');
        if(!slash) return false;
        *slash=0;
    }
    if(snprintf(path,sizeof path,"%s/device/type",real)>=(int)sizeof path) return false;
    FILE *fp=fopen(path,"r");
    if(!fp) return false;
    bool sd=fgets(type,sizeof type,fp)&&!strcmp(type,"SD\n");
    fclose(fp);
    return sd;
}

static bool diamond_sd_is_mounted(dev_t dev) {
    FILE *fp=fopen("/proc/self/mountinfo","r");
    if(!fp) return true;
    char *line=NULL;size_t size=0;bool found=false;
    while(getline(&line,&size,fp)>0) {
        unsigned ma,mi;
        if(sscanf(line,"%*u %*u %u:%u",&ma,&mi)==2&&makedev(ma,mi)==dev) {found=true;break;}
    }
    free(line);fclose(fp);return found;
}

static int diamond_sd_find_mounted(bool reading) {
    FILE *fp=fopen("/proc/self/mountinfo","r");
    if(!fp) return -1;
    char *line=NULL;size_t size=0;int fd=-1;dev_t chosen=0;bool ambiguous=false;
    while(getline(&line,&size,fp)>0) {
        unsigned ma,mi;char root[PATH_MAX],where[PATH_MAX],opts[256],fs[32],src[PATH_MAX],superopts[256];
        char *sep=strstr(line," - ");
        if(!sep||sscanf(line,"%*u %*u %u:%u %4095s %4095s %255s",&ma,&mi,root,where,opts)!=5||
           sscanf(sep+3,"%31s %4095s %255s",fs,src,superopts)!=3) continue;
        dev_t dev=makedev(ma,mi);
        if(strcmp(root,"/")||strncmp(src,"/dev/mmcblk",11)||
           (reading ? (strcmp(fs,"ext4") && strcmp(fs,"vfat") && strcmp(fs,"exfat")) :
            (strcmp(fs,"ext4")||strncmp(opts,"rw",2)||(opts[2]&&opts[2]!=',')||
             strncmp(superopts,"rw",2)||(superopts[2]&&superopts[2]!=',')))||
           strchr(where,'\\')||!diamond_sd_device(dev)) continue;
        int test=open(where,O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC);
        struct stat st;
        if(test<0) continue;
        if(fstat(test,&st)||st.st_dev!=dev) {close(test);continue;}
        if(fd>=0) {
            if(chosen!=dev) ambiguous=true;
            close(test);continue;
        }
        fd=test;chosen=dev;
    }
    free(line);fclose(fp);
    if(ambiguous) {if(fd>=0)close(fd);errno=EBUSY;return -2;}
    if(fd<0) errno=ENODEV;
    return fd;
}

static int diamond_sd_mounted_root(void) { return diamond_sd_find_mounted(false); }

/* A whole-card filesystem has no partition node. Never try the parent of
 * a partitioned card, even when its partitions are busy or inaccessible. */
static bool diamond_sd_whole_volume(const char *name) {
    char path[PATH_MAX];
    if(snprintf(path,sizeof path,"/sys/class/block/%s",name)>=(int)sizeof path)return false;
    DIR *dir=opendir(path);
    if(!dir)return false;
    const size_t len=strlen(name);
    struct dirent *entry;
    errno=0;
    while((entry=readdir(dir))) {
        if(!strncmp(entry->d_name,name,len)&&entry->d_name[len]=='p')break;
    }
    bool whole=!entry&&!errno;
    closedir(dir);
    return whole;
}

static int diamond_sd_mount_card(const char *mountpoint, bool reading) {
    DIR *dir=opendir("/sys/class/block");if(!dir)return -1;
    struct dirent *entry;char candidate[PATH_MAX]="";unsigned count=0;
    while((entry=readdir(dir))) {
        if(strncmp(entry->d_name,"mmcblk",6))continue;
        const char *n=entry->d_name+6;
        if(*n<'0'||*n>'9')continue;
        while(*n>='0'&&*n<='9')n++;
        if(*n) {
            if(*n++!='p'||*n<'0'||*n>'9')continue;
            while(*n>='0'&&*n<='9')n++;
            if(*n)continue;
        } else if(!diamond_sd_whole_volume(entry->d_name))continue;
        char path[PATH_MAX];struct stat st;
        if(snprintf(path,sizeof path,"/dev/%s",entry->d_name)>=(int)sizeof path||
           stat(path,&st)||!S_ISBLK(st.st_mode)||!diamond_sd_device(st.st_rdev)||
           diamond_sd_is_mounted(st.st_rdev))continue;
        memcpy(candidate,path,strlen(path)+1);count++;
    }
    closedir(dir);
    if(count!=1){errno=count?EBUSY:ENODEV;return -1;}
    if(mkdir(mountpoint,0700))return -1;
    unsigned long flags=MS_NOSUID|MS_NODEV;
    if (reading) flags|=MS_RDONLY|MS_NOEXEC;
    if(mount(candidate,mountpoint,"ext4",flags,NULL) &&
       (!reading || (mount(candidate,mountpoint,"vfat",flags,"dmask=0022,fmask=0133") &&
                     mount(candidate,mountpoint,"exfat",flags,"dmask=0022,fmask=0133"))))return -1;
    int fd=open(mountpoint,O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC);
    struct stat st;
    if(fd<0||fstat(fd,&st)||!diamond_sd_device(st.st_dev)){
        if(fd>=0)close(fd);
        umount(mountpoint);errno=ENODEV;return -1;
    }
    return fd;
}

static int diamond_sd_unmounted_root(const char *mountpoint) {
    return diamond_sd_mount_card(mountpoint,false);
}

// Bind only the named directory. Public content is always read-only and noexec.
// Reader state alone uses a private, writable directory.
static bool diamond_bind_directory(int volume, const char *name, const char *target, bool state, bool create) {
    if (volume < 0) return false;
    struct stat parent, item;
    bool created = create && mkdirat(volume, name, state ? 0700 : 0755) == 0;
    int fd = openat(volume, name, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    if (fd < 0) return false;
    bool ok = false;
    if (state && created && (fchown(fd, 65534, 65534) || fchmod(fd, 0700))) goto done;
    if (!state && created && fchmod(fd, 0755)) goto done;
    if (fstat(volume, &parent) || fstat(fd, &item) || item.st_dev != parent.st_dev ||
        (state && (item.st_uid != 65534 || item.st_gid != 65534 || (item.st_mode & 0777) != 0700))) goto done;
    char source[64];
    snprintf(source, sizeof source, "/proc/self/fd/%d", fd);
    if (mkdir(target, 0700) || mount(source, target, NULL, MS_BIND, NULL)) goto done;
    unsigned long flags = MS_BIND | MS_REMOUNT | MS_NOSUID | MS_NODEV | MS_NOEXEC;
    ok = !mount(NULL, target, NULL, flags | (state ? 0 : MS_RDONLY), NULL);
    if (!ok) umount(target);
done:
    close(fd);
    return ok;
}

static int diamond_bind_sd_profile(int card,const char *target,uid_t owner,const char *name) {
    bool created=mkdirat(card,name,0700)==0;
    if(!created&&errno!=EEXIST)return -1;
    int home=openat(card,name,O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC);
    int result=-1;
    struct stat st,base;
    if(home>=0&&!fstat(home,&st)&&!fstat(card,&base)&&st.st_dev==base.st_dev&&
       (!created||(!fchown(home,owner,owner)&&!fchmod(home,0700)))&&
       !fstat(home,&st)&&st.st_uid==owner&&st.st_gid==owner&&(st.st_mode&0777)==0700) {
        char source[64];snprintf(source,sizeof source,"/proc/self/fd/%d",home);
        // In a Windows namespace the read-only runtime already contains
        // /home/diamond-app. Cover it with the private SD profile before
        // starting the launcher. Other guests use new per-session targets.
        if (!strcmp(name,".diamond-windows")) {
            struct stat dest;
            if (lstat(target,&dest)) goto done;
            if (!S_ISDIR(dest.st_mode)) {errno=ENOTDIR;goto done;}
        } else if (mkdir(target,0700)) goto done;
        if(!mount(source,target,NULL,MS_BIND,NULL)){
            if(!mount(NULL,target,NULL,MS_BIND|MS_REMOUNT|MS_NOSUID|MS_NODEV,NULL))result=0;
            else umount(target);
        }
    }else errno=EPERM;
done: ;
    int saved=errno;
    if(home>=0)close(home);
    errno=saved;return result;
}

struct diamond_sd_profile { const char *target, *name; };

// Both runtime images already have /volumes. The private namespace only
// needs root-owned mount points here. The directories visible to Wine are
// individual SD binds, never a writable fallback or the entire card.
#define DIAMOND_WIN_VOLUMES "/volumes"
#define DIAMOND_WIN_SD DIAMOND_WIN_VOLUMES "/SD"
#define DIAMOND_WIN_PUBLIC DIAMOND_WIN_VOLUMES "/DIAMOND"
#define DIAMOND_WIN_SCRATCH DIAMOND_WIN_VOLUMES "/.card"
static inline int diamond_windows_volumes(const char *target) {
    return mount("diamond-volumes",target,"tmpfs",MS_NOSUID|MS_NODEV|MS_NOEXEC,
                 "mode=0755,size=64k");
}

// Self-extracting Windows installers write beside their executable. Allow
// this inside the Windows directory only. Keep the other inboxes read-only.
static inline int diamond_bind_windows(int volume, const char *target, bool create) {
    bool created = create && mkdirat(volume,"windows",0755)==0;
    int fd=openat(volume,"windows",O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC);
    if (fd<0) return errno==ENOENT ? 0 : -1;
    struct stat base, st;
    int result=-1;
    if (fstat(volume,&base) || fstat(fd,&st) || st.st_dev!=base.st_dev) goto done;
    // Older ext4 inboxes were created as root:root 0755. Grant the app
    // access to this directory without modifying any existing children.
    if (create && st.st_uid==0 && st.st_gid==0 &&
        (created || (st.st_mode&07777)==0755) &&
        (fchown(fd,65534,65534) || fchmod(fd,0755))) goto done;
    char source[64];
    snprintf(source,sizeof source,"/proc/self/fd/%d",fd);
    if (mkdir(target,0700) || mount(source,target,NULL,MS_BIND,NULL)) goto done;
    result=mount(NULL,target,NULL,MS_BIND|MS_REMOUNT|MS_NOSUID|MS_NODEV,NULL);
    if (result) umount(target);
done:
    close(fd);
    return result;
}

// Only the collection sees all three inboxes. A supervised program gets
// just its own platform, even when launched from the combined grid.
#define DIAMOND_COLLECTION_MODULE "/opt/diamond-apk/share/apk-starter/apk_starter/diamond_virtua.py"
#define DIAMOND_COLLECTION_PROFILES(base) { \
    {base "/tmp/diamond-box86", ".diamond-box86"}, \
    {base "/tmp/diamond-android", ".diamond-android"}, \
    {base DIAMOND_WIN_HOME, ".diamond-windows"} }
#define DIAMOND_COLLECTION_INBOXES(base, volume) { \
    {base "/tmp/" volume, "virtua"}, {base "/tmp/" volume, "android"}, \
    {base "/volumes/" volume, "windows"} }

static inline int diamond_bind_inbox(int root, const char *directory, const char *name, bool create) {
    const char *names[] = {name, !strcmp(name,"virtua") ? "games" : NULL};
    for (unsigned i=0;i<2 && names[i];i++) {
        char target[PATH_MAX];
        if (snprintf(target,sizeof target,"%s/%s",directory,names[i]) >= (int)sizeof target) return -1;
        if (!strcmp(name,"windows")) return diamond_bind_windows(root,target,create);
        if (diamond_bind_directory(root,names[i],target,false,create && !i) &&
            strcmp(name,"android") &&
            mount(NULL,target,NULL,MS_BIND|MS_REMOUNT|MS_RDONLY|MS_NOSUID|MS_NODEV,NULL)) return -1;
    }
    return 0;
}

// Pin one card across all profiles, including when mounted on demand.
static inline int diamond_bind_sd_library(const char *scratch,uid_t owner,
                                    const struct diamond_sd_profile *profiles,size_t count,
                                    const struct diamond_sd_profile *inbox,size_t inboxes) {
    int card=diamond_sd_mounted_root();
    bool private_mount=false;
    if(card==-2)return -1;
    if(card<0){card=diamond_sd_unmounted_root(scratch);private_mount=card>=0;}
    if(card<0)return -1;
    size_t bound=0;
    while(bound<count && !diamond_bind_sd_profile(card,profiles[bound].target,owner,profiles[bound].name))
        ++bound;
    int result=bound==count?0:-1;
    for (size_t i=0; !result && i<inboxes; ++i)
        result=diamond_bind_inbox(card,inbox[i].target,inbox[i].name,true);
    int saved=errno;
    close(card);
    if(private_mount&&umount(scratch)){result=-1;saved=errno;}
    if(result)while(bound)umount(profiles[--bound].target);
    errno=saved;return result;
}
static inline int diamond_bind_sd_profiles(const char *scratch,uid_t owner,
                                    const struct diamond_sd_profile *profiles,size_t count,
                                    const struct diamond_sd_profile *inbox) {
    return diamond_bind_sd_library(scratch,owner,profiles,count,inbox,inbox ? 1 : 0);
}
static int diamond_bind_sd_environment(const char *target,const char *scratch,uid_t owner,const char *name) {
    const struct diamond_sd_profile profile={target,name};
    return diamond_bind_sd_profiles(scratch,owner,&profile,1,NULL);
}
static inline int diamond_bind_android_sd(const char *target,const char *scratch,uid_t owner) {
    return diamond_bind_sd_environment(target,scratch,owner,".diamond-android");
}
static inline int diamond_bind_box86_sd(const char *target,const char *scratch,uid_t owner) {
    return diamond_bind_sd_environment(target,scratch,owner,".diamond-box86");
}
#endif
