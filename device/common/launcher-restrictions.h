/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#ifndef DIAMOND_LAUNCHER_RESTRICTIONS_H
#define DIAMOND_LAUNCHER_RESTRICTIONS_H
#include <errno.h>
#include <limits.h>
#include <linux/capability.h>
#include <linux/securebits.h>
#include <mntent.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/prctl.h>
#include <sys/utsname.h>

// Older tablet kernels predate no_new_privs. All supervised app processes
// require nosuid on every mount visible inside the chroot, an empty
// capability bounding set and the locked NOROOT securebit. Check these
// again after exec before starting Wine. Other kernels require NNP.
static inline bool diamond_legacy_mounts(void) {
    struct utsname kernel;
    if (uname(&kernel) || strcmp(kernel.release,"3.4.0+")) return false;
    FILE *info=fopen("/proc/self/mountinfo","re");
    if (!info) return false;
    char *line=NULL;
    size_t size=0;
    bool root=false, safe=true;
    while (getline(&line,&size,info)>0) {
        char path[PATH_MAX], flags[512];
        if (sscanf(line,"%*u %*u %*s %*s %4095s %511s",path,flags)!=2 ||
            !hasmntopt(&(struct mntent){.mnt_opts=flags},"nosuid")) { safe=false; break; }
        if (!strcmp(path,"/")) root=true;
    }
    safe=safe && root && feof(info) && !ferror(info);
    free(line);
    fclose(info);
    return safe;
}

static inline bool diamond_legacy_restrictions(bool apply) {
    if (!diamond_legacy_mounts()) return false;
    for (unsigned cap=0;;cap++) {
        int present=prctl(PR_CAPBSET_READ,cap,0,0,0);
        if (present<0) {
            if (errno!=EINVAL || cap<=CAP_SETPCAP) return false;
            break;
        }
        if (present && (!apply || prctl(PR_CAPBSET_DROP,cap,0,0,0) ||
                        prctl(PR_CAPBSET_READ,cap,0,0,0)!=0)) return false;
    }
    const int locked=SECBIT_NOROOT|SECBIT_NOROOT_LOCKED;
    if (apply && prctl(PR_SET_SECUREBITS,locked,0,0,0)) return false;
    int bits=prctl(PR_GET_SECUREBITS,0,0,0,0);
    return bits>=0 && (bits&locked)==locked;
}
#endif
