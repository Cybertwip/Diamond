/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#ifndef DIAMOND_DEBUG_WINDOWS_H
#define DIAMOND_DEBUG_WINDOWS_H

/* A debug package supplies PE and companion data only. The interpreter and
 * Linux guest libraries must come from the trusted apps filesystem. */
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/prctl.h>
#include <sys/stat.h>
#include <unistd.h>

#define DIAMOND_WIN_BOX86 "/usr/bin/box86"
#define DIAMOND_WIN_LOADER "/usr/lib/wine/wine"
#define DIAMOND_WIN_SERVER "/usr/lib/wine/wineserver32"
#define DIAMOND_WIN_LIB "/usr/lib/i386-linux-gnu/wine"
#define DIAMOND_WIN_NTDLL DIAMOND_WIN_LIB "/i386-unix/ntdll.so"
#define DIAMOND_WIN_KERNEL32 DIAMOND_WIN_LIB "/i386-windows/kernel32.dll"
#define DIAMOND_WIN_HOME "/tmp/diamond-windows"
#define DIAMOND_WIN_ARGS 32

static inline uint16_t diamond_win_le16(const unsigned char *p)
{
    return (uint16_t)p[0] | ((uint16_t)p[1] << 8);
}

static inline uint32_t diamond_win_le32(const unsigned char *p)
{
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) |
        ((uint32_t)p[3] << 24);
}

static inline int diamond_win_read(int fd, void *data, size_t len, off_t offset)
{
    ssize_t got;
    do { got=pread(fd,data,len,offset); } while (got<0 && errno==EINTR);
    if (got!=(ssize_t)len) {
        if (got>=0) errno=ENOEXEC;
        return -1;
    }
    return 0;
}

/* Admit native x86 PE32 GUI/console .exe only. Not PE32+, Windows ARM,
 * managed executables (keep the Wine Mono download disabled), or drivers. */
static inline int diamond_debug_windows_pe32(int file)
{
    struct stat st;
    unsigned char dos[64], coff[24], optional[224];
    if (fstat(file,&st)<0) return -1;
    if (!S_ISREG(st.st_mode) || st.st_size<512 || st.st_size>512L*1024*1024 ||
        diamond_win_read(file,dos,sizeof dos,0)<0 || memcmp(dos,"MZ",2)) goto invalid;
    uint32_t pos=diamond_win_le32(dos+0x3c);
    if (pos<sizeof dos || pos>1024*1024 || (off_t)pos>(st.st_size-(off_t)sizeof coff) ||
        diamond_win_read(file,coff,sizeof coff,pos)<0 || memcmp(coff,"PE\0\0",4) ||
        diamond_win_le16(coff+4)!=0x014c) goto invalid;
    uint16_t sections=diamond_win_le16(coff+6), size=diamond_win_le16(coff+20),
             flags=diamond_win_le16(coff+22);
    if (!sections || sections>96 || (flags&2)==0 || (flags&0x3000)!=0 ||
        size<96 || size>sizeof optional ||
        (uint64_t)pos+sizeof coff+size+40u*sections>(uint64_t)st.st_size ||
        diamond_win_read(file,optional,size,(off_t)pos+sizeof coff)<0 ||
        diamond_win_le16(optional)!=0x10b || diamond_win_le32(optional+16)==0) goto invalid;

    uint16_t subsystem=diamond_win_le16(optional+68);
    uint32_t directories=diamond_win_le32(optional+92);
    if ((subsystem!=2 && subsystem!=3) || directories>((uint32_t)size-96u)/8u ||
        (directories>14 && (diamond_win_le32(optional+208)||diamond_win_le32(optional+212))))
        goto invalid;
    return 0;
invalid:
    errno=ENOEXEC; return -1;
}

static inline int diamond_win_trusted_file(const char *path, unsigned machine, int executable)
{
    int fd=open(path,O_RDONLY|O_CLOEXEC|O_NOFOLLOW|O_NONBLOCK);
    if (fd<0) return -1;
    struct stat st;
    int rc=fstat(fd,&st), error=errno;
    if (!rc && (!S_ISREG(st.st_mode) || st.st_uid==65534 ||
        (st.st_mode & (S_ISUID|S_ISGID|0022)) || (executable && !(st.st_mode&S_IXOTH)))) {
        rc=-1; error=EPERM;
    }
    if (!rc && machine) {
        unsigned char elf[52];
        if (diamond_win_read(fd,elf,sizeof elf,0)<0 || memcmp(elf,"\x7f" "ELF\x01\x01\x01",7) ||
            (diamond_win_le16(elf+16)!=2 && diamond_win_le16(elf+16)!=3) ||
            diamond_win_le16(elf+18)!=machine || (machine==40 && !(diamond_win_le32(elf+36)&0x400))) {
            rc=-1; error=ENOEXEC;
        }
    }
    close(fd);
    if (rc) errno=error;
    return rc;
}

/* Call after entering the existing board runtime. Do not confuse a package
 * staged over Diamond USB Debug with a guest whose runtime is present on the image. */
