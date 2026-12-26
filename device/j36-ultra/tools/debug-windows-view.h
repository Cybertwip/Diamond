/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#ifndef DIAMOND_DEBUG_WINDOWS_VIEW_H
#define DIAMOND_DEBUG_WINDOWS_VIEW_H

#include "debug-app.h"
#include <dirent.h>
#include <stdio.h>
#include <sys/mount.h>
#include <sys/syscall.h>

/* Keep the launcher out of the mixed deployment store. The private ext4
 * store owns both trees. Link files from complete Windows generations
 * only, so games and their assets consume no additional data blocks. */
#define WINDOWS_VIEW ".windows"
#define WINDOWS_MOUNT "/volumes/Installed"

static inline int view_directory(int parent, const char *name)
{
    return openat(parent,name,O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC);
}

/* Only private, bridge-created app generations are retired here. */
static inline void remove_app_at(int parent, const char *name)
{
    int dir=view_directory(parent,name);
    if (dir<0) { unlinkat(parent,name,0); return; }
    DIR *entries=fdopendir(dir);
    if (!entries) { close(dir); return; }
    struct dirent *ent;
    while ((ent=readdir(entries)))
        if (strcmp(ent->d_name,".") && strcmp(ent->d_name,"..")) remove_app_at(dir,ent->d_name);
    closedir(entries);
    unlinkat(parent,name,AT_REMOVEDIR);
}

static inline int link_windows_files(int from, int to, unsigned depth)
{
    if (depth>=DEBUG_MAX_DEPTH) { errno=ELOOP; return -1; }
    int fd=view_directory(from,".");
    if (fd<0) return -1;
    DIR *dir=fdopendir(fd);
    if (!dir) { close(fd); return -1; }
    int result=-1;
    for (;;) {
        errno=0;
        struct dirent *ent=readdir(dir);
        if (!ent) { result=errno ? -1 : 0; break; }
        const char *name=ent->d_name;
        if (!strcmp(name,".") || !strcmp(name,"..")) continue;
        struct stat st;
        if (fstatat(from,name,&st,AT_SYMLINK_NOFOLLOW)) break;
        if (S_ISREG(st.st_mode)) {
            if (linkat(from,name,to,name,0)) break;
        } else if (S_ISDIR(st.st_mode)) {
            if (mkdirat(to,name,0755)) break;
            int src=view_directory(from,name), dst=view_directory(to,name);
            int failed=src<0 || dst<0 || link_windows_files(src,dst,depth+1);
            if (src>=0) close(src);
            if (dst>=0) close(dst);
            if (failed) break;
        } else { errno=EINVAL; break; }
    }
    closedir(dir);
    return result;
}

static inline int windows_view_open(int apps)
{
    struct stat st;
    if (fstat(apps,&st)) return -1;
    if (st.st_uid!=geteuid() || (st.st_mode&0022)) { errno=EACCES; return -1; }
    if (mkdirat(apps,WINDOWS_VIEW,0755) && errno!=EEXIST) return -1;
    int view=view_directory(apps,WINDOWS_VIEW);
    if (view<0) return -1;
    if (fstat(view,&st) || st.st_uid!=geteuid() || (st.st_mode&0022)) {
        close(view);
        errno=EACCES;
        return -1;
    }
    return view;
}

