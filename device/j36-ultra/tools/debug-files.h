/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#ifndef DIAMOND_DEBUG_FILES_H
#define DIAMOND_DEBUG_FILES_H
#include <stdint.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <arpa/inet.h>
#include <elf.h>
#include <sys/xattr.h>
#include <sys/statvfs.h>
#include <limits.h>
#include <time.h>

#include "debug-app.h"
#include "debug-windows-view.h"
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
    /* Limit each payload block independently. After an interrupted upload,
     * later host probes are still binary data and cannot renew its deadline. */
    struct timespec start, now;
    if (clock_gettime(CLOCK_MONOTONIC, &start)) return -1;
    char *p = data;
    int flags = fcntl(fd, F_GETFL);
    if (flags < 0) return -1;
    while (size) {
        if (clock_gettime(CLOCK_MONOTONIC, &now)) return -1;
        int64_t remaining = (10 - (int64_t)(now.tv_sec - start.tv_sec)) * 1000000000
                            + start.tv_nsec - now.tv_nsec;
        if (remaining <= 0) { errno = ETIMEDOUT; return -1; }
        /* Drain immediately available CDC data in one syscall per read.
         * The tablet bridge can supply a blocking descriptor, which must
         * still wait for poll before reading. */
        if (flags & O_NONBLOCK) {
            ssize_t n = read(fd, p, size);
            if (n > 0) { p += n; size -= n; continue; }
            if (n < 0 && errno == EINTR) continue;
            if (!n || errno != EAGAIN) return -1;
        }
        struct pollfd f = { .fd = fd, .events = POLLIN };
        int ready = poll(&f, 1, (int)((remaining + 999999) / 1000000));
        if (ready < 0 && errno == EINTR) continue;
        if (ready < 0) return -1;
        if (!ready) { errno = ETIMEDOUT; return -1; }
        if ((f.revents & (POLLHUP | POLLERR | POLLNVAL)) || !(f.revents & POLLIN)) {
            errno = EIO;
            return -1;
        }
        if (flags & O_NONBLOCK) continue;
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
#ifdef DIAMOND_BOX64
    if (debug_native_arm64(fd)) return 0;
#endif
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

static unsigned le16(const unsigned char *p) { return p[0] | (unsigned)p[1]<<8; }
static uint32_t le32(const unsigned char *p) { return le16(p) | (uint32_t)le16(p+2)<<16; }

/* Sanity-check the transport type only. The isolated Android runtime still
 * owns parsing, signature/app identity policy, and installation. Do not
 * unpack or execute any guest content in the privileged USB process. */
static int apk_application(int fd, int bundle)
{
    struct stat st;
    unsigned char local[4], tail[65557], c[46], name[19];
    if (fstat(fd,&st) || !S_ISREG(st.st_mode) || st.st_size<22 || st.st_size>(off_t)(1u<<29) ||
        pread(fd,local,sizeof local,0)!=sizeof local || memcmp(local,"PK\003\004",4)) goto invalid;
    size_t size=(size_t)(st.st_size<(off_t)sizeof tail ? st.st_size : (off_t)sizeof tail);
    off_t tail_at=st.st_size-(off_t)size;
    if (pread(fd,tail,size,tail_at)!=(ssize_t)size) goto invalid;
    for (size_t at=size-22;; --at) {
        const unsigned char *e=tail+at;
        if (!memcmp(e,"PK\005\006",4) && at+22+le16(e+20)==size && !le16(e+4) &&
            !le16(e+6) && le16(e+8)==le16(e+10) && le16(e+10)<=16384) {
            uint64_t off=le32(e+16), end=off+le32(e+12);
            if (end>(uint64_t)tail_at+at) goto invalid;
            int manifest=0, base=0;
            for (unsigned i=0;i<le16(e+10);i++) {
                if (off+sizeof c>end || pread(fd,c,sizeof c,(off_t)off)!=sizeof c ||
                    memcmp(c,"PK\001\002",4)) goto invalid;
                uint64_t next=off+sizeof c+le16(c+28)+le16(c+30)+le16(c+32);
                if (next>end) goto invalid;
                if (le16(c+28)==sizeof name && pread(fd,name,sizeof name,(off_t)(off+sizeof c))==sizeof name &&
                    !memcmp(name,"AndroidManifest.xml",sizeof name)) manifest++;
                if (le16(c+28)==8 && pread(fd,name,8,(off_t)(off+sizeof c))==8 &&
                    !memcmp(name,"base.apk",8)) base++;
                off=next;
            }
            if (off==end && (bundle ? (base==1 && !manifest) : manifest==1)) return 0;
            goto invalid;
        }
        if (!at) break;
    }
invalid:
    errno=ENOEXEC; return -1;
}

static int windows_application(int fd)
{
#ifdef DIAMOND_BOX64
    return diamond_debug_windows_pe32(fd);
#else
    unsigned char dos[64], coff[26];
    struct stat st;
    if (fstat(fd,&st) || !S_ISREG(st.st_mode) || pread(fd,dos,sizeof dos,0)!=sizeof dos ||
        memcmp(dos,"MZ",2)) goto invalid;
    uint32_t offset=le32(dos+60);
    if (offset<sizeof dos || offset>(1u<<20) || pread(fd,coff,sizeof coff,offset)!=sizeof coff ||
        memcmp(coff,"PE\0\0",4) || le16(coff+4)!=0x014c || !le16(coff+6) || le16(coff+6)>96 ||
        le16(coff+20)<96 || (le16(coff+22)&0x2002)!=2 || le16(coff+24)!=0x10b ||
        (uint64_t)offset+24u+le16(coff+20)+40u*le16(coff+6)>(uint64_t)st.st_size) goto invalid;
    return 0;
invalid:
    errno=ENOEXEC; return -1;
#endif
}

static int application_kind(const char *name,enum debug_app_kind kind,int fd)
{
    if (kind==DEBUG_APP_LINUX) return arm_application(fd);
    const char *extension=strrchr(name,'.');
    if (extension && kind==DEBUG_APP_APK && !strcasecmp(extension,".apk")) return apk_application(fd,0);
    if (extension && kind==DEBUG_APP_APK && !strcasecmp(extension,".apkm")) return apk_application(fd,1);
    if (extension && kind==DEBUG_APP_WINDOWS && !strcasecmp(extension,".exe")) return windows_application(fd);
    errno=ENOEXEC; return -1;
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
/* On kernels predating renameat2, keep a recoverable old generation until
 * the verified new directory has been published. Only the store owner runs
 * this, under the same exclusive directory lock as package uploads. */
static int recover_app(int parent, const char *backup)
{
    const char *id=backup+sizeof(".mixdbg-old-")-1;
    if (!app_name(id)) { errno=EINVAL; return -1; }
    struct stat st;
    if (fstatat(parent,id,&st,AT_SYMLINK_NOFOLLOW)==0) {
        remove_app_at(parent,backup);
        return 0;
    }
    return errno==ENOENT ? renameat(parent,backup,parent,id) : -1;
}

static int replace_app_legacy(int parent, const char *staged, const char *id)
{
    char backup[96];
    snprintf(backup,sizeof backup,".mixdbg-old-%s",id);
    if (renameat(parent,id,parent,backup)) return -1;
    if (fsync(parent) || renameat(parent,staged,parent,id)) {
        int error=errno;
        (void)recover_app(parent,backup);
        errno=error;
        return -1;
    }
    if (fsync(parent)) return -1;
    remove_app_at(parent,backup);
    return 0;
}

static int publish_generation(int parent, const char *staged, const char *id, const char *launcher)
{
    int old=openat(parent,id,O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_NONBLOCK);
    if (old<0) return errno==ENOENT ? renameat(parent,staged,parent,id) : -1;
    /* A running package can continue to open its assets until its runner exits. */
    int result=lock_installed_app(old,id,launcher);
    if (!result) {
        result=syscall(SYS_renameat2,parent,staged,parent,id,2 /* RENAME_EXCHANGE */);
        if (!result) remove_app_at(parent,staged);
        else if (errno==ENOSYS || errno==EINVAL || errno==EOPNOTSUPP)
            result=replace_app_legacy(parent,staged,id);
    }
    int error=errno;
    close(old);
    errno=error;
    return result;
}

static int publish_app(int parent, const char *staged, const char *id, const char *launcher)
{
    int incoming=view_directory(parent,staged);
    int windows=incoming>=0 && debug_package_kind(incoming)==DEBUG_APP_WINDOWS;
    if (incoming>=0) close(incoming);
    int view=windows ? windows_view_open(parent) : view_directory(parent,WINDOWS_VIEW);
    if (view<0) return windows ? -1 : publish_generation(parent,staged,id,launcher);
    if (flock(view,LOCK_EX)) { close(view); return -1; }
    int old=view_directory(view,id), result=-1;
    if (old<0 || !flock(old,LOCK_EX|LOCK_NB)) {
        result=publish_generation(parent,staged,id,launcher);
        if (!result) {
            if (windows || old>=0) result=windows_view_update(parent,view,id);
            int art=view_directory(parent,VIRTUA_VIEW);
            if (art>=0) {
                (void)virtua_view_update(parent,art,id);
                close(art);
            }
        }
    }
    int error=errno;
    if (old>=0) close(old);
    close(view);
    errno=error;
    return result;
}

struct package_upload {
    char path[PATH_MAX], id[65];
    enum debug_app_kind kind;
#ifdef DIAMOND_DEPLOY_LAN
    pid_t data_pid;
    int data_fd;
    char owner[65], signature[65], digest[65];
    void *hash;
    int part, has_progress;
    uint64_t offset, length;
#endif
};

#ifdef DIAMOND_DEPLOY_LAN
static void close_data_pipe(struct package_upload *pkg)
{
    if (pkg->data_pid <= 0) return;
    close(pkg->data_fd);
    /* This child only relays authenticated bytes and owns no staging files. */
    kill(pkg->data_pid, SIGKILL);
    while (waitpid(pkg->data_pid, NULL, 0) < 0 && errno == EINTR) {}
    pkg->data_pid=0;
    pkg->data_fd=-1;
}

static int open_data_pipe(int fd, struct package_upload *pkg, const char *id)
{
    if (!*pkg->path || strcmp(pkg->id,id))
        return v2_reply(fd,"ERR","No matching package upload");
    close_data_pipe(pkg);
    int fds[2];
    if (pipe2(fds,O_CLOEXEC)) return v2_reply(fd,"ERR","LAN data unavailable");
    pid_t parent=getpid(), child=fork();
    if (!child) {
        if (prctl(PR_SET_PDEATHSIG,SIGKILL) || getppid()!=parent ||
            dup2(fds[1],STDOUT_FILENO)<0) _exit(1);
        execl(UPDATE_CLIENT,"diamond-ota","deploy-data",(char *)NULL);
        _exit(1);
    }
    close(fds[1]);
    if (child < 0) {
        close(fds[0]);
        return v2_reply(fd,"ERR","LAN data unavailable");
    }
    pkg->data_pid=child;
    pkg->data_fd=fds[0];
    uint16_t length;
    char offer[2048];
    if (receive_exact(pkg->data_fd,&length,sizeof length) || !length ||
        ntohs(length) > sizeof offer || receive_exact(pkg->data_fd,offer,ntohs(length))) {
        close_data_pipe(pkg);
        return v2_reply(fd,"ERR","LAN data unavailable");
    }
    return v2_header(fd,"OK",ntohs(length)) || send_all(fd,offer,ntohs(length));
}
#endif

static void discard_package(struct package_upload *pkg)
{
#ifdef DIAMOND_DEPLOY_LAN
    close_data_pipe(pkg);
    if (pkg->hash) {
        close(pkg->part);
        free(pkg->hash);
        pkg->hash=NULL;
    }
    pkg->signature[0]=0;
    pkg->offset=0;
    pkg->has_progress=0;
#endif
    if (*pkg->path) remove_app_at(AT_FDCWD,pkg->path);
    pkg->path[0]=pkg->id[0]=0;
    pkg->kind=DEBUG_APP_LINUX;
}

static int begin_package(struct package_upload *pkg, const char *apps, const char *id, enum debug_app_kind kind)
{
    if (!app_name(id)) { errno=EINVAL; return -1; }
    discard_package(pkg);
    if (snprintf(pkg->path,sizeof pkg->path,"%s/.mixdbg-pkg-XXXXXX",apps)>=(int)sizeof pkg->path) {
        pkg->path[0]=0; errno=ENAMETOOLONG; return -1;
    }
    if (!mkdtemp(pkg->path)) { pkg->path[0]=0; return -1; }
    strcpy(pkg->id,id);
    pkg->kind=kind;
    return 0;
}

static int commit_package(struct package_upload *pkg, const struct debug_paths *paths, const char *entry)
{
#ifdef DIAMOND_DEPLOY_LAN
    if (pkg->hash) { errno=EBUSY; return -1; }
#endif
    int dir=directory_at(AT_FDCWD,pkg->path,0);
    if (dir<0) return -1;
    int exe=package_file(dir,entry);
    int error=0;
    if (exe<0 || application_kind(entry,pkg->kind,exe) ||
        (pkg->kind==DEBUG_APP_LINUX && fchmod(exe,0555)) || fsync(exe)) error=errno;
    if (exe>=0) close(exe);
    if (!error && pkg->kind!=DEBUG_APP_LINUX) {
        int marker=openat(dir,DEBUG_KIND,O_CREAT|O_EXCL|O_WRONLY|O_NOFOLLOW|O_CLOEXEC,0444);
        const char *kind=pkg->kind==DEBUG_APP_APK ? "apk\n" : "windows\n";
        size_t n=strlen(kind);
        if (marker<0 || write(marker,kind,n)!=(ssize_t)n) error=errno ? errno : EIO;
        if (marker>=0) close(marker);
    }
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

static int receive_file(int fd, int data_fd, int parent, const char *leaf, uint64_t size, int app, int staged, const char *launcher)
{
    struct statvfs space;
    if (fstatvfs(parent,&space)==0 && space.f_frsize && size/space.f_frsize+(size%space.f_frsize!=0)>space.f_bavail)
        return v2_reply(fd,"ERR","Not enough free space on the deployment volume");
    static unsigned serial;
    char tmp[64], buf[32768];
    /* O_TMPFILE keeps interrupted transfers invisible, including when the
     * bridge process is stopped as the user changes USB modes. */
    snprintf(tmp,sizeof tmp,".mixdbg-%ld-%u",(long)getpid(),++serial);
    int out = openat(parent, ".", O_TMPFILE | O_RDWR | O_CLOEXEC, 0600);
    int named=0;
    if (out<0 && (errno==EISDIR || errno==EINVAL || errno==EOPNOTSUPP || errno==ENOSYS)) {
        /* Older ext4 kernels lack O_TMPFILE. The reserved name is never
         * accessible through the protocol and is not the destination. */
        named=1;
        out=openat(parent,tmp,O_CREAT|O_EXCL|O_NOFOLLOW|O_RDWR|O_CLOEXEC,0600);
    }
    if (out < 0) return v2_reply(fd, "ERR", strerror(errno));
    int ready_error = v2_header(fd, "READY", 0);
    int disconnected = ready_error, error = 0;
    uint32_t crc = ~0u, received = 0;
    while (size && !disconnected) {
        size_t n = size < sizeof buf ? (size_t)size : sizeof buf;
        if (receive_exact(data_fd, buf, n)) { disconnected = 1; break; }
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
    if (!disconnected && receive_exact(data_fd, &received, sizeof received)) disconnected = 1;
    if (!disconnected && !error && ntohl(received) != ~crc) error = EBADMSG;
    if (!disconnected && !error && app && arm_application(out)) error = errno;
    if (!disconnected && !error) {
        if (fchmod(out, app ? 0555 : 0644) || (!staged && fsync(out))) error = errno;
        else {
            char proc_fd[48];
            snprintf(proc_fd, sizeof proc_fd, "/proc/self/fd/%d", out);
            if (!named && linkat(AT_FDCWD, proc_fd, parent, tmp, AT_SYMLINK_FOLLOW)) error = errno;
            else {
                if (app ? publish_app(parent,tmp,leaf,launcher) : renameat(parent, tmp, parent, leaf)) { error = errno; unlinkat(parent, tmp, 0); }
                else if (!staged && fsync(parent)) error = errno;
            }
        }
    }
    close(out);
    if (named && (error || disconnected)) unlinkat(parent,tmp,0);
    /* Only a broken data pipe is retryable. A failed USB header has no
     * confirmed command boundary and must terminate this session. */
    if (disconnected && !ready_error && data_fd!=fd) return -2;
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
    int ready=poll(&p,1,2500);
    ssize_t n=ready>0 ? recv(call.fd,answer,sizeof answer-1,0) : ready;
    int error=n<0 ? errno : ETIMEDOUT;
    dashboard_close(&call);
    if (n<=0) return v2_reply(fd,"ERR",strerror(error));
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
    static const char attr[]="user.diamond.sha256";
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
#ifdef DIAMOND_DEPLOY_LAN
    if (!current && *pkg->signature) {
        /* An acknowledged file from this private generation survived a
         * reconnect. Verify it just as we do a previously installed file. */
        int dir=directory_at(AT_FDCWD,pkg->path,0);
        int file=dir<0 ? -1 : package_file(dir,path);
        if (dir>=0) close(dir);
        if (file>=0) {
            int match=matches_digest(file,args);
            close(file);
            if (match) return v2_reply(fd,"OK","yes");
        }
    }
#endif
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

#ifdef DIAMOND_DEPLOY_LAN
#include "debug-resume.h"
#endif

static int transfer(int fd, char *command, const struct debug_paths *paths, struct package_upload *pkg)
{
    char *args = strchr(command,' ');
    if (!args) return v2_reply(fd,"ERR","Missing argument");
    *args++=0;
#ifdef DIAMOND_DEPLOY_LAN
    if (!strcmp(command,"RABORT")) {
        if (!*pkg->signature || strcmp(args,pkg->id)) return v2_reply(fd,"ERR","No matching package upload");
        discard_package(pkg);
        return v2_reply(fd,"OK","");
    }
    if (!strcmp(command,"PBLOB")) return begin_blob(fd,pkg,args);
    if (!strcmp(command,"PEND")) return finish_blob(fd,pkg,args);
    if (!strcmp(command,"CHUNK") || !strcmp(command,"LCHUNK"))
        return receive_chunk(fd,pkg,args,*command=='L');
    if (!strcmp(command,"BEGIN") || !strcmp(command,"BEGINKIND")) discard_package(&paused);
#endif
    if (!strcmp(command,"SPACE")) {
        if (!*pkg->path || strcmp(args,pkg->id)) return v2_reply(fd,"ERR","No matching package upload");
        struct statvfs space;
        if (statvfs(pkg->path,&space) || !space.f_frsize) return v2_reply(fd,"ERR","Cannot read SD capacity");
        char info[64];
        unsigned long long blocks=space.f_bavail;
#ifdef DIAMOND_DEPLOY_LAN
        /* SPACE checks the complete pending file, including its accepted prefix. */
        if (pkg->hash) blocks+=pkg->offset/space.f_frsize;
#endif
        snprintf(info,sizeof info,"%llu %lu",blocks,(unsigned long)space.f_frsize);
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
        int rc=receive_file(fd,fd,parent,".mixdbg-manifest",size,0,1,paths->launch);
        close(parent);
        return rc;
    }
    if (!strcmp(command,"BEGINKIND")) {
        char *id=strchr(args,' ');
        if (!id) return v2_reply(fd,"ERR","Missing application ID");
        *id++=0;
        enum debug_app_kind kind=!strcmp(args,"apk") ? DEBUG_APP_APK :
            !strcmp(args,"windows") ? DEBUG_APP_WINDOWS : DEBUG_APP_INVALID;
        if (kind==DEBUG_APP_INVALID) return v2_reply(fd,"ERR","Unknown application kind");
        int rc=begin_package(pkg,paths->apps,id,kind);
        return v2_reply(fd,rc ? "ERR" : "OK",rc ? strerror(errno) : "");
    }
    if (!strcmp(command,"BEGIN") || !strcmp(command,"COMMIT")) {
        int rc=!strcmp(command,"BEGIN") ? begin_package(pkg,paths->apps,args,DEBUG_APP_LINUX) :
            commit_package(pkg,paths,args);
        return v2_reply(fd,rc ? "ERR" : "OK",rc ? strerror(errno) : "");
    }
    if (!strcmp(command,"RUN") || !strcmp(command,"START") || !strcmp(command,"STARTV") || !strcmp(command,"INSTALLAPK")) {
        int install=!strcmp(command,"INSTALLAPK");
        char *arguments=!strcmp(command,"STARTV") ? strchr(args,' ') : NULL;
        if (arguments) *arguments=0;
        if (!app_name(args)) return v2_reply(fd,"ERR","Invalid application ID");
        int apps=directory_at(AT_FDCWD,paths->apps,0);
        int app=apps<0 ? -1 : openat(apps,args,O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_NONBLOCK);
        if (apps>=0) close(apps);
        char entry[1024];
        int exe=app<0 ? -1 : installed_executable(app,entry,sizeof entry);
        enum debug_app_kind kind=app<0 ? DEBUG_APP_INVALID : debug_package_kind(app);
        int ok=exe>=0 && (!install || kind==DEBUG_APP_APK) && !application_kind(entry,kind,exe);
        if (app>=0) close(app);
        if (exe>=0) close(exe);
        if (!ok) return v2_reply(fd,"ERR","Application is missing or invalid");
        if (!debug_guest_ready(kind)) return v2_reply(fd,"ERR",
            kind==DEBUG_APP_APK ? "The matching APK Starter/ATL apps image is required" :
            "Windows runtime not present in the apps image. Install the matching Diamond Wine runtime.");
        if (install) {
            char message[128];
            /* The dashboard uses its normal supervised launch path. This is
             * one fixed runner mode, not a remote shell or an eval of argv. */
            snprintf(message,sizeof message,"STARTV %s 2d2d6469616d6f6e642d696e7374616c6c2d6f6e6c79",args);
            return dashboard_query(fd,paths->launch,message,0);
        }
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
    if (!strcmp(command,"LOG") || !strcmp(command,"RUNSTATUS")) { args[-1]=' '; return dashboard_query(fd,paths->launch,command,0); }
    int app=!strcmp(command,"INSTALL"), get=!strcmp(command,"GET");
    int package=!strcmp(command,"PPUT") || !strcmp(command,"PDIR");
    int data_fd=fd;
#ifdef DIAMOND_DEPLOY_LAN
    if (!strcmp(command,"LAN-DATA")) return open_data_pipe(fd,pkg,args);
    if (!strcmp(command,"LPUT")) {
        if (!*pkg->path || pkg->data_pid<=0) return v2_reply(fd,"ERR","LAN data interrupted");
        package=1;
        data_fd=pkg->data_fd;
    }
#endif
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
#if defined(DIAMOND_DEBUG_PIXI7) || defined(DIAMOND_DEBUG_TABLET)
    // The exchange root stays private (0700). The supervisor can bind a
    // single session subtree read-only for an unprivileged debug app.
    mode_t mode=0755;
#else
    mode_t mode=package || app ? 0755 : 02770;
#endif
    char *leaf=NULL;
    int parent=file_parent(root,args,&leaf,get ? 0 : mode);
    if (parent<0) return v2_reply(fd,"ERR",strerror(errno));
    int rc;
    if (mkdir_cmd) {
        int dir=directory_at(parent,leaf,1);
        int error=dir<0 || fchmod(dir,mode) || (!package && fsync(parent)) ? errno : 0;
        if (dir>=0) close(dir);
        rc=v2_reply(fd,error ? "ERR" : "OK",error ? strerror(error) : "");
    } else rc=get ? send_file(fd,parent,leaf) : receive_file(fd,data_fd,parent,leaf,size,app,package,paths->launch);
    close(parent);
#ifdef DIAMOND_DEPLOY_LAN
    if (rc == -2 && data_fd!=fd) {
        close_data_pipe(pkg);
        return v2_reply(fd,"ERR","LAN data interrupted");
    }
#endif
    return rc;
}
#endif
