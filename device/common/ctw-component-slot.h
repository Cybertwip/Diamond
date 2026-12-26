/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#ifndef DIAMOND_CTW_COMPONENT_SLOT_H
#define DIAMOND_CTW_COMPONENT_SLOT_H
#include <linux/loop.h>
#include "ctw-components.h"
#define DIAMOND_CTW_COMPONENTS 1

static int cmp_priority(const char *slug) {
    for (int i=0; i<CMP_GROUPS; ++i)
        if (!strcmp(slug,cmp_groups[i].slug)) return i;
    return CMP_GROUPS;
}

static int cmp_order(const void *a, const void *b) {
    int diff = cmp_priority(a) - cmp_priority(b);
    return diff ? diff : strcmp(a,b);
}

/* Enumerate only one level. Reopen "." to avoid sharing the directory offset
 * between the J13 probe, preflight and install passes. */
static int cmp_folders(int media, char (*names)[64]) {
    int fd = openat(media,".",CMP_DIR);
    if (fd < 0) return -1;
    DIR *d = fdopendir(fd);
    if (!d) { close(fd); return -1; }
    int count = 0;
    for (;;) {
        errno = 0;
        struct dirent *e = readdir(d);
        if (!e) { if (errno) count = -1; break; }
        if (!cmp_slug(e->d_name)) continue;
        int sub = openat(media,e->d_name,CMP_DIR);
        struct stat st;
        int found = sub >= 0 && !fstatat(sub,"component.ctw",&st,AT_SYMLINK_NOFOLLOW);
        if (sub >= 0) close(sub);
        /* A truncated runtime folder must fail verification before any
         * dependent application can be installed. */
        if (!found && cmp_priority(e->d_name) == CMP_GROUPS) continue;
        if ((found && !S_ISREG(st.st_mode)) || count >= CMP_MAX) { count = -1; break; }
        if (!names) { count = 1; break; }
        strcpy(names[count++],e->d_name);
    }
    closedir(d);
    if (names && count > 1) qsort(names,count,sizeof names[0],cmp_order);
    return count;
}

static int ctw_components_present(int media) {
    return cmp_folders(media,NULL);
}

/* The J13 slot is an already verified regular file, the others are checked
 * partition or bounded loop nodes. Detach before touching either tag sector. */
static int cmp_mounted(struct cmp_stream *s, int fd, const char *device, const char *slug,
                       uint64_t high, int write) {
    int loop = -1, result = -1;
    char point[] = "/run/.cmp-XXXXXX";
    if (!mkdtemp(point)) return -1;
    if (!device) {
        device = "/dev/loop0";
        loop = open(device,O_RDWR|O_NOFOLLOW|O_CLOEXEC);
        if (loop < 0 || ioctl(loop,LOOP_SET_FD,fd)) goto out;
    }
    unsigned long flags = MS_NODEV | MS_NOSUID | MS_NOEXEC | MS_NOATIME | (write ? 0 : MS_RDONLY);
    if (!mount(device,point,"ext4",flags,write ? NULL : "noload")) {
        int root = open(point,CMP_DIR);
        if (root >= 0) {
            result = cmp_process(s,root,slug,high,write);
            close(root);
        }
        if (umount(point)) result = -2;
    }
    if (loop >= 0 && ioctl(loop,LOOP_CLR_FD,0)) result = -2;
out:
    if (loop >= 0) close(loop);
    rmdir(point);
    return result;
}

static void cmp_put64(unsigned char *at, uint64_t value) {
    for (unsigned i=0; i<8; ++i) at[i] = (unsigned char)(value >> (8*i));
}

static int cmp_sector(int fd, int block, unsigned char sector[512], off_t offset) {
    unsigned char check[512];
    return ctw3_io(fd,sector,512,offset,1) || ctw3_sync(fd,block) ||
           ctw3_io(fd,check,512,offset,0) || memcmp(sector,check,512);
}

/* Maintain the maximum installed version in DMAPP003, so a later full
 * update cannot roll back any component. Individual floors live on ext4.
 * A power cut pins the exact component digest until it can be retried. */
