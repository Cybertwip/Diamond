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
#include <sys/vfs.h>
#include <unistd.h>
#ifdef DIAMOND_WINDOWS_CATALOG
#include "launcher-restrictions.h"
#endif

#ifdef DIAMOND_BOX64
#define DIAMOND_WIN_BOX "/usr/bin/box64"
#define DIAMOND_WIN_LOADER "/usr/lib/wine/wine64"
#define DIAMOND_WIN_SERVER "/usr/lib/wine/wineserver64"
#define DIAMOND_WIN_LIB "/usr/lib/x86_64-linux-gnu/wine"
#define DIAMOND_WIN_NTDLL DIAMOND_WIN_LIB "/x86_64-unix/ntdll.so"
#define DIAMOND_WIN_HOST_CPU 183
#define DIAMOND_WIN_GUEST_CPU 62
#define DIAMOND_WIN_ARCH "win64"
#define DIAMOND_WIN_PREFIX "prefix64"
#define DIAMOND_WIN_DLL_PATH "Z:\\usr\\lib\\x86_64-linux-gnu\\wine\\x86_64-windows;Z:\\usr\\lib\\x86_64-linux-gnu\\wine\\i386-windows"
#else
#define DIAMOND_WIN_BOX "/usr/bin/box86"
#define DIAMOND_WIN_LOADER "/usr/lib/wine/wine"
#define DIAMOND_WIN_SERVER "/usr/lib/wine/wineserver32"
#define DIAMOND_WIN_LIB "/usr/lib/i386-linux-gnu/wine"
#define DIAMOND_WIN_NTDLL DIAMOND_WIN_LIB "/i386-unix/ntdll.so"
#define DIAMOND_WIN_HOST_CPU 40
#define DIAMOND_WIN_GUEST_CPU 3
#define DIAMOND_WIN_ARCH "win32"
#define DIAMOND_WIN_PREFIX "prefix"
#define DIAMOND_WIN_DLL_PATH "Z:\\usr\\lib\\i386-linux-gnu\\wine\\i386-windows"
#endif
#define DIAMOND_WIN_KERNEL32 DIAMOND_WIN_LIB "/i386-windows/kernel32.dll"
#define DIAMOND_WIN_HOME "/home/diamond-app"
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

/* Only native x86 GUI/console programs. WoW64 also accepts AMD64 PE32+.
 * Both profiles reject DLLs, drivers and managed entry points. */
static inline int diamond_debug_windows_pe32(int file)
{
    struct stat st;
    unsigned char dos[64], coff[24], optional[240];
    if (fstat(file,&st)<0) return -1;
    if (!S_ISREG(st.st_mode) || st.st_size<512 || st.st_size>512L*1024*1024 ||
        diamond_win_read(file,dos,sizeof dos,0)<0 || memcmp(dos,"MZ",2)) goto invalid;
    uint32_t pos=diamond_win_le32(dos+0x3c);
    if (pos<sizeof dos || pos>1024*1024 || (off_t)pos>(st.st_size-(off_t)sizeof coff) ||
        diamond_win_read(file,coff,sizeof coff,pos)<0 || memcmp(coff,"PE\0\0",4)) goto invalid;
    unsigned machine=diamond_win_le16(coff+4), base=96;
#ifdef DIAMOND_BOX64
    if (machine==0x8664) base=112;
    else
#endif
    if (machine!=0x014c) goto invalid;
    uint16_t sections=diamond_win_le16(coff+6), size=diamond_win_le16(coff+20),
             flags=diamond_win_le16(coff+22);
    if (!sections || sections>96 || (flags&2)==0 || (flags&0x3000)!=0 ||
        size<base || size>base+16*8 ||
        (uint64_t)pos+sizeof coff+size+40u*sections>(uint64_t)st.st_size ||
        diamond_win_read(file,optional,size,(off_t)pos+sizeof coff)<0 ||
        diamond_win_le16(optional)!=(base==112 ? 0x20b : 0x10b) || diamond_win_le32(optional+16)==0) goto invalid;

    uint16_t subsystem=diamond_win_le16(optional+68);
    uint32_t directories=diamond_win_le32(optional+base-4);
    if ((subsystem!=2 && subsystem!=3) || directories>((uint32_t)size-base)/8u ||
        (directories>14 && (diamond_win_le32(optional+base+112)||diamond_win_le32(optional+base+116))))
        goto invalid;
    return 0;
invalid:
    errno=ENOEXEC; return -1;
}

