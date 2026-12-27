/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#ifndef DIAMOND_DEBUG_WINDOWS_VIEW_H
#define DIAMOND_DEBUG_WINDOWS_VIEW_H

#include "debug-app.h"
#include <dirent.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/mount.h>
#include <sys/syscall.h>

/* Keep the launcher out of the mixed deployment store. The private ext4
 * store owns both trees. Link files from complete Windows generations
 * only, so games and their assets consume no additional data blocks. */
#define WINDOWS_VIEW ".windows"
#define WINDOWS_MOUNT "/volumes/Installed"
#define VIRTUA_VIEW ".virtua"
#define VIRTUA_MOUNT "/volumes/Virtua"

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

static inline int app_view_open(int apps,const char *name)
{
    struct stat st;
    if (fstat(apps,&st)) return -1;
    if (st.st_uid!=geteuid() || (st.st_mode&0022)) { errno=EACCES; return -1; }
    if (mkdirat(apps,name,0755) && errno!=EEXIST) return -1;
    int view=view_directory(apps,name);
    if (view<0) return -1;
    if (fstat(view,&st) || st.st_uid!=geteuid() || (st.st_mode&0022)) {
        close(view);
        errno=EACCES;
        return -1;
    }
    return view;
}

static inline int windows_view_open(int apps) { return app_view_open(apps,WINDOWS_VIEW); }

/* Export one bounded JSON string, never an entire settings file (which may
 * include licensing or online configuration). The unprivileged reader decodes
 * escapes and validates the title. Match literal top-level keys only. */
#define VIRTUA_TITLE ".mixdbg-title"
static inline const char *view_string_end(const char *p)
{
    while (*++p) {
        if (*p=='"') return p+1;
        if ((unsigned char)*p<' ') break;
        if (*p=='\\' && !*++p) break;
    }
    return NULL;
}

static inline const char *view_title_literal(const char *json,const char *field,size_t *size)
{
    const char *p=json+strspn(json," \t\r\n"), *value=NULL;
    if (*p!='{') return NULL;
    int depth=1;
    for (++p; *p; ++p) {
        if (*p=='{' || *p=='[') ++depth;
        else if (*p=='}' || *p==']') {
            if (!--depth) return *p=='}' && !p[1+strspn(p+1," \t\r\n")] ? value : NULL;
        } else if (*p=='"') {
            const char *end=view_string_end(p);
            if (!end) return NULL;
            if (depth==1 && (size_t)(end-p)==strlen(field)+2 && !memcmp(p+1,field,strlen(field))) {
                const char *colon=end+strspn(end," \t\r\n");
                if (*colon==':') {
                    const char *start=colon+1+strspn(colon+1," \t\r\n");
                    if (value || *start!='"' || !(end=view_string_end(start))) return NULL;
                    *size=(size_t)(end-start);
                    if (*size<=2 || *size>2048) return NULL;
                    value=start;
                }
            }
            p=end-1;
        }
    }
    return NULL;
}

static inline void virtua_view_title(int source,int stage)
{
    static const char *const metadata[][2]={
        {"manifest.json","title"}, {"Content/game.settings","gameName"}, {"game.settings","gameName"}
    };
    for (size_t i=0;i<sizeof metadata/sizeof *metadata;++i) {
        int fd=package_file(source,metadata[i][0]);
        if (fd<0) continue;
        struct stat st;
        if (fstat(fd,&st) || !S_ISREG(st.st_mode) || st.st_size<=0 || st.st_size>65536) {
            close(fd);
            continue;
        }
        size_t length=(size_t)st.st_size, n=0;
        char *data=malloc(length+1);
        const char *title=NULL;
        if (data && read(fd,data,length)==(ssize_t)length && !memchr(data,0,length)) {
            data[length]=0;
            title=view_title_literal(data,metadata[i][1],&n);
        }
        close(fd);
        if (title) {
            int out=openat(stage,VIRTUA_TITLE,O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW|O_CLOEXEC,0444);
            if (out>=0) {
                if (write(out,title,n)!=(ssize_t)n || fchmod(out,0444)) unlinkat(stage,VIRTUA_TITLE,0);
                close(out);
            }
        }
        int found=title!=NULL;
        free(data);
        if (found) break;
    }
}

/* Older INSTALL and current single-file deployments have no directory
 * marker. Publish an identity record instead of linking the binary. */
static inline int single_file_marker(int tile,const struct stat *st,int create)
{
    char expected[128], actual[128];
    int len=snprintf(expected,sizeof expected,"single %llu %llu %lld %ld",
        (unsigned long long)st->st_dev,(unsigned long long)st->st_ino,
        (long long)st->st_ctim.tv_sec,(long)st->st_ctim.tv_nsec);
    if (len<0 || (size_t)len>=sizeof expected) return -1;
    int fd=openat(tile,DEBUG_ENTRY,O_NOFOLLOW|O_CLOEXEC|O_NONBLOCK|
                  (create ? O_WRONLY|O_CREAT|O_EXCL : O_RDONLY),0444);
    if (fd<0) return -1;
    int failed=create ? write(fd,expected,(size_t)len)!=len :
        (read(fd,actual,sizeof actual)!=len || memcmp(actual,expected,(size_t)len));
    close(fd);
    return failed ? -1 : 0;
}

