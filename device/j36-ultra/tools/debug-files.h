/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#ifndef MIXOS_DEBUG_FILES_H
#define MIXOS_DEBUG_FILES_H
#include <stdint.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <arpa/inet.h>
#include <elf.h>
#include <sys/xattr.h>
#include <sys/statvfs.h>
#include <limits.h>

#include "debug-app.h"
#include "debug-ipc.h"
#include <sys/syscall.h>
struct debug_paths { const char *files, *apps, *launch; };

static int v2_header(int fd, const char *status, uint64_t size)
{
    char h[80];
    int n = snprintf(h, sizeof h, "MIXDBG/2 %s %llu\n", status, (unsigned long long)size);
    return send_all(fd, h, n);
}

static int v2_reply(int fd, const char *status, const char *message)
{
    size_t n = strlen(message);
    return v2_header(fd, status, n) || send_all(fd, message, n);
}

static int receive_exact(int fd, void *data, size_t size)
{
    char *p = data;
    while (size) {
        struct pollfd f = { .fd = fd, .events = POLLIN };
        int ready = poll(&f, 1, 10000);
        if (ready < 0 && errno == EINTR) continue;
        if (ready <= 0 || !(f.revents & POLLIN)) return -1;
        ssize_t n = read(fd, p, size);
        if (n < 0 && (errno == EINTR || errno == EAGAIN)) continue;
        if (n <= 0) return -1;
        p += n; size -= n;
    }
    return 0;
}

static uint32_t checksum(uint32_t crc, const unsigned char *bytes, size_t count)
{
    static uint32_t table[256];
    if (!table[1]) {
        for (unsigned i = 0; i < 256; ++i) {
            uint32_t v = i;
            for (unsigned bit = 0; bit < 8; ++bit) v = (v >> 1) ^ (0xedb88320u & -(v & 1u));
            table[i] = v;
        }
    }
    while (count--) crc = table[(crc ^ *bytes++) & 255] ^ (crc >> 8);
    return crc;
}