static inline int diamond_win_trusted_file(const char *path, unsigned machine, int executable)
{
    int fd=open(path,O_RDONLY|O_CLOEXEC|O_NOFOLLOW|O_NONBLOCK);
    if (fd<0) { perror(path); return -1; }
    struct stat st;
    int rc=fstat(fd,&st), error=errno;
    if (!rc && (!S_ISREG(st.st_mode) || st.st_uid==65534 ||
        (st.st_mode & (S_ISUID|S_ISGID|0022)) || (executable && !(st.st_mode&S_IXOTH)))) {
        rc=-1; error=EPERM;
    }
    if (!rc && machine) {
        unsigned char elf[52];
        if (diamond_win_read(fd,elf,sizeof elf,0)<0 || memcmp(elf,"\x7f" "ELF",4) ||
            elf[4] != ((machine==183 || machine==62) ? 2 : 1) || elf[5]!=1 || elf[6]!=1 ||
            (diamond_win_le16(elf+16)!=2 && diamond_win_le16(elf+16)!=3) ||
            diamond_win_le16(elf+18)!=machine || (machine==40 && !(diamond_win_le32(elf+36)&0x400))) {
            rc=-1; error=ENOEXEC;
        }
    }
    close(fd);
    if (rc) { errno=error; perror(path); errno=error; }
    return rc;
}

/* Call after entering the existing board runtime. Do not confuse a package
 * staged over Diamond USB Debug with a guest whose runtime is present on the image. */
static inline int diamond_win_runtime_preflight(void)
{
    if (diamond_win_trusted_file(DIAMOND_WIN_BOX,DIAMOND_WIN_HOST_CPU,1) ||
        diamond_win_trusted_file(DIAMOND_WIN_LOADER,DIAMOND_WIN_GUEST_CPU,1) ||
        diamond_win_trusted_file(DIAMOND_WIN_SERVER,DIAMOND_WIN_GUEST_CPU,1) ||
        diamond_win_trusted_file(DIAMOND_WIN_NTDLL,DIAMOND_WIN_GUEST_CPU,0) ||
#ifdef DIAMOND_BOX64
        diamond_win_trusted_file(DIAMOND_WIN_LIB "/x86_64-windows/kernel32.dll",0,0) ||
        diamond_win_trusted_file(DIAMOND_WIN_LIB "/x86_64-windows/zlib1.dll",0,0) ||
        diamond_win_trusted_file(DIAMOND_WIN_LIB "/x86_64-windows/wow64.dll",0,0) ||
        diamond_win_trusted_file(DIAMOND_WIN_LIB "/x86_64-windows/wow64cpu.dll",0,0) ||
        diamond_win_trusted_file(DIAMOND_WIN_LIB "/x86_64-windows/wow64win.dll",0,0) ||
#endif
        diamond_win_trusted_file(DIAMOND_WIN_LIB "/i386-windows/zlib1.dll",0,0) ||
        diamond_win_trusted_file(DIAMOND_WIN_KERNEL32,0,0)) {
        int error=errno;
        fprintf(stderr,"Windows runtime unavailable: the trusted apps image needs matching Box and Wine binaries.\n");
        errno=error; return -1;
    }
    return 0;
}

static inline int diamond_debug_windows_preflight(int program_fd)
{
    if (diamond_debug_windows_pe32(program_fd)<0) {
        fprintf(stderr,"Windows deploy requires a native x86 executable supported by this image.\n");
        errno=ENOEXEC; return -1;
    }
    return diamond_win_runtime_preflight();
}

static inline const char *diamond_win_dll_overrides(const char *leaf)
{
#if defined(DIAMOND_WINDOWS_CATALOG) && !defined(DIAMOND_BOX64)
    // The ARM32 Wine build cannot resolve the GStreamer functions used by
    // Quartz during this game's DirectShow probe. Decline the probe
    // at the COM boundary. Disabling just the decoder aborts on delay-load.
    if (!strcasecmp(leaf,"haloce.exe"))
        return "mscoree,mshtml,winemenubuilder.exe,winebth.sys,quartz=";
#else
    (void)leaf;
#endif
    return "mscoree,mshtml,winemenubuilder.exe,winebth.sys=";
}

