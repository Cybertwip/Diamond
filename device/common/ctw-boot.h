/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
/* Called synchronously in the boot ramdisk, before any apps filesystem is
 * mounted. All external media remain read-only, including during retries. */
#ifndef DIAMOND_CTW_BOOT_H
#define DIAMOND_CTW_BOOT_H
#include <dirent.h>
#include <stdio.h>
#include <sys/mount.h>
#include <sys/ioctl.h>
#include <sys/sysmacros.h>
#include "ctw-engine.h"
#include "ctw-component-slot.h"

#if CTW_BOARD == 3
#include "../joinet-j13/ctw-slots.h"
#endif

static int ctw_attr(const char *node, const char *attr, char *value, size_t size) {
    char path[192];
    if (snprintf(path, sizeof path, "/sys/class/block/%s/%s", node, attr) >= (int)sizeof path) return -1;
    int fd = open(path, O_RDONLY|O_CLOEXEC);
    if (fd < 0) return -1;
    ssize_t count = read(fd, value, size - 1);
    close(fd);
    if (count <= 0 || (size_t)count >= size-1) return -1;
    value[count] = 0;
    if (value[count-1]=='\n') value[count-1] = 0;
    return 0;
}

static int ctw_node(const char *node, char path[96]) {
    struct stat st;
    unsigned maj, min;
    char numbers[48];
    if (strlen(node) > 64 || strchr(node, '/') ||
        ctw_attr(node, "dev", numbers, sizeof numbers) ||
        sscanf(numbers, "%u:%u", &maj, &min) != 2) return -1;
    snprintf(path, 96, "/dev/%.64s", node);
    return lstat(path, &st) || !S_ISBLK(st.st_mode) || st.st_rdev != makedev(maj,min) ? -1 : 0;
}

#if CTW_BOARD == 1
/* Only the captured non-removable MMC with both GPT entries is eligible.
 * The last 2 MiB of boot belongs to the persistent console. */
static int ctw_pixi_match(const char *node, const char *start, const char *size, const char *name) {
    char value[1024];
    if (ctw_attr(node,"start",value,sizeof value) || strcmp(value,start) ||
        ctw_attr(node,"size",value,sizeof value) || strcmp(value,size) ||
        ctw_attr(node,"uevent",value,sizeof value)) return 0;
    const char *match = strstr(value,name);
    if (!match) return 0;
    const char end = match[strlen(name)];
    return end == '\0' || end == '\n';
}

static int ctw_pixi_slots(char paths[2][96]) {
    DIR *dir = opendir("/sys/class/block");
    if (!dir) return -1;
    int matches = 0;
    struct dirent *entry;
    while ((entry = readdir(dir))) {
        char *disk = entry->d_name, type[24], boot[48], apps[48];
        if (strncmp(disk,"mmcblk",6) || !disk[6] || strlen(disk)>16 ||
            disk[6+strspn(disk+6,"0123456789")] ||
            ctw_attr(disk,"device/type",type,sizeof type) || strcmp(type,"MMC") ||
            ctw_attr(disk,"removable",type,sizeof type) || strcmp(type,"0")) continue;
        snprintf(boot,sizeof boot,"%.16sp23",disk);
        snprintf(apps,sizeof apps,"%.16sp25",disk);
        if (ctw_pixi_match(boot,"400480","65536","\nPARTNAME=boot") &&
            ctw_pixi_match(apps,"531552","4194304","\nPARTNAME=system") &&
            !ctw_node(boot, paths[1]) && !ctw_node(apps, paths[0])) ++matches;
    }
    closedir(dir);
    return matches == 1 ? 0 : -1;
}
#endif

#if CTW_BOARD != 3
static int ctw_slot(int media, int kind, const char *path, uint64_t version) {
    const uint64_t capacity = kind == CTW3_APPS ?
        (CTW_BOARD == 1 ? 2048ULL : 1712ULL) << 20 :
        (CTW_BOARD == 1 ? 32ULL : 9ULL) << 20;
    const uint64_t reserve = (CTW_BOARD == 1 && kind == CTW3_BOOT) ? 2ULL<<20 : 0;
    uint64_t actual = 0, bytes = 0;
    if (kind == CTW3_APPS) {
        /* A full manifest left on the card must not hide newer components.
         * Probe against the installed apps version, then recheck on the
         * validated writable slot before changing anything. */
        version = 0;
        if (ctw_components_present(media) == 1) {
            int probe = open(path, O_RDONLY|O_CLOEXEC|O_NOFOLLOW);
            if (probe < 0) return -1;
            int installed = ctw3_installed(probe, CTW_ARCH, &version);
            close(probe);
            if (installed < 0) return -1;
        }
    }
    int result = ctw3_check(media, CTW_BOARD, CTW_ARCH, kind, version, release_key, &bytes);
    int components = !result && kind == CTW3_APPS && ctw_components_present(media) == 1;
    if (components) result = 1;
    if (result != 1) return result;
    if (bytes > capacity - reserve) return -1;
    /* ext4 itself acquires the exclusive block-device claim for file updates. */
    int fd = open(path, O_RDWR|O_CLOEXEC|O_NOFOLLOW|(components ? 0 : O_EXCL));
    if (fd < 0) return -1;
    struct stat st;
    result = -1;
    /* J36 init bounds the loop to the installed layout. A signed update
     * cannot grant itself the additional space on a stock installation. */
    if (!fstat(fd, &st) && S_ISBLK(st.st_mode) &&
        !ioctl(fd, _IOR(0x12,114,size_t), &actual) &&
        (actual == capacity || (CTW_BOARD == 2 && kind == CTW3_APPS && actual == (1200ULL << 20))) &&
        bytes <= actual - reserve &&
        (kind != CTW3_APPS || ctw3_installed(fd, CTW_ARCH, &version) >= 0)) {
        result = components ? ctw_component_slot(media,fd,path,CTW_ARCH,release_key,1) :
                 ctw3_apply(media,fd,actual - reserve,0,CTW_BOARD,CTW_ARCH,kind,version,release_key);
    }
    if (close(fd) && result == 1) result = -2;
    return result;
}
#endif

