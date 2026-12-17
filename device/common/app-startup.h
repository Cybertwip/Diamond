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

// Only advise the kernel about trusted image files. Never read packages
// from the card here or keep a second copy of the libraries in memory.
static inline void diamond_prefetch_display(const char *root, int python, int gtk) {
    char path[PATH_MAX];
    const char *files[]={"/usr/bin/Xvfb", "/usr/bin/python3",
#if defined(__aarch64__)
        "/usr/lib/aarch64-linux-gnu/libgtk-4.so.1"
#else
        "/usr/lib/arm-linux-gnueabihf/libgtk-4.so.1"
#endif
    };
    for (unsigned i=0;i<3;++i) {
        if ((i==1 && !python) || (i==2 && !gtk)) continue;
        if (snprintf(path,sizeof path,"%s%s",root,files[i])<(int)sizeof path)
            prefetch_startup(path, 2<<20);
    }
}
#endif