static inline int diamond_debug_windows_preflight(int program_fd)
{
    if (diamond_debug_windows_pe32(program_fd)<0) {
        fprintf(stderr,"Windows deploy requires a native 32-bit x86 PE executable (not .NET, a driver, DLL or PE32+).\n");
        errno=ENOEXEC; return -1;
    }
    if (diamond_win_trusted_file(DIAMOND_WIN_BOX86,40,1) ||
        diamond_win_trusted_file(DIAMOND_WIN_LOADER,3,1) ||
        diamond_win_trusted_file(DIAMOND_WIN_SERVER,3,1) ||
        diamond_win_trusted_file(DIAMOND_WIN_NTDLL,3,0) ||
        diamond_win_trusted_file(DIAMOND_WIN_KERNEL32,0,0)) {
        int error=errno;
        fprintf(stderr,"Windows runtime unavailable: the trusted apps image needs ARMhf Box86 and i386 Wine with its guest libraries.\n");
        errno=error; return -1;
    }
    return 0;
}

/* Called in the unprivileged/no-new-privileges child, using its existing
 * private chroot/Xvfb and inherited debug stdout/stderr. cwd is the pinned
 * entry directory, so adjacent DLLs/assets remain reachable. */
static inline int diamond_debug_windows_exec(int program_fd, const char *entry_leaf, char *const *args)
{
    size_t n=entry_leaf?strlen(entry_leaf):0;
    if (!geteuid() || !getegid() || prctl(PR_GET_NO_NEW_PRIVS,0,0,0,0)!=1) {
        errno=EPERM; return -1;
    }
    if (n<=4 || n>NAME_MAX || strcasecmp(entry_leaf+n-4,".exe") || strchr(entry_leaf,'/') ||
        strchr(entry_leaf,'\\') || strchr(entry_leaf,':')) {
        errno=EINVAL; return -1;
    }
    if (diamond_debug_windows_pe32(program_fd)<0) return -1;
    struct stat pinned, current, home;
    if (fstat(program_fd,&pinned)<0 || lstat(entry_leaf,&current)<0) return -1;
    if (!S_ISREG(current.st_mode) || current.st_dev!=pinned.st_dev || current.st_ino!=pinned.st_ino) {
        errno=ESTALE; return -1;
    }
    if (lstat(DIAMOND_WIN_HOME,&home)<0) return -1;
    if (!S_ISDIR(home.st_mode) || home.st_uid!=geteuid() || (home.st_mode&0077)) {
        errno=EPERM; return -1;
    }
    const char *id=getenv("DIAMOND_DEBUG_APP_ID");
    size_t idlen=id?strlen(id):0;
    if (!idlen || idlen>64 || id[0]=='.' ||
        strspn(id,"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-")!=idlen) {
        errno=EINVAL; return -1;
    }
    char home_path[sizeof DIAMOND_WIN_HOME+65], prefix[sizeof home_path+7];
    snprintf(home_path,sizeof home_path,DIAMOND_WIN_HOME "/%s",id);
    snprintf(prefix,sizeof prefix,"%s/prefix",home_path);
    if (mkdir(home_path,0700)<0 && errno!=EEXIST) return -1;
    if (lstat(home_path,&home)<0) return -1;
    if (!S_ISDIR(home.st_mode) || home.st_uid!=geteuid() || (home.st_mode&0077)) {
        errno=EPERM; return -1;
    }
    if (lstat(prefix,&home)==0) {
        if (!S_ISDIR(home.st_mode) || home.st_uid!=geteuid() || (home.st_mode&0077)) {
            errno=EPERM; return -1;
        }
    } else if (errno!=ENOENT) return -1;
    char guest[NAME_MAX+3];
    guest[0]='.'; guest[1]='/'; memcpy(guest+2,entry_leaf,n+1);
    char *argv[DIAMOND_WIN_ARGS+4]={(char *)DIAMOND_WIN_BOX86,(char *)DIAMOND_WIN_LOADER,guest};
    size_t i=0;
    if (args) for (; args[i]; ++i) {
        if (i==DIAMOND_WIN_ARGS) { errno=E2BIG; return -1; }
        argv[i+3]=args[i];
    }
    argv[i+3]=NULL;
    const char *const clear[]={
        "LD_PRELOAD","LD_AUDIT","LD_LIBRARY_PATH","BOX86_BASH","BOX86_LD_PRELOAD",
        "WINELOADERNOEXEC","WINEWRAPPER","WINEPATH","XDG_CONFIG_HOME","XDG_CACHE_HOME","XDG_DATA_HOME"
    };
    for (size_t j=0;j<sizeof clear/sizeof *clear;++j) if (unsetenv(clear[j])) return -1;
    const char *const environment[][2]={
        {"PATH","/usr/lib/wine:/usr/bin:/bin"},{ "HOME",home_path },
        {"WINEPREFIX",prefix},{ "WINEARCH","win32" },
        {"WINELOADER",DIAMOND_WIN_LOADER},{ "WINESERVER",DIAMOND_WIN_SERVER },
        {"WINEDLLPATH",DIAMOND_WIN_LIB},{ "WINEDLLOVERRIDES","mscoree,mshtml=" },
        {"WINEDEBUG","fixme-all"},{ "BOX86_NORCFILES","1" },
        {"BOX86_PATH","/usr/lib/wine"},{ "BOX86_LD_LIBRARY_PATH","/usr/lib/i386-linux-gnu:/lib/i386-linux-gnu" },
    };
    for (size_t j=0;j<sizeof environment/sizeof *environment;++j)
        if (setenv(environment[j][0],environment[j][1],1)) return -1;
    umask(0077);
    execv(DIAMOND_WIN_BOX86,argv);
    return -1;
}
#endif