/* Caller serializes publication with the mount-time scan on the view fd. */
static inline int windows_view_update(int apps, int view, const char *id)
{
    int source=view_directory(apps,id);
    if (source<0 || debug_package_kind(source)!=DEBUG_APP_WINDOWS) {
        if (source>=0) close(source);
        remove_app_at(view,id);
        return 0;
    }
    int old=view_directory(view,id), result=0;
    struct stat before,after;
    if (old>=0 && !fstatat(old,DEBUG_ENTRY,&before,AT_SYMLINK_NOFOLLOW) &&
        !fstatat(source,DEBUG_ENTRY,&after,AT_SYMLINK_NOFOLLOW) &&
        before.st_dev==after.st_dev && before.st_ino==after.st_ino) goto done;
    remove_app_at(view,".new");
    if (mkdirat(view,".new",0755)) { result=-1; goto done; }
    int stage=view_directory(view,".new");
    result=stage<0 ? -1 : link_windows_files(source,stage,0);
    if (stage>=0) close(stage);
    if (!result) {
        if (old<0) result=renameat(view,".new",view,id);
        else {
            result=syscall(SYS_renameat2,view,".new",view,id,2 /* RENAME_EXCHANGE */);
            if (!result) remove_app_at(view,".new");
            else if (errno==ENOSYS || errno==EINVAL || errno==EOPNOTSUPP) {
                remove_app_at(view,id);
                result=renameat(view,".new",view,id);
            }
        }
    }
    if (result) remove_app_at(view,".new");
done:
    if (old>=0) close(old);
    close(source);
    return result;
}

/* Only retire a complete Windows deployment matching the tile the user
 * confirmed. USB transfers, direct debug launches and Wine all take leases. */
static inline int windows_uninstall(int apps, const char *id, unsigned long long generation)
{
    if (!app_name(id)) return -1;
    int view=windows_view_open(apps);
    if (view<0) return -1;
    int source=-1, tile=-1, result=-1;
    struct stat marker, visible;
    if (flock(view,LOCK_EX|LOCK_NB)) goto done;
    source=view_directory(apps,id);
    tile=view_directory(view,id);
    if (source<0 || tile<0 || flock(source,LOCK_EX|LOCK_NB) || flock(tile,LOCK_EX|LOCK_NB) ||
        debug_package_kind(source)!=DEBUG_APP_WINDOWS ||
        fstatat(source,DEBUG_ENTRY,&marker,AT_SYMLINK_NOFOLLOW) || !S_ISREG(marker.st_mode) ||
        fstatat(tile,DEBUG_ENTRY,&visible,AT_SYMLINK_NOFOLLOW) ||
        marker.st_dev!=visible.st_dev || marker.st_ino!=visible.st_ino || marker.st_ino!=generation)
        goto done;
    /* Withdraw both names before releasing any files. A failed second
     * rename can be rolled back without exposing a partially deleted app. */
    if (renameat(apps,id,apps,".removing")) goto done;
    if (renameat(view,id,view,".removing")) {
        renameat(apps,".removing",apps,id);
        goto done;
    }
    remove_app_at(view,".removing");
    remove_app_at(apps,".removing");
    result=0;
done:
    if (tile>=0) close(tile);
    if (source>=0) close(source);
    close(view);
    return result;
}

static inline void bind_windows_view(const char *target)
{
    int apps=view_directory(AT_FDCWD,DEBUG_APPS);
    if (apps<0) return; /* USB deployments are optional. */
    int view=windows_view_open(apps);
    if (view<0) { close(apps); return; }
    /* Populate deployments made before the launcher supported USB installs. */
    if (!flock(view,LOCK_EX)) {
        DIR *entries=fdopendir(apps);
        if (entries) {
            struct dirent *ent;
            while ((ent=readdir(entries))) {
                if (!app_name(ent->d_name)) continue;
                int old=view_directory(view,ent->d_name);
                if (old<0 || !flock(old,LOCK_EX|LOCK_NB))
                    windows_view_update(apps,view,ent->d_name);
                if (old>=0) close(old);
            }
            closedir(entries);
        } else close(apps);
        flock(view,LOCK_UN);
    } else close(apps);
    char source[64];
    snprintf(source,sizeof source,"/proc/self/fd/%d",view);
    if (!mkdir(target,0755) && !mount(source,target,NULL,MS_BIND,NULL) &&
        mount(NULL,target,NULL,MS_BIND|MS_REMOUNT|MS_RDONLY|MS_NODEV|MS_NOSUID,NULL))
        umount(target);
    close(view);
}
#endif