static int cmp_one(struct cmp_stream *s, int fd, const char *device, const char *slug,
                   unsigned arch, int writable, unsigned char tag[512], unsigned char pending[512]) {
    uint64_t high = ctw3_le(tag+9,8);
    int retry = !memcmp(pending,"DMPEND03",8);
    if (retry && (memcmp(pending+25,"DMCMP001",8) || memcmp(pending+33,s->id,32))) return -2;
    int rc = cmp_mounted(s,fd,device,slug,high,0);
    if (rc < 0) return retry ? -2 : rc;
    if (!rc && !retry) return 0;
    if (!writable) return 1;
    uint64_t next = high > s->image.version ? high : s->image.version;
    if (!retry) {
        memset(pending,0,512);
        memcpy(pending,"DMPEND03",8);
        cmp_put64(pending+8,high);
        /* Full CTW3 recovery accepts the attempted version or any newer
         * image. A sibling installed at the same version may already exist. */
        if (next == high && high == UINT64_MAX) return -1;
        cmp_put64(pending+16,next == high ? high+1 : next);
        pending[24] = arch;
        memcpy(pending+25,"DMCMP001",8);
        memcpy(pending+33,s->id,32);
        memcpy(pending+65,slug,strlen(slug));
        if (cmp_sector(fd,device != NULL,pending,512)) return -2;
    }
    if (rc && cmp_mounted(s,fd,device,slug,high,1) != 1) return -2;
    cmp_put64(tag+9,next);
    if (cmp_sector(fd,device != NULL,tag,0)) return -2;
    memset(pending,0,512);
    return cmp_sector(fd,device != NULL,pending,512) ? -2 : 1;
}

static int ctw_component_slot(int media, int fd, const char *device, unsigned arch,
                              const unsigned char *key, int writable) {
    unsigned char tag[512], pending[512], sb[136];
    char names[CMP_MAX][64] = {{0}};
    int count = cmp_folders(media,names);
    if (count <= 0) return count;
    uint64_t floor = 0;
    if (ctw3_installed(fd,arch,&floor) != 1 || !floor ||
        ctw3_io(fd,tag,sizeof tag,0,0) || memcmp(tag,"DMAPP003",8) ||
        tag[8] != arch || !ctw3_le(tag+9,8) ||
        ctw3_io(fd,pending,sizeof pending,512,0) || ctw3_io(fd,sb,sizeof sb,1024,0) ||
        ctw3_le(sb+56,2) != 0xef53 || ctw3_le(sb+24,4) != 2 ||
        memcmp(sb+120,"DIAMOND_APPS\0\0\0\0",16)) return -1;
    int retry = !memcmp(pending,"DMPEND03",8);
    if (retry) {
        if (memcmp(pending+25,"DMCMP001",8)) return -2;
        int i=0;
        while (i<count && strncmp(names[i],(char *)pending+65,64)) ++i;
        if (i == count) return -2;
        if (i) {
            char first[64];
            memcpy(first,names[i],sizeof first);
            memmove(names+1,names,i*sizeof first);
            memcpy(names[0],first,sizeof first);
        }
    }
    struct cmp_stream s = {.buf = malloc(CTW3_BLOCK)};
    if (!s.buf) return -1;
    int result = 0;
    for (int i=0; i<count; ++i) {
        int dir = openat(media,names[i],CMP_DIR);
        int rc = -1;
        if (dir >= 0) {
            if (!cmp_open(&s,dir,names[i],arch,key))
                rc = cmp_one(&s,fd,device,names[i],arch,writable,tag,pending);
            close(dir);
        }
        fprintf(stderr,"Diamond CTW %s: %s\n",names[i],rc < 0 ? "rejected" :
                !rc ? "already current" : writable ? "installed" : "verified");
        if (rc == -2 || (rc < 0 && retry && i == 0)) { result = -2; break; }
        if (rc < 0 && cmp_priority(names[i]) < CMP_GROUPS) { result = -1; break; }
        if (rc == 1) result = 1;
        else if (rc < 0 && !result) result = -1;
        if (rc == 1 && !writable && retry) break;
    }
    free(s.buf);
    return result;
}
#endif
