/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#ifndef DIAMOND_DEBUG_APK_H
#define DIAMOND_DEBUG_APK_H
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/mount.h>
#include <sys/stat.h>
#include <unistd.h>
#include <sys/prctl.h>
#include "debug-guest-mount.h"

#define DIAMOND_DEBUG_APK_FILE "/tmp/diamond-debug.apk"
#define DIAMOND_DEBUG_APK_INSTALL_ONLY "--diamond-install-only"
#define DIAMOND_DEBUG_APK_STARTER "/opt/diamond-apk/bin/apk-starter"

/* A cheap preflight, not authentication. APK Starter separately verifies the
 * entire v2 signature, manifest, and supported ABI before installing. */
static inline int diamond_debug_apk_check(int fd, const char *entry)
{
    struct stat st;
    const char *extension = strrchr(entry, '.');
    unsigned char zip[4];
    if (!extension || (strcasecmp(extension, ".apk") && strcasecmp(extension, ".apkm"))) {
        errno = ENOEXEC; return -1;
    }
    if (fstat(fd, &st)) return -1;
    if (!S_ISREG(st.st_mode) || st.st_uid != 0 || (st.st_mode & 022) ||
        st.st_size <= 22 || st.st_size > 512LL * 1024 * 1024 ||
        pread(fd, zip, sizeof zip, 0) != sizeof zip || memcmp(zip, "PK\003\004", sizeof zip)) {
        errno = ENOEXEC;
        return -1;
    }
    return 0;
}

/* A partial/recovery runtime can't report a successful Android deployment. */
static inline int diamond_debug_apk_available(const char *root)
{
    static const struct { const char *name; int mode; } components[] = {
        {DIAMOND_DEBUG_APK_STARTER, X_OK}, {"/opt/diamond-apk/bin/android-translation-layer", X_OK},
        {"/opt/diamond-apk/bin/dalvikvm", X_OK}, {"/opt/diamond-apk/bin/dex2oat", X_OK},
        {"/opt/diamond-apk/lib/art/libart.so", R_OK}, {"/opt/diamond-apk/lib/art/libart-compiler.so", R_OK},
        {"/opt/diamond-apk/share/apk-starter/aurora.apk", R_OK},
    };
    for (size_t i = 0; i < sizeof components / sizeof components[0]; ++i) {
        char path[PATH_MAX];
        if (snprintf(path, sizeof path, "%s%s", root, components[i].name) >= (int)sizeof path) {
            errno = ENAMETOOLONG;
            return -1;
        }
        if (access(path, components[i].mode)) return -1;
    }
    return 0;
}

/* Feed only this pinned byte source to a guest. No path back to the debug
 * store, host shell, or writable executable mount is created. */
static inline int diamond_debug_apk_mount(int fd, const char *source, const char *root)
{
    char target[PATH_MAX];
    if (snprintf(target, sizeof target, "%s%s", root, DIAMOND_DEBUG_APK_FILE) >= (int)sizeof target) {
        errno = ENAMETOOLONG; return -1;
    }
    int marker = open(target, O_CREAT | O_EXCL | O_RDONLY | O_CLOEXEC | O_NOFOLLOW, 0444);
    if (marker < 0) return -1;
    close(marker);
    return diamond_debug_guest_bind(fd, source, target, true);
}

/* The caller has already attached the real SD Android profile, dropped
 * privileges, and set NO_NEW_PRIVS; no caller-supplied argv or exec path. */
static inline int diamond_debug_apk_exec(bool install_only, bool open_bus)
{
    if (geteuid() == 0 || getegid() == 0 || prctl(PR_GET_NO_NEW_PRIVS, 0, 0, 0, 0) != 1) { errno = EPERM; return -1; }
    if (setenv("DIAMOND_APK_ENVIRONMENT", "1", 1) ||
        setenv("LANG", "C.UTF-8", 1) || setenv("LC_ALL", "C.UTF-8", 1)) return -1;
    const char *action = install_only ? "--diamond-debug-install" : "--diamond-debug-run";
    if (open_bus && !install_only)
        execl("/usr/bin/dbus-run-session", "dbus-run-session", "--", DIAMOND_DEBUG_APK_STARTER, action, (char *)NULL);
    else
        execl(DIAMOND_DEBUG_APK_STARTER, "apk-starter", action, (char *)NULL);
    return -1;
}
#endif