static int directory_at(int dir, const char *name, int create)
{
    if (create && mkdirat(dir, name, 0775) && errno != EEXIST) return -1;
    return openat(dir, name, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
}

/* Keep each directory pinned while walking. Apps can write exchange files;
 * they cannot redirect the bridge into the OS or the app install directory. */
static int file_parent(const char *root, char *path, char **leaf, mode_t mode)
{
    int dir = open(root, O_RDONLY | O_DIRECTORY | O_CLOEXEC | O_NOFOLLOW);
    if (dir < 0) return -1;
    char *part;
    unsigned depth = 0;
    while ((part = strsep(&path, "/")) != NULL) {
        if (!debug_component(part) || ++depth > DEBUG_MAX_DEPTH) { errno = EINVAL; break; }
        if (!path) { *leaf = part; return dir; }
        int created = mode && mkdirat(dir, part, mode) == 0;
        if (mode && !created && errno != EEXIST) break;
        int next = directory_at(dir, part, 0);
        if (next < 0) break;
        if (created && fchmod(next, mode)) { int error = errno; close(next); errno = error; break; }
        close(dir); dir = next;
    }
    int error = errno; close(dir); errno = error; return -1;
}

static int arm_application(int fd)
{
    Elf32_Ehdr e;
    struct stat info;
    if (fstat(fd, &info)) return -1;
    if (S_ISREG(info.st_mode) && pread(fd, &e, sizeof e, 0) == sizeof e &&
        !memcmp(e.e_ident, ELFMAG, SELFMAG) && e.e_ident[EI_CLASS] == ELFCLASS32 &&
        e.e_ident[EI_DATA] == ELFDATA2LSB && e.e_machine == EM_ARM && e.e_entry &&
        (e.e_type == ET_EXEC || e.e_type == ET_DYN) && e.e_phentsize == sizeof(Elf32_Phdr) &&
        e.e_phoff >= sizeof e && (uint64_t)e.e_phoff + (uint64_t)e.e_phnum * sizeof(Elf32_Phdr) <= (uint64_t)info.st_size) {
        for (unsigned int i = 0; i < e.e_phnum; i++) {
            Elf32_Phdr ph;
            if (pread(fd, &ph, sizeof ph, (off_t)e.e_phoff + i * sizeof ph) != sizeof ph) break;
            if (ph.p_type == PT_LOAD && (ph.p_flags & PF_X) && ph.p_filesz &&
                (uint64_t)ph.p_offset + ph.p_filesz <= (uint64_t)info.st_size &&
                e.e_entry >= ph.p_vaddr && (uint64_t)e.e_entry < (uint64_t)ph.p_vaddr + ph.p_filesz)
                return 0;
        }
    }
    errno = ENOEXEC;
    return -1;
}

/* Only private, bridge-created app generations are retired here. */
static void remove_app_at(int parent, const char *name)
{
    int dir=directory_at(parent,name,0);
    if (dir<0) { unlinkat(parent,name,0); return; }
    DIR *entries=fdopendir(dir);
    if (!entries) { close(dir); return; }
    struct dirent *ent;
    while ((ent=readdir(entries)))
        if (strcmp(ent->d_name,".") && strcmp(ent->d_name,"..")) remove_app_at(dir,ent->d_name);
    closedir(entries);
    unlinkat(parent,name,AT_REMOVEDIR);
}

/* A verified replacement may stop its own previous instance, including a
 * suspended one. Keep its directory intact until the runner releases it. */
static int lock_installed_app(int old, const char *id, const char *launcher)
{
    if (!flock(old,LOCK_EX|LOCK_NB)) return 0;
    if (errno!=EWOULDBLOCK) return -1;
    char message[80], answer[16];
    snprintf(message,sizeof message,"STOP %s",id);
    struct dashboard_call call={.fd=-1};
    if (dashboard_send(&call,launcher,message)) { errno=EBUSY; return -1; }
    struct pollfd socket={.fd=call.fd,.events=POLLIN};
    int ready=poll(&socket,1,3000);
    ssize_t count=ready>0 ? recv(call.fd,answer,sizeof answer,0) : -1;
    dashboard_close(&call);
    if (count<3 || memcmp(answer,"OK ",3)) { errno=EBUSY; return -1; }
    for (unsigned i=0; i<100; ++i) {
        if (!flock(old,LOCK_EX|LOCK_NB)) return 0;
        if (errno!=EWOULDBLOCK) return -1;
        usleep(50000);
    }
    errno=EBUSY;
    return -1;
}
static int publish_app(int parent, const char *staged, const char *id, const char *launcher)
{
    int old=openat(parent,id,O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_NONBLOCK);
    if (old<0) return errno==ENOENT ? renameat(parent,staged,parent,id) : -1;
    /* A running package can continue to open its assets until its runner exits. */
    int result=lock_installed_app(old,id,launcher);
    if (!result) {
        result=syscall(SYS_renameat2,parent,staged,parent,id,2 /* RENAME_EXCHANGE */);
        if (!result) remove_app_at(parent,staged);
    }
    int error=errno;
    close(old);
    errno=error;
    return result;
}

struct package_upload { char path[PATH_MAX], id[65]; };

static void discard_package(struct package_upload *pkg)
{
    if (*pkg->path) remove_app_at(AT_FDCWD,pkg->path);
    pkg->path[0]=pkg->id[0]=0;
}

static int begin_package(struct package_upload *pkg, const char *apps, const char *id)
{
    if (!app_name(id)) { errno=EINVAL; return -1; }
    discard_package(pkg);
    if (snprintf(pkg->path,sizeof pkg->path,"%s/.mixdbg-pkg-XXXXXX",apps)>=(int)sizeof pkg->path) {
        pkg->path[0]=0; errno=ENAMETOOLONG; return -1;
    }
    if (!mkdtemp(pkg->path)) { pkg->path[0]=0; return -1; }
    strcpy(pkg->id,id);
    return 0;
}

static int commit_package(struct package_upload *pkg, const struct debug_paths *paths, const char *entry)
{
    int dir=directory_at(AT_FDCWD,pkg->path,0);
    if (dir<0) return -1;
    int exe=package_file(dir,entry);
    int error=0;
    if (exe<0 || arm_application(exe) || fchmod(exe,0555) || fsync(exe)) error=errno;
    if (exe>=0) close(exe);
    if (!error) {
        int manifest=openat(dir,DEBUG_ENTRY,O_CREAT|O_EXCL|O_WRONLY|O_CLOEXEC,0444);
        size_t n=strlen(entry);
        /* All files are private until the generation is published. Flush
         * their data and directory entries together before the rename. */
        if (manifest<0 || write(manifest,entry,n)!=(ssize_t)n || fchmod(dir,0755) || syncfs(dir))
            error=errno ? errno : EIO;
        if (manifest>=0) close(manifest);
    }
    close(dir);
    if (!error) {
        int parent=directory_at(AT_FDCWD,paths->apps,0);
        if (parent<0 || publish_app(parent,strrchr(pkg->path,'/')+1,pkg->id,paths->launch)) error=errno;
        else { pkg->path[0]=pkg->id[0]=0; if (fsync(parent)) error=errno; }
        if (parent>=0) close(parent);
    }
    discard_package(pkg);
    errno=error;
    return error ? -1 : 0;
}

static int receive_file(int fd, int parent, const char *leaf, uint64_t size, int app, int staged, const char *launcher)
{
    struct statvfs space;
    if (fstatvfs(parent,&space)==0 && space.f_frsize && size/space.f_frsize+(size%space.f_frsize!=0)>space.f_bavail)
        return v2_reply(fd,"ERR","Not enough free space on the SD card");
    static unsigned serial;
    char tmp[64], buf[32768];
    /* O_TMPFILE keeps interrupted transfers invisible, including when the
     * bridge process is stopped as the user changes USB modes. */
    int out = openat(parent, ".", O_TMPFILE | O_RDWR | O_CLOEXEC, 0600);
    if (out < 0) return v2_reply(fd, "ERR", strerror(errno));
    int disconnected = v2_header(fd, "READY", 0), error = 0;
    uint32_t crc = ~0u, received = 0;
    while (size && !disconnected) {
        size_t n = size < sizeof buf ? (size_t)size : sizeof buf;
        if (receive_exact(fd, buf, n)) { disconnected = 1; break; }
        if (!error) {
            size_t pos = 0;
            while (pos < n) {
                ssize_t wrote = write(out, buf + pos, n - pos);
                if (wrote < 0 && errno == EINTR) continue;
                if (wrote <= 0) { error = wrote < 0 ? errno : EIO; break; }
                pos += wrote;
            }
        }
        crc = checksum(crc, (unsigned char *)buf, n);
        size -= n;
    }
    if (!disconnected && receive_exact(fd, &received, sizeof received)) disconnected = 1;
    if (!disconnected && !error && ntohl(received) != ~crc) error = EBADMSG;
    if (!disconnected && !error && app && arm_application(out)) error = errno;
    if (!disconnected && !error) {
        if (fchmod(out, app ? 0555 : 0644) || (!staged && fsync(out))) error = errno;
        else {
            snprintf(tmp, sizeof tmp, ".mixdbg-%ld-%u", (long)getpid(), ++serial);
            char proc_fd[48];
            snprintf(proc_fd, sizeof proc_fd, "/proc/self/fd/%d", out);
            if (linkat(AT_FDCWD, proc_fd, parent, tmp, AT_SYMLINK_FOLLOW)) error = errno;
            else {
                if (app ? publish_app(parent,tmp,leaf,launcher) : renameat(parent, tmp, parent, leaf)) { error = errno; unlinkat(parent, tmp, 0); }
                else if (!staged && fsync(parent)) error = errno;
            }
        }
    }
    close(out);
    return disconnected ? -1 : v2_reply(fd, error ? "ERR" : "OK", error ? strerror(error) : "");
}

static int send_file(int fd, int parent, const char *name)
{
    int in = openat(parent, name, O_RDONLY | O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK);
    if (in < 0) return v2_reply(fd, "ERR", strerror(errno));
    struct stat st;
    if (fstat(in, &st) || !S_ISREG(st.st_mode)) { close(in); return v2_reply(fd, "ERR", "Expected a regular file"); }
    int failed = v2_header(fd, "OK", st.st_size);
    off_t left = st.st_size;
    unsigned char buf[32768];
    uint32_t crc = ~0u;
    while (left && !failed) {
        ssize_t n = read(in, buf, left < (off_t)sizeof buf ? (size_t)left : sizeof buf);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0 || send_all(fd, (char *)buf, n)) { failed = 1; break; }
        crc = checksum(crc, buf, n); left -= n;
    }
    close(in);
    crc = htonl(~crc);
    return failed ? -1 : send_all(fd, (char *)&crc, sizeof crc);
}

