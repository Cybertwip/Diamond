/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
// The J13's SD service has exclusive access to ext4 via fuse2fs.
// Acquire the lease before cloning mounts. The parent holds it until
// the app and its children have exited, including when the app parks.
#ifndef DIAMOND_J13_SD_H
#define DIAMOND_J13_SD_H
#include "../../common/share-inbox.h"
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

#endif
