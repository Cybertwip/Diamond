/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#ifndef DIAMOND_APP_STARTUP_H
#define DIAMOND_APP_STARTUP_H
#include <fcntl.h>
#include <limits.h>
#include <stdio.h>
#include <sys/stat.h>
#include <unistd.h>

/* Let the kernel bring startup pages in sequentially while Xvfb starts.
 * Each hint is bounded. The mapped application and the loader share these pages. */
static inline void prefetch_startup(const char *path, off_t limit) {
    int fd = open(path, O_RDONLY | O_NONBLOCK | O_CLOEXEC);
    if (fd >= 0) {
        struct stat st;
        if (!fstat(fd,&st) && S_ISREG(st.st_mode)) {
            if (st.st_size < limit) limit = st.st_size;
            const off_t chunk = 256 * 1024;
            for (off_t at = 0; at < limit; at += chunk)
                if (posix_fadvise(fd, at, limit-at < chunk ? limit-at : chunk, POSIX_FADV_WILLNEED)) break;
        }
        close(fd);
    }
}

// Direct launches can bypass the launcher's background read-ahead. The
// runtime packer places DEX before resource data in these read-only JARs.
static inline void diamond_prefetch_android(const char *root) {
    static const struct { const char *name; off_t bytes; } files[] = {
        {"art/libart.so", 4 << 20},
        {"java/dex/art/core-oj-hostdex.jar", 2 << 20},
        {"java/dex/art/core-libart-hostdex.jar", 2 << 20},
        {"java/dex/android_translation_layer/api-impl.jar", 2 << 20},
    };
    char path[PATH_MAX];
    for (unsigned i = 0; i < sizeof files / sizeof *files; ++i)
        if (snprintf(path, sizeof path, "%s/opt/diamond-apk/lib/%s", root, files[i].name) < (int)sizeof path)
            prefetch_startup(path, files[i].bytes);
}

#ifdef DIAMOND_DEBUG_WINDOWS_H
// The Wine trees may be separate squashfs mounts. Hint only after they
// exist in this process's namespace, while X and graphics probes start.
static inline void diamond_prefetch_windows(const char *root) {
    const char *files[]={DIAMOND_WIN_BOX, DIAMOND_WIN_LOADER, DIAMOND_WIN_SERVER,
        DIAMOND_WIN_NTDLL, DIAMOND_WIN_KERNEL32,
#ifdef DIAMOND_BOX64
        DIAMOND_WIN_LIB "/x86_64-windows/kernel32.dll",
        DIAMOND_WIN_LIB "/x86_64-windows/wow64.dll",
#endif
    };
    char path[PATH_MAX];
    for (unsigned i=0;i<sizeof files/sizeof *files;++i) {
        if (snprintf(path,sizeof path,"%s%s",root,files[i])<(int)sizeof path)
            prefetch_startup(path,i==0 ? 2<<20 : 512<<10);
    }
}
#endif

// Only advise the kernel about trusted image files. Never read packages
// from the card here or keep a second copy of the libraries in memory.
static inline void diamond_prefetch_display(const char *root, int python, int gtk) {
    char path[PATH_MAX];
#if defined(__aarch64__)
#define STARTUP_LIB "/usr/lib/aarch64-linux-gnu/"
#else
#define STARTUP_LIB "/usr/lib/arm-linux-gnueabihf/"
#endif
    const char *files[]={"/usr/bin/Xvfb", "/usr/bin/python3",
        STARTUP_LIB "libgtk-4.so.1", STARTUP_LIB "libgio-2.0.so.0",
        STARTUP_LIB "libglib-2.0.so.0", STARTUP_LIB "girepository-1.0/Gtk-4.0.typelib",
        STARTUP_LIB "libgobject-2.0.so.0", STARTUP_LIB "libpango-1.0.so.0",
        STARTUP_LIB "libcairo.so.2", STARTUP_LIB "libgdk_pixbuf-2.0.so.0",
        STARTUP_LIB "libharfbuzz.so.0", STARTUP_LIB "libfontconfig.so.1",
        "/usr/bin/xkbcomp", "/usr/bin/dbus-daemon", STARTUP_LIB "libXfont2.so.2",
        STARTUP_LIB "libxkbcommon.so.0", STARTUP_LIB "libfreetype.so.6",
        STARTUP_LIB "girepository-1.0/Gdk-4.0.typelib",
        STARTUP_LIB "girepository-1.0/GLib-2.0.typelib"
    };
#undef STARTUP_LIB
    for (unsigned i=0;i<sizeof files/sizeof *files;++i) {
        if ((i==1 && !python) || (i>=2 && !gtk)) continue;
        if (snprintf(path,sizeof path,"%s%s",root,files[i])<(int)sizeof path)
            prefetch_startup(path, i==2 ? 4<<20 : 2<<20);
    }
}
#endif