static int dashboard_query(int fd, const char *path, const char *message, int legacy)
{
    struct dashboard_call call = { .fd = -1 };
    if (dashboard_send(&call,path,message)) return v2_reply(fd,"ERR",strerror(errno));
    struct pollfd p = { .fd = call.fd, .events = POLLIN };
    char answer[8192];
    ssize_t n=-1;
    if (poll(&p,1,2500)>0) n=recv(call.fd,answer,sizeof answer-1,0);
    int error=errno;
    dashboard_close(&call);
    if (n<=0) return v2_reply(fd,"ERR",strerror(n<0 && error ? error : ETIMEDOUT));
    answer[n]=0;
    if (legacy && !strcmp(answer,"queued")) return v2_reply(fd,"OK","queued");
    if (n>=3 && !memcmp(answer,"OK ",3)) return v2_header(fd,"OK",n-3) || send_all(fd,answer+3,n-3);
    return v2_reply(fd,"ERR",answer);
}

extern size_t crypto_hash_sha256_statebytes(void);
extern int crypto_hash_sha256_init(void *);
extern int crypto_hash_sha256_update(void *,const unsigned char *,unsigned long long);
extern int crypto_hash_sha256_final(void *,unsigned char *);

static int matches_digest(int fd,const char *hex)
{
    static const char attr[]="user.mixos.sha256";
    static const char alphabet[]="0123456789abcdef";
    unsigned char digest[32],block[32768];
    char text[64];
    struct stat st;
    if (fstat(fd,&st) || !S_ISREG(st.st_mode)) return 0;
    if (fgetxattr(fd,attr,text,sizeof text)!=sizeof text) {
        void *state=malloc(crypto_hash_sha256_statebytes());
        if (!state) return 0;
        crypto_hash_sha256_init(state);
        ssize_t n;
        while ((n=read(fd,block,sizeof block))!=0) {
            if (n<0 && errno==EINTR) continue;
            if (n<0) { free(state); return 0; }
            crypto_hash_sha256_update(state,block,(size_t)n);
        }
        crypto_hash_sha256_final(state,digest);
        free(state);
        for (size_t i=0;i<sizeof digest;i++) {
            text[2*i]=alphabet[digest[i]>>4]; text[2*i+1]=alphabet[digest[i]&15];
        }
        (void)fsetxattr(fd,attr,text,sizeof text,0);
    }
    return !memcmp(text,hex,sizeof text);
}

