/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#ifndef DIAMOND_DEBUG_GUEST_MOUNT_H
#define DIAMOND_DEBUG_GUEST_MOUNT_H
#include <errno.h>
#include <limits.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/mount.h>
#include <sys/stat.h>

/* Resolve while the descriptor still belongs to this mount namespace.
 * After cloning, the inherited /proc/self/fd path can become mount-relative. */
static inline int diamond_debug_guest_source(int fd, char path[PATH_MAX])
{
    char source[64];
    snprintf(source, sizeof source, "/proc/self/fd/%d", fd);
    return realpath(source, path) ? 0 : -1;
}

/* Bind only a name resolved before cloning and verify the inode against the
 * pinned descriptor before making it visible to an unprivileged guest. */
static inline int diamond_debug_guest_bind(int fd, const char *path, const char *target, bool no_exec)
{
    struct stat pinned, mounted;
    if (!path || *path != '/') { errno = EINVAL; return -1; }
    if (fstat(fd, &pinned) || mount(path, target, NULL, MS_BIND, NULL)) return -1;
    if (lstat(target, &mounted)) goto fail;
    if (pinned.st_dev != mounted.st_dev || pinned.st_ino != mounted.st_ino) {
        errno = ESTALE; goto fail;
    }
    unsigned long flags = MS_BIND|MS_REMOUNT|MS_RDONLY|MS_NOSUID|MS_NODEV;
    if (no_exec) flags |= MS_NOEXEC;
    if (mount(NULL, target, NULL, flags, NULL)) goto fail;
    return 0;
fail:
    {
        int error = errno;
        umount2(target, MNT_DETACH);
        errno = error;
        return -1;
    }
}
#endif
