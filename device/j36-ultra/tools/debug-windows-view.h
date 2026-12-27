/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#ifndef DIAMOND_DEBUG_WINDOWS_VIEW_H
#define DIAMOND_DEBUG_WINDOWS_VIEW_H

#include "debug-app.h"
#include <dirent.h>
#include <stdio.h>
#include <stdint.h>
#include <stdlib.h>
#include <sys/mount.h>
#include <sys/syscall.h>

/* Keep Wine out of the mixed deployment store. This view has its own
 * directories. Only the immutable files of a complete upload are shared. */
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

/* Wine can extract beside its EXE and change its own output. The sticky
 * bit keeps the guest from renaming or replacing bridge-owned files or
 * directories. Never chown a file hard-linked to the original upload.
 * For an older view walk only directories named by the original package,
 * never a guest-created path. Mark the root ready last so retries are safe. */
#define WINDOWS_GUEST_GID 65534
#define WINDOWS_DIR_MODE 01775
static inline int prepare_windows_files(int from, int to, unsigned depth, int create)
{
    if (depth>=DEBUG_MAX_DEPTH) { errno=ELOOP; return -1; }
    struct stat parent;
    if (fstat(to,&parent) || parent.st_uid!=geteuid()) { errno=EPERM; return -1; }
    if (!create && parent.st_gid==WINDOWS_GUEST_GID &&
        (parent.st_mode&07777)==WINDOWS_DIR_MODE) return 0;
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
        if (st.st_uid!=geteuid() || (st.st_mode&0022)) { errno=EPERM; break; }
        if (S_ISREG(st.st_mode)) {
            if (create && linkat(from,name,to,name,0)) break;
        } else if (S_ISDIR(st.st_mode)) {
            if (create && mkdirat(to,name,0755)) break;
            int src=view_directory(from,name), dst=view_directory(to,name);
            int failed=src<0 || dst<0 || prepare_windows_files(src,dst,depth+1,create);
            if (src>=0) close(src);
            if (dst>=0) close(dst);
            if (failed) break;
        } else { errno=EINVAL; break; }
    }
    closedir(dir);
    if (!result && geteuid()==0 &&
        (fchown(to,(uid_t)-1,WINDOWS_GUEST_GID) || fchmod(to,WINDOWS_DIR_MODE))) return -1;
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

#define VIRTUA_ICON_MAX (4 * 1024 * 1024)

/* Power Engine stages the selected project image in Content, and its
 * Virtua player places icon.png beside the executable. Publish one image
 * under a fixed name. Never follow a directory or file link into game data. */
static inline int virtua_link_icon(int dir,const char *name,int stage)
{
    struct stat image;
    if (dir<0 || fstatat(dir,name,&image,AT_SYMLINK_NOFOLLOW) ||
        !S_ISREG(image.st_mode) || image.st_size<=0 || image.st_size>VIRTUA_ICON_MAX) return 0;
    return !linkat(dir,name,stage,"icon.png",0);
}

/* The exported self-contained ELF ends with a ZIP. Power Engine stores
 * icon.png as the first entry, uncompressed. Inspect just that record and
 * its local header, never unpack the player or trust an archive path. */
static inline uint32_t virtua_u32(const unsigned char *p)
{
    return p[0] | ((uint32_t)p[1]<<8) | ((uint32_t)p[2]<<16) | ((uint32_t)p[3]<<24);
}

static inline void virtua_player_icon(int fd,int stage)
{
    struct stat st;
    unsigned char tail[22], entry[46+8], local[30+8];
    if (fstat(fd,&st) || !S_ISREG(st.st_mode) || st.st_size<128 || st.st_size>512*1024*1024 ||
        pread(fd,tail,sizeof tail,st.st_size-22)!=sizeof tail || memcmp(tail,"PK\005\006",4) ||
        virtua_u32(tail+4) || tail[20] || tail[21]) return;
    off_t index=virtua_u32(tail+16);
    if (index<64 || index>st.st_size-22-(off_t)sizeof entry ||
        virtua_u32(tail+12)!=(uint32_t)(st.st_size-22-index) ||
        pread(fd,entry,sizeof entry,index)!=sizeof entry || memcmp(entry,"PK\001\002",4) ||
        (entry[8]&1) || entry[10] || entry[11] || entry[28]!=8 || entry[29] ||
        memcmp(entry+46,"icon.png",8)) return;
    uint32_t size=virtua_u32(entry+24);
    off_t pos=virtua_u32(entry+42);
    if (size<24 || size>VIRTUA_ICON_MAX || virtua_u32(entry+20)!=size ||
        pos<64 || pos>index-(off_t)sizeof local ||
        pread(fd,local,sizeof local,pos)!=sizeof local || memcmp(local,"PK\003\004",4) ||
        memcmp(local+6,entry+8,4) || local[26]!=8 || local[27] || memcmp(local+30,"icon.png",8)) return;
    pos+=sizeof local+local[28]+256u*local[29];
    if (pos>index-(off_t)size) return;
    unsigned char *data=malloc(size);
    if (!data) return;
    if (pread(fd,data,size,pos)==(ssize_t)size && !memcmp(data,"\211PNG\r\n\032\n\0\0\0\rIHDR",16)) {
        int out=openat(stage,"icon.png",O_CREAT|O_EXCL|O_WRONLY|O_CLOEXEC|O_NOFOLLOW,0444);
        if (out>=0) {
            if (write(out,data,size)!=(ssize_t)size || fchmod(out,0444)) unlinkat(stage,"icon.png",0);
            close(out);
        }
    }
    free(data);
}