static inline int same_deployment(int tile,const struct stat *source,int single,unsigned long long *generation)
{
    struct stat visible;
    if (fstatat(tile,DEBUG_ENTRY,&visible,AT_SYMLINK_NOFOLLOW) || !S_ISREG(visible.st_mode)) return 0;
    if (generation) *generation=visible.st_ino;
    return single ? !single_file_marker(tile,source,0) :
        visible.st_dev==source->st_dev && visible.st_ino==source->st_ino;
}

/* A native deployment is always started by ID through the existing package
 * verifier. Publish just the generation marker, title and optional art, never
 * expose game data or executable files to the collection. Serialized by
 * the same view lock as a platform change during a USB deployment. */
static inline int virtua_view_update(int apps,int view,const char *id)
{
    int source=openat(apps,id,O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_NONBLOCK);
    struct stat stamp;
    int single=source>=0 && !fstat(source,&stamp) && S_ISREG(stamp.st_mode);
    if (source<0 || debug_package_kind(source)!=DEBUG_APP_LINUX ||
        (!single && (fstatat(source,DEBUG_ENTRY,&stamp,AT_SYMLINK_NOFOLLOW) || !S_ISREG(stamp.st_mode)))) {
        if (source>=0) close(source);
        remove_app_at(view,id);
        return 0;
    }
    int old=view_directory(view,id), result=0;
    if (old>=0 && same_deployment(old,&stamp,single,NULL)) {
        /* Upgrade previously published tiles without requiring a redeploy. */
        if (!single && faccessat(old,VIRTUA_TITLE,F_OK,AT_SYMLINK_NOFOLLOW) && errno==ENOENT)
            virtua_view_title(source,old);
        goto done;
    }
    remove_app_at(view,".new");
    if (mkdirat(view,".new",0755)) {result=-1;goto done;}
    int stage=view_directory(view,".new");
    result=stage<0 || (single ? single_file_marker(stage,&stamp,1) : linkat(source,DEBUG_ENTRY,stage,DEBUG_ENTRY,0));
    if (!result && !single) virtua_view_title(source,stage);
    struct stat image;
    if (!result && !single && !fstatat(source,"icon.png",&image,AT_SYMLINK_NOFOLLOW) &&
        S_ISREG(image.st_mode) && image.st_size>0 && image.st_size<=2*1024*1024)
        if (linkat(source,"icon.png",stage,"icon.png",0)) perror("Virtua app icon");
    if (stage>=0) close(stage);
    if (!result) {
        if (old<0) result=renameat(view,".new",view,id);
        else {
            result=syscall(SYS_renameat2,view,".new",view,id,2);
            if (result && (errno==ENOSYS || errno==EINVAL || errno==EOPNOTSUPP)) {
                remove_app_at(view,id);
                result=renameat(view,".new",view,id);
            }
        }
    }
    remove_app_at(view,".new");
done:
    if (old>=0) close(old);
    close(source);
    return result;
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

/* Only retire a complete deployment matching the tile the user
 * confirmed. USB transfers, direct debug launches and Wine all take leases. */
static inline int deployment_uninstall(int apps, const char *id, unsigned long long generation,
                                       enum debug_app_kind kind)
{
    if (!app_name(id)) return -1;
    int lock=windows_view_open(apps);
    if (lock<0) return -1;
    int view=kind==DEBUG_APP_WINDOWS ? lock : app_view_open(apps,VIRTUA_VIEW);
    if (view<0) {close(lock);return -1;}
    int source=-1, tile=-1, result=-1;
    struct stat marker;
    unsigned long long current;
    if (flock(lock,LOCK_EX|LOCK_NB)) goto done;
    source=openat(apps,id,O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_NONBLOCK);
    tile=view_directory(view,id);
    if (source<0 || tile<0 || flock(source,LOCK_EX|LOCK_NB) || flock(tile,LOCK_EX|LOCK_NB) ||
        debug_package_kind(source)!=kind || fstat(source,&marker)) goto done;
    int single=S_ISREG(marker.st_mode);
    if ((!single && (fstatat(source,DEBUG_ENTRY,&marker,AT_SYMLINK_NOFOLLOW) || !S_ISREG(marker.st_mode))) ||
        !same_deployment(tile,&marker,single,&current) || current!=generation) goto done;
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
    if (lock!=view) close(lock);
    close(view);
    return result;
}

static inline int windows_uninstall(int apps,const char *id,unsigned long long generation)
{
    return deployment_uninstall(apps,id,generation,DEBUG_APP_WINDOWS);
}

static inline void bind_deployment_view(int view,const char *target)
{
    char source[64];
    snprintf(source,sizeof source,"/proc/self/fd/%d",view);
    if (!mkdir(target,0755) && !mount(source,target,NULL,MS_BIND,NULL) &&
        mount(NULL,target,NULL,MS_BIND|MS_REMOUNT|MS_RDONLY|MS_NODEV|MS_NOSUID,NULL))
        umount(target);
    close(view);
}

static inline void bind_app_views(const char *target,const char *native)
{
    int apps=view_directory(AT_FDCWD,DEBUG_APPS);
    if (apps<0) return; /* USB deployments are optional. */
    int view=windows_view_open(apps);
    if (view<0) { close(apps); return; }
    int art=native ? app_view_open(apps,VIRTUA_VIEW) : -1;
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
                if (art>=0) (void)virtua_view_update(apps,art,ent->d_name);
            }
            closedir(entries);
        } else close(apps);
        flock(view,LOCK_UN);
    } else close(apps);
    if (art>=0) bind_deployment_view(art,native);
    bind_deployment_view(view,target);
}
#endif