// A private Xvfb screen can advertise direct GLX even when it has no
// renderer other than Mesa's CPU rasterizer. Admit only a probed path.
// Ordinary GDI programs and setup dialogs still work without a 3D device.
static inline int diamond_win_graphics(void)
{
    const char *clear[]={"LIBGL_ALWAYS_SOFTWARE","GALLIUM_DRIVER","LP_NUM_THREADS",
        "LIBGL_DRIVERS_PATH","MESA_LOADER_DRIVER_OVERRIDE","BOX86_LIBGL","BOX64_LIBGL",
        "LIBGL_GLES","LIBGL_EGL","LIBGL_FB","LIBGL_GL","LIBGL_ES","__GLX_VENDOR_LIBRARY_NAME",
        "WINE_D3D_CONFIG"};
    for (unsigned j=0;j<sizeof clear/sizeof *clear;++j) if (unsetenv(clear[j])) return -1;
#ifndef DIAMOND_BOX64
    if (getenv("DIAMOND_WINDOWS_GLES") &&
        !diamond_win_trusted_file("/volumes/gl/libGL.so.1",40,0) &&
        !diamond_win_trusted_file("/volumes/gl/android.so",40,0)) {
        // Android provides EGL and GLES2. Use offscreen hardware surfaces
        // and present through the existing X11 bridge.
        const char *const options[][2]={
            {"BOX86_LIBGL","/volumes/gl/libGL.so.1"},
            // Submit on the caller's thread. The pbuffer bridge shares its
            // current GL state and cannot move it between Wine render threads.
            {"WINE_D3D_CONFIG","csmt=0"},
            {"LIBGL_FB","3"},{"LIBGL_ES","2"},{"LIBGL_GL","21"},
            {"LIBGL_EGL","/volumes/gl/android.so"},{"LIBGL_GLES","/volumes/gl/android.so"},
            {"HYBRIS_LINKER_DIR","/volumes/gl"},{"HYBRIS_ANDROID_SDK_VERSION","19"},
            {"VK_DRIVER_FILES","/dev/null"}
        };
        if (unsetenv("HYBRIS_LD_LIBRARY_PATH")) return -1;
        for (unsigned i=0;i<sizeof options/sizeof *options;++i)
            if (setenv(options[i][0],options[i][1],1)) return -1;
        return 0;
    }
    if (getenv("DIAMOND_WINDOWS_EGL") && getenv("VGL_DISPLAY") &&
        !access("/usr/lib/arm-linux-gnueabihf/libvglfaker.so",R_OK) &&
        !access("/usr/lib/arm-linux-gnueabihf/libdlfaker.so",R_OK)) {
        return setenv("LD_PRELOAD","/usr/lib/arm-linux-gnueabihf/libdlfaker.so:/usr/lib/arm-linux-gnueabihf/libvglfaker.so",1);
    }
#endif
    // Xvfb may still expose Mesa through indirect GLX. Close Wine's
    // graphics entry points as well, without disabling GDI or MSI.
    if (setenv("WINEDLLOVERRIDES","mscoree,mshtml,winemenubuilder.exe,winebth.sys,opengl32,wined3d,winevulkan=",1) ||
        setenv("__GLX_VENDOR_LIBRARY_NAME","diamond_unavailable",1) ||
        setenv("LIBGL_DRIVERS_PATH","/dev/null",1) ||
        setenv("__EGL_VENDOR_LIBRARY_FILENAMES","/dev/null",1) ||
        setenv("VK_DRIVER_FILES","/dev/null",1)) return -1;
    fprintf(stderr,"diamond-windows: gpu-unavailable\n");
    return 0;
}

/* The caller validates the PE or MSI first. Run from the pinned file's
 * directory so adjacent DLLs, CAB files and assets remain reachable. */