static inline void virtua_view_icon(int source,int stage,int single)
{
    if (single) {virtua_player_icon(source,stage); return;}
    if (virtua_link_icon(source,"icon.png",stage)) return;
    int bin=view_directory(source,"bin");
    if (bin>=0) {
        int found=virtua_link_icon(bin,"icon.png",stage);
        close(bin);
        if (found) return;
    }
    int content=view_directory(source,"Content");
    if (virtua_link_icon(content,"PowerGameIcon.png",stage)) {close(content);return;}
    char name[1024];
    int exe=installed_executable(source,name,sizeof name);
    if (exe>=0) {virtua_player_icon(exe,stage);close(exe);}
    if (content>=0) {
        (void)virtua_link_icon(content,"icon.png",stage);
        close(content);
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
        if (faccessat(old,"icon.png",F_OK,AT_SYMLINK_NOFOLLOW) && errno==ENOENT)
            virtua_view_icon(source,old,single);
        goto done;
    }
    remove_app_at(view,".new");
    if (mkdirat(view,".new",0755)) {result=-1;goto done;}
    int stage=view_directory(view,".new");
    result=stage<0 || (single ? single_file_marker(stage,&stamp,1) : linkat(source,DEBUG_ENTRY,stage,DEBUG_ENTRY,0));
    if (!result && !single) virtua_view_title(source,stage);
    if (!result) virtua_view_icon(source,stage,single);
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
        before.st_dev==after.st_dev && before.st_ino==after.st_ino) {
        result=prepare_windows_files(source,old,0,0);
        goto done;
    }
    remove_app_at(view,".new");
    if (mkdirat(view,".new",0755)) { result=-1; goto done; }
    int stage=view_directory(view,".new");
    result=stage<0 ? -1 : prepare_windows_files(source,stage,0,1);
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

/* Pin only the selected Windows generation. A running installer and its
 * output must stay together even if a USB transfer starts before Wine does.
 * No guest-supplied path below the package ID is used as a mount source. */
static inline int windows_launch_view(int apps,const char *id,int package)
{
    if (!app_name(id)) { errno=EINVAL; return -1; }
    int view=windows_view_open(apps);
    if (view<0) return -1;
    int original=-1,tile=-1,rc=-1;
    struct stat marker,requested,current;
    if (flock(view,LOCK_EX|LOCK_NB)) goto done;
    original=view_directory(apps,id);
    if (original<0 || debug_package_kind(original)!=DEBUG_APP_WINDOWS ||
        fstatat(original,DEBUG_ENTRY,&marker,AT_SYMLINK_NOFOLLOW) ||
        !S_ISREG(marker.st_mode) || marker.st_uid!=geteuid() || (marker.st_mode&0022)) goto done;
    if (package>=0 && (fstat(package,&requested) || fstat(original,&current) ||
        current.st_dev!=requested.st_dev || current.st_ino!=requested.st_ino)) {
        errno=ESTALE; goto done;
    }
    tile=view_directory(view,id);
    if (tile<0 || !same_deployment(tile,&marker,0,NULL)) {
        if (tile>=0 && flock(tile,LOCK_EX|LOCK_NB)) goto done;
        if (windows_view_update(apps,view,id)) goto done;
        if (tile>=0) close(tile);
        tile=view_directory(view,id);
    }
    if (tile<0 || flock(tile,LOCK_SH|LOCK_NB) || !same_deployment(tile,&marker,0,NULL) ||
        prepare_windows_files(original,tile,0,0)) goto done;
    rc=tile;
done: ;
    int error=errno;
    if (rc<0 && tile>=0) close(tile);
    if (original>=0) close(original);
    close(view);
    errno=error;
    return rc;
}

static inline int windows_lease_for_id(const char *id,int package)
{
    int apps=view_directory(AT_FDCWD,DEBUG_APPS);
    if (apps<0) return -1;
    int tile=windows_launch_view(apps,id,package);
    int error=errno;
    close(apps);
    errno=error;
    return tile;
}

static inline int mount_deployment(int view,const char *target,unsigned long flags)
{
    char source[64];
    snprintf(source,sizeof source,"/proc/self/fd/%d",view);
    if (mkdir(target,0755) || mount(source,target,NULL,MS_BIND,NULL)) return -1;
    if (!mount(NULL,target,NULL,MS_BIND|MS_REMOUNT|MS_NODEV|MS_NOSUID|flags,NULL)) return 0;
    int error=errno;
    umount(target);
    errno=error;
    return -1;
}

/* The returned CLOEXEC descriptor is the supervisor's lease. Guests
 * launched from an inbox or Wine's C: drive need no USB catalog scan. */
static inline int bind_windows_entry(const char *target,const char *entry,int *lease)
{
    if (strncmp(entry,WINDOWS_MOUNT "/",sizeof(WINDOWS_MOUNT))) return 0;
    const char *name=entry+sizeof(WINDOWS_MOUNT);
    const char *slash=strchr(name,'/');
    char id[65],dest[PATH_MAX];
    if (!slash || !slash[1] || (size_t)(slash-name)>=sizeof id) { errno=EINVAL; return -1; }
    memcpy(id,name,slash-name);
    id[slash-name]=0;
    if (!app_name(id) || snprintf(dest,sizeof dest,"%s/%s",target,id)>=(int)sizeof dest) {
        errno=EINVAL; return -1;
    }
    int tile=windows_lease_for_id(id,-1);
    if (tile<0) return -1;
    if (mkdir(target,0755) || mount_deployment(tile,dest,0)) {
        int error=errno; close(tile); errno=error; return -1;
    }
    *lease=tile;
    return 0;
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
    if (art>=0) {
        (void)mount_deployment(art,native,MS_RDONLY);
        close(art);
    }
    /* The legacy standalone catalog runs Wine in its own namespace. The
     * unified picker only reads this view and dispatches a separate guest. */
    (void)mount_deployment(view,target,native ? MS_RDONLY : 0);
    close(view);
}
#endif