static int reuse_entry(int fd,const struct debug_paths *paths,struct package_upload *pkg,char *args,int current)
{
    char *path=strchr(args,' ');
    if (!path || path-args!=64 || strspn(args,"0123456789abcdef")!=64)
        return v2_reply(fd,"ERR","Invalid file digest");
    *path++=0;
    const char *id=current ? path : pkg->id;
    if (!app_name(id)) return v2_reply(fd,"ERR","Invalid application ID");
    int apps=directory_at(AT_FDCWD,paths->apps,0);
    int previous=apps<0 ? -1 : directory_at(apps,id,0);
    if (apps>=0) close(apps);
    int old=previous<0 ? -1 : current ?
        openat(previous,".mixdbg-manifest",O_RDONLY|O_CLOEXEC|O_NOFOLLOW) : package_file(previous,path);
    if (previous>=0) close(previous);
    int match=old>=0 && matches_digest(old,args);
    if (match && !current) {
        char *leaf=NULL;
        int parent=file_parent(pkg->path,path,&leaf,0755);
        char source[48];
        snprintf(source,sizeof source,"/proc/self/fd/%d",old);
        match=parent>=0 && !linkat(AT_FDCWD,source,parent,leaf,AT_SYMLINK_FOLLOW);
        if (parent>=0) close(parent);
    }
    if (old>=0) close(old);
    return v2_reply(fd,"OK",match ? "yes" : "no");
}