static inline int diamond_win_run_pinned(int program_fd, const char *entry_leaf,
                                         char *guest, char *const *args)
{
    size_t n=entry_leaf?strlen(entry_leaf):0;
    int restricted=prctl(PR_GET_NO_NEW_PRIVS,0,0,0,0);
#ifdef DIAMOND_WINDOWS_CATALOG
    if (restricted<0 && errno==EINVAL && diamond_legacy_restrictions(false)) restricted=1;
#endif
    if (!geteuid() || !getegid() || restricted!=1) {
        errno=EPERM; return -1;
    }
    if (n<=4 || n>NAME_MAX || strchr(entry_leaf,'/') ||
        strchr(entry_leaf,'\\') || strchr(entry_leaf,':')) {
        errno=EINVAL; return -1;
    }
    struct stat pinned, current, home;
    if (fstat(program_fd,&pinned)<0 || lstat(entry_leaf,&current)<0) return -1;
    if (!S_ISREG(current.st_mode) || current.st_dev!=pinned.st_dev || current.st_ino!=pinned.st_ino) {
        errno=ESTALE; return -1;
    }
    if (lstat(DIAMOND_WIN_HOME,&home)<0) return -1;
    if (!S_ISDIR(home.st_mode) || home.st_uid!=geteuid() || (home.st_mode&0077)) {
        errno=EPERM; return -1;
    }
    // Both supervisors bind the validated private SD volume before dropping
    // privileges. Never populate the underlying home directory if the bind is
    // absent, even if it has the expected owner and permissions.
    struct statfs volume;
    if (statfs(DIAMOND_WIN_HOME,&volume)<0) return -1;
    if (volume.f_type!=0xef53 && volume.f_type!=0x65735546) {
        errno=ENODEV; return -1;
    }
    const char *id="wine";
    int legacy=0;
#ifdef DIAMOND_WINDOWS_CATALOG
    // Installed titles can still use an existing legacy registry. Never
    // create a directory based on an application ID, including debug IDs.
    const char *saved=getenv("DIAMOND_DEBUG_APP_ID");
    if (saved && strcmp(saved,id)) {
        int skip=!strncmp(saved,"sd-",3)?3:!strncmp(saved,"msi-",4)?4:0;
        if (!skip || strlen(saved+skip)!=32 || strspn(saved+skip,"0123456789abcdef")!=32) {
            errno=EINVAL; return -1;
        }
        id=saved;
        legacy=1;
    }
#endif
    char home_path[sizeof DIAMOND_WIN_HOME+65], prefix[sizeof home_path+sizeof DIAMOND_WIN_PREFIX];
    snprintf(home_path,sizeof home_path,DIAMOND_WIN_HOME "/%s",id);
    snprintf(prefix,sizeof prefix,"%s/" DIAMOND_WIN_PREFIX,home_path);
    if (guest && !legacy && mkdir(home_path,0700)<0 && errno!=EEXIST) return -1;
    if (lstat(home_path,&home)<0) return -1;
    if (!S_ISDIR(home.st_mode) || home.st_uid!=geteuid() || (home.st_mode&0077)) {
        errno=EPERM; return -1;
    }
    if (guest && !legacy && mkdir(prefix,0700)<0 && errno!=EEXIST) return -1;
    if (lstat(prefix,&home)<0) return -1;
    if (!S_ISDIR(home.st_mode) || home.st_uid!=geteuid() || (home.st_mode&0077)) {
        errno=EPERM; return -1;
    }
    if (!guest) {
        // A first-time prefix must finish wineboot and flush its registry
        // before a persistent server can take ownership of it.
        char path[sizeof prefix + 16];
        const char *files[]={"user.reg","system.reg","drive_c"};
        for (unsigned j=0;j<3;j++) {
            snprintf(path,sizeof path,"%s/%s",prefix,files[j]);
            if (lstat(path,&home) || (j==2 ? !S_ISDIR(home.st_mode) :
                (!S_ISREG(home.st_mode) || !home.st_size))) return -1;
        }
    }
    char *argv[DIAMOND_WIN_ARGS+4]={(char *)DIAMOND_WIN_BOX,(char *)DIAMOND_WIN_LOADER,guest};
    size_t i=0;
    if (args) for (; args[i]; ++i) {
        if (i==DIAMOND_WIN_ARGS) { errno=E2BIG; return -1; }
        argv[i+3]=args[i];
    }
    argv[i+3]=NULL;
    const char *const clear[]={
#ifndef DIAMOND_BOX64
        /* The Wine 10 i386 prefix bootstrap frees the TMPDIR environment
         * pointer under Box86. Its default /tmp is private to this session.
         * Keep the persistent prefix and HOME on the card. */
        "TMPDIR",
#endif
        "LD_PRELOAD","LD_AUDIT","LD_LIBRARY_PATH","BOX86_BASH","BOX86_LD_PRELOAD",
        "BOX64_BASH","BOX64_LD_PRELOAD",
        "WINELOADERNOEXEC","WINEWRAPPER","WINEPATH","XDG_CONFIG_HOME","XDG_CACHE_HOME","XDG_DATA_HOME"
    };
    for (size_t j=0;j<sizeof clear/sizeof *clear;++j) if (unsetenv(clear[j])) return -1;
    const char *const environment[][2]={
        {"PATH","/usr/lib/wine:/usr/bin:/bin"},{ "HOME",home_path },
        {"WINEPREFIX",prefix},{ "WINEARCH",DIAMOND_WIN_ARCH },
        {"WINELOADER",DIAMOND_WIN_LOADER},{ "WINESERVER",DIAMOND_WIN_SERVER },
        // WINEDLLPATH locates Wine builtins. Their native MinGW dependencies
        // (notably user32's zlib1.dll) also need a Windows search path.
        // Use only the packaged directories, even for existing SD prefixes.
        {"WINEPATH",DIAMOND_WIN_DLL_PATH},
        {"WINEDLLPATH",DIAMOND_WIN_LIB},{ "WINEDLLOVERRIDES",diamond_win_dll_overrides(entry_leaf) },
        // Wine reports the HRESULT of a failed CreateDevice as a warning.
        // Keep per-frame tracing off. The launcher only exports fixed labels.
#if defined(DIAMOND_WINDOWS_CATALOG) && !defined(DIAMOND_BOX64)
        // This title reports a failed fixed-address allocation only through
        // MessageBox. Diagnostics reduces its private pipe to fixed categories.
        {"WINEDEBUG",guest && !strcasecmp(entry_leaf,"haloce.exe") ?
            "fixme-all,warn+d3d9,trace+msgbox" : "fixme-all,warn+d3d9"},
#else
        {"WINEDEBUG","fixme-all,warn+d3d9"},
#endif
#ifdef DIAMOND_BOX64
        {"BOX64_NORCFILES","1"},{"BOX64_PATH","/usr/lib/wine"},
        {"BOX64_LD_LIBRARY_PATH","/usr/lib/x86_64-linux-gnu:/lib/x86_64-linux-gnu"},
#else
        { "BOX86_NORCFILES","1" },
        // Bound translation bursts and allocator arenas on 32-bit Wine.
        // Keep the dynamic recompiler and the accelerated GL path enabled.
        {"BOX86_DYNAREC_BIGBLOCK","0"},{"MALLOC_ARENA_MAX","1"},
        {"BOX86_PATH","/usr/lib/wine"},{ "BOX86_LD_LIBRARY_PATH","/usr/lib/i386-linux-gnu:/lib/i386-linux-gnu" },
#endif
    };
    for (size_t j=0;j<sizeof environment/sizeof *environment;++j)
        if (setenv(environment[j][0],environment[j][1],1)) return -1;
    if (guest && diamond_win_graphics()) return -1;
#ifdef DIAMOND_BOX64
    if (setenv("MALLOC_ARENA_MAX","2",1)) return -1;
#endif
    umask(0077);
#ifdef DIAMOND_WINDOWS_CATALOG
    if (!guest) {
        // Stay in the launcher's supervised process group. A detached
        // persistent server would outlive the private SD mount.
        char *server[] = {DIAMOND_WIN_BOX, DIAMOND_WIN_SERVER, "-f", "-p", NULL};
        execv(DIAMOND_WIN_BOX,server);
        return -1;
    }
#endif
    execv(DIAMOND_WIN_BOX,argv);
    return -1;
}

static inline int diamond_debug_windows_exec(int program_fd, const char *entry_leaf, char *const *args)
{
    size_t n=entry_leaf?strlen(entry_leaf):0;
    if (n<=4 || n>NAME_MAX || strcasecmp(entry_leaf+n-4,".exe")) {
        errno=EINVAL; return -1;
    }
    if (diamond_debug_windows_pe32(program_fd)<0) return -1;
    char guest[NAME_MAX+3];
    guest[0]='.'; guest[1]='/'; memcpy(guest+2,entry_leaf,n+1);
    return diamond_win_run_pinned(program_fd,entry_leaf,guest,args);
}
#endif
