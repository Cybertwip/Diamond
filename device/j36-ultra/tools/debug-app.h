/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#ifndef DIAMOND_DEBUG_APP_H
#define DIAMOND_DEBUG_APP_H
#include <string.h>
#include <fcntl.h>
#include <unistd.h>
#include <errno.h>
#include <limits.h>
#include <sys/stat.h>
#include <sys/file.h>
#ifdef DIAMOND_BOX64
#include <elf.h>
#include <stdint.h>

/* The 32-bit bridge and supervisor support native AArch64 applications
 * on this kernel too. Validate the entry point before publishing or launching. */
static inline int debug_native_arm64(int fd)
{
    Elf64_Ehdr e;
    struct stat st;
    if (fstat(fd, &st) || !S_ISREG(st.st_mode) || st.st_size < (off_t)sizeof e ||
        pread(fd, &e, sizeof e, 0) != sizeof e || memcmp(e.e_ident, ELFMAG, SELFMAG) ||
        e.e_ident[EI_CLASS] != ELFCLASS64 || e.e_ident[EI_DATA] != ELFDATA2LSB ||
        e.e_machine != EM_AARCH64 || (e.e_type != ET_EXEC && e.e_type != ET_DYN) ||
        !e.e_entry || e.e_phentsize != sizeof(Elf64_Phdr) || e.e_phoff < sizeof e ||
        e.e_phoff > (uint64_t)st.st_size ||
        (uint64_t)e.e_phnum * sizeof(Elf64_Phdr) > (uint64_t)st.st_size - e.e_phoff)
        return 0;
    for (unsigned i = 0; i < e.e_phnum; ++i) {
        Elf64_Phdr ph;
        if (pread(fd, &ph, sizeof ph, (off_t)(e.e_phoff + i * sizeof ph)) != sizeof ph)
            return 0;
        if (ph.p_type == PT_LOAD && (ph.p_flags & PF_X) && ph.p_offset <= (uint64_t)st.st_size &&
            ph.p_filesz <= (uint64_t)st.st_size - ph.p_offset &&
            e.e_entry >= ph.p_vaddr && e.e_entry - ph.p_vaddr < ph.p_filesz)
            return 1;
    }
    return 0;
}
#endif

#if defined(DIAMOND_DEBUG_PIXI7) || defined(DIAMOND_DEBUG_TABLET)
#define DEBUG_ROOT "/run/diamond-data/system/usb-debug"
#define DEBUG_FILES DEBUG_ROOT "/files"
#define DEBUG_APPS DEBUG_ROOT "/apps"
#define DEBUG_LAUNCH "/run/diamond-usb-debug/launch"
#else
#define DEBUG_FILES "/run/diamond-library-card/.diamond-deploy/files"
#define DEBUG_APPS "/run/diamond-library-card/.diamond-deploy/apps"
#define DEBUG_LAUNCH "/run/j36/debug-launch"
#endif
static int app_name(const char *name)
{
    size_t n = strlen(name);
    return n && n <= 64 && name[0] != '.' &&
        strspn(name, "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-") == n;
}

#define DEBUG_ENTRY ".mixdbg-entry"
#define DEBUG_MAX_DEPTH 32

static int debug_component(const char *name)
{
    size_t len = strlen(name);
    if (!len || len > NAME_MAX || !strcmp(name, ".") || !strcmp(name, "..") || !strncmp(name, ".mixdbg-", 8)) return 0;
    for (size_t i=0; i<len; ++i) if ((unsigned char)name[i]<32 || (unsigned char)name[i]==127) return 0;
    return 1;
}

/* Open a package-relative file, pinning every directory. The caller owns the result. */
static int package_file(int root, const char *relative)
{
    char copy[1024];
    if (strlen(relative) >= sizeof copy) { errno=ENAMETOOLONG; return -1; }
    strcpy(copy, relative);
    int dir=dup(root);
    char *path=copy, *part;
    unsigned depth=0;
    while (dir>=0 && (part=strsep(&path,"/"))) {
        if (!debug_component(part) || ++depth > DEBUG_MAX_DEPTH) { close(dir); errno=EINVAL; return -1; }
        int next=openat(dir,part,O_RDONLY|O_CLOEXEC|O_NOFOLLOW|O_NONBLOCK|(path ? O_DIRECTORY : 0));
        int error=errno;
        close(dir);
        if (next<0 || !path) { errno=error; return next; }
        dir=next;
    }
    return -1;
}

#define DEBUG_KIND ".mixdbg-kind"
enum debug_app_kind { DEBUG_APP_INVALID=-1, DEBUG_APP_LINUX=0, DEBUG_APP_APK, DEBUG_APP_WINDOWS };

/* Legacy native packages have no kind record. A malformed record never
 * falls back to Linux, even if the entry has a misleading suffix. */
static inline enum debug_app_kind debug_package_kind(int app)
{
    struct stat st;
    if (fstat(app,&st)) return DEBUG_APP_INVALID;
    if (S_ISREG(st.st_mode)) return DEBUG_APP_LINUX;
    if (!S_ISDIR(st.st_mode)) { errno=ENOEXEC; return DEBUG_APP_INVALID; }
    int fd=openat(app,DEBUG_KIND,O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_NONBLOCK);
    if (fd<0) return errno==ENOENT ? DEBUG_APP_LINUX : DEBUG_APP_INVALID;
    char kind[16];
    ssize_t n=fstat(fd,&st) || !S_ISREG(st.st_mode) || st.st_size>=(off_t)sizeof kind ?
        -1 : read(fd,kind,sizeof kind);
    close(fd);
    if (n==4 && !memcmp(kind,"apk\n",4)) return DEBUG_APP_APK;
    if (n==8 && !memcmp(kind,"windows\n",8)) return DEBUG_APP_WINDOWS;
    errno=ENOEXEC;
    return DEBUG_APP_INVALID;
}

static int installed_executable(int app, char *entry, size_t capacity)
{
    struct stat st;
    if (fstat(app,&st)) return -1;
    if (S_ISREG(st.st_mode)) { entry[0]=0; return fcntl(app,F_DUPFD_CLOEXEC,3); }
    if (!S_ISDIR(st.st_mode)) { errno=ENOEXEC; return -1; }
    int fd=openat(app,DEBUG_ENTRY,O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_NONBLOCK);
    if (fd<0) return -1;
    ssize_t n=read(fd,entry,capacity);
    close(fd);
    if (n<=0 || (size_t)n>=capacity || memchr(entry,0,n)) { errno=ENOEXEC; return -1; }
    entry[n]=0;
    return package_file(app,entry);
}

#endif