static int transfer(int fd, char *command, const struct debug_paths *paths, struct package_upload *pkg)
{
    char *args = strchr(command,' ');
    if (!args) return v2_reply(fd,"ERR","Missing argument");
    *args++=0;
    if (!strcmp(command,"SPACE")) {
        if (!*pkg->path || strcmp(args,pkg->id)) return v2_reply(fd,"ERR","No matching package upload");
        struct statvfs space;
        if (statvfs(pkg->path,&space) || !space.f_frsize) return v2_reply(fd,"ERR","Cannot read SD capacity");
        char info[64];
        snprintf(info,sizeof info,"%llu %lu",(unsigned long long)space.f_bavail,(unsigned long)space.f_frsize);
        return v2_reply(fd,"OK",info);
    }
    if (!strcmp(command,"CURRENT") || !strcmp(command,"REUSE"))
        return reuse_entry(fd,paths,pkg,args,!strcmp(command,"CURRENT"));
    if (!strcmp(command,"MANIFEST")) {
        char *end;
        errno=0;
        unsigned long long size=strtoull(args,&end,10);
        if (*args<'0' || *args>'9' || errno || *end!=' ' || !*pkg->id || strcmp(end+1,pkg->id))
            return v2_reply(fd,"ERR","Invalid package manifest");
        int parent=directory_at(AT_FDCWD,pkg->path,0);
        if (parent<0) return v2_reply(fd,"ERR",strerror(errno));
        int rc=receive_file(fd,parent,".mixdbg-manifest",size,0,1,paths->launch);
        close(parent);
        return rc;
    }
    if (!strcmp(command,"BEGIN") || !strcmp(command,"COMMIT")) {
        int rc=!strcmp(command,"BEGIN") ? begin_package(pkg,paths->apps,args) :
            commit_package(pkg,paths,args);
        return v2_reply(fd,rc ? "ERR" : "OK",rc ? strerror(errno) : "");
    }
    if (!strcmp(command,"RUN") || !strcmp(command,"START") || !strcmp(command,"STARTV")) {
        char *arguments=!strcmp(command,"STARTV") ? strchr(args,' ') : NULL;
        if (arguments) *arguments=0;
        if (!app_name(args)) return v2_reply(fd,"ERR","Invalid application ID");
        int apps=directory_at(AT_FDCWD,paths->apps,0);
        int app=apps<0 ? -1 : openat(apps,args,O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_NONBLOCK);
        if (apps>=0) close(apps);
        char entry[1024];
        int exe=app<0 ? -1 : installed_executable(app,entry,sizeof entry);
        int ok=exe>=0 && !arm_application(exe);
        if (app>=0) close(app);
        if (exe>=0) close(exe);
        if (!ok) return v2_reply(fd,"ERR","Application is missing or invalid");
        if (arguments) *arguments=' ';
        if (!strcmp(command,"RUN")) return dashboard_query(fd,paths->launch,args,1);
        args[-1]=' ';
        return dashboard_query(fd,paths->launch,command,0);
    }
    if (!strcmp(command,"APPSTATUS") || !strcmp(command,"STOP")) {
        if (!app_name(args)) return v2_reply(fd,"ERR","Invalid application ID");
        args[-1]=' ';
        return dashboard_query(fd,paths->launch,command,0);
    }
    if (!strcmp(command,"LOG")) { args[-1]=' '; return dashboard_query(fd,paths->launch,command,0); }
    int app=!strcmp(command,"INSTALL"), get=!strcmp(command,"GET");
    int package=!strcmp(command,"PPUT") || !strcmp(command,"PDIR");
    int mkdir_cmd=!strcmp(command,"MKDIR") || !strcmp(command,"PDIR");
    if (!app && !get && !mkdir_cmd && !package && strcmp(command,"PUT"))
        return v2_reply(fd,"ERR","Unknown transfer command");
    if (package && !*pkg->path) return v2_reply(fd,"ERR","No package upload in progress");
    uint64_t size=0;
    if (!get && !mkdir_cmd) {
        char *end;
        errno=0;
        if (*args<'0' || *args>'9') return v2_reply(fd,"ERR","Invalid byte count");
        size=strtoull(args,&end,10);
        if (errno || size>INT64_MAX || *end!=' ') return v2_reply(fd,"ERR","Invalid byte count");
        args=end+1;
    }
    if (app && !app_name(args)) return v2_reply(fd,"ERR","Invalid application ID");
    const char *root=package ? pkg->path : app ? paths->apps : paths->files;
    mode_t mode=package || app ? 0755 : 02770;
    char *leaf=NULL;
    int parent=file_parent(root,args,&leaf,get ? 0 : mode);
    if (parent<0) return v2_reply(fd,"ERR",strerror(errno));
    int rc;
    if (mkdir_cmd) {
        int dir=directory_at(parent,leaf,1);
        int error=dir<0 || fchmod(dir,mode) || (!package && fsync(parent)) ? errno : 0;
        if (dir>=0) close(dir);
        rc=v2_reply(fd,error ? "ERR" : "OK",error ? strerror(error) : "");
    } else rc=get ? send_file(fd,parent,leaf) : receive_file(fd,parent,leaf,size,app,package,paths->launch);
    close(parent);
    return rc;
}
#endif