/* Return SD before USB. Never scan a non-removable eMMC, loop or NAND. */
static int ctw_medium(const char *name) {
    char sys[128], disk[65], type[24];
    if (strlen(name)>64 || name[0]=='.') return 0;
    snprintf(sys,sizeof sys,"/sys/class/block/%.64s",name);
    char *physical = realpath(sys,NULL);
    if (!physical) return 0;
    int usb = 0;
    for (char *p = physical; (p = strstr(p,"/usb")); ) {
        p += 4;
        size_t digits = strspn(p,"0123456789");
        if (digits && p[digits]=='/') { usb = 1; break; }
    }
    free(physical);
    if (usb) return 2;
    if (strncmp(name,"mmcblk",6)) return 0;
    size_t len = 6+strspn(name+6,"0123456789");
    if (len == 6 || (name[len] && (name[len]!='p' || !name[len+1] ||
        name[len+1+strspn(name+len+1,"0123456789")]))) return 0;
    memcpy(disk,name,len);
    disk[len] = 0;
    return !ctw_attr(disk,"device/type",type,sizeof type) && !strcmp(type,"SD") ? 1 : 0;
}

static int ctw_versions(const char *path, unsigned long long *version) {
    FILE *f = fopen(path,"r");
    if (!f) return -1;
    char extra;
    int valid = fscanf(f,"%llu %c",version,&extra) == 1 && *version;
    fclose(f);
    return valid ? 0 : -1;
}

enum { CTW_APPS_READY=10, CTW_RESTART=11, CTW_INCOMPLETE=20 };
static int ctw_scan(const char *apps, const char *boot) {
    unsigned long long version = 0;
    if (ctw_versions("/etc/diamond-ctw-version",&version)) return 1;
#if CTW_BOARD == 1
    char paths[2][96];
    if (ctw_pixi_slots(paths)) return 1;
    apps = paths[0]; boot = paths[1];
#elif CTW_BOARD == 3
    (void)apps; (void)boot;
#endif
    static const char *const fs[] = {"vfat", "exfat", "ext4", "ntfs3"};
    char point[] = "/run/ctw-XXXXXX";
    if (!mkdtemp(point)) return 1;
    int result = 0;
    for (int source = 1; !result && source <= 2; ++source) {
        DIR *dir = opendir("/sys/class/block");
        if (!dir) break;
        struct dirent *entry;
        while (!result && (entry = readdir(dir))) {
            char path[96];
            if (ctw_medium(entry->d_name)!=source || ctw_node(entry->d_name,path)) continue;
            unsigned i;
            for (i=0; i<sizeof fs / sizeof fs[0]; i++) {
                if (!mount(path,point,fs[i],MS_RDONLY|MS_NODEV|MS_NOSUID|MS_NOEXEC|MS_NOATIME,
                           !strcmp(fs[i],"ext4") ? "noload" : NULL)) break;
            }
            if (i == sizeof fs / sizeof fs[0]) continue;
            int root = open(point,O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC);
            int media = root<0 ? -1 : openat(root,"update",O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC);
            if (media >= 0) {
                for (int kind=CTW3_APPS; kind<=CTW3_BOOT; ++kind) {
#if CTW_BOARD == 3
                    int applied = j13_apply(media,kind,version,release_key);
#else
                    int applied = ctw_slot(media,kind,kind==CTW3_APPS ? apps : boot,version);
#endif
                    fprintf(stderr,"Diamond CTW %s on %s: %s\n",kind==CTW3_APPS ? "apps" : "boot",
                            path,applied==1 ? "installed" : applied ? "rejected" : "nothing newer");
                    if (applied == -2) { result=CTW_INCOMPLETE; break; }
                    if (applied == 1) result=kind==CTW3_BOOT ? CTW_RESTART : CTW_APPS_READY;
                }
                close(media);
            }
            if (root >= 0) close(root);
            if (umount(point)) { if (!result) result=1; break; }
        }
        closedir(dir);
    }
    rmdir(point);
    return result;
}
#endif
