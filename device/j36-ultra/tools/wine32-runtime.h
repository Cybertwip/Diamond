// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
#ifndef DIAMOND_J36_WINE32_RUNTIME_H
#define DIAMOND_J36_WINE32_RUNTIME_H

#include <linux/loop.h>
#include <linux/magic.h>
#include <sys/statfs.h>
#include <sys/statvfs.h>

#ifdef DIAMOND_BOX64
#define WINE32_ARCHIVE ROOT "/opt/diamond/wow64-runtime.squashfs"
#define WINE_UNIX_TREE "/usr/lib/x86_64-linux-gnu"
#else
#define WINE32_ARCHIVE ROOT "/opt/diamond/wine32-runtime.squashfs"
#define WINE_UNIX_TREE "/usr/lib/i386-linux-gnu"
#endif
#define WINE32_WORK ROOT "/tmp/.wine32-runtime"
#define WINE32_MOUNT WINE32_WORK "/image"
#define WINE32_MOUNT_FLAGS (MS_RDONLY | MS_NOSUID | MS_NODEV)

/* Check the kernel's flags on the exact opened mount, rather than infer
 * read-only ownership from a mountpoint string or a writable guest path. */
static int wine32_check_mount(const char *path)
{
    const int fd = open(path, O_RDONLY | O_DIRECTORY | O_CLOEXEC | O_NOFOLLOW);
    if (fd < 0) return -1;
    struct statfs fs;
    struct statvfs flags;
    int result = fstatfs(fd, &fs) || fstatvfs(fd, &flags) ? -1 : 0;
    const unsigned long strict = ST_RDONLY | ST_NOSUID | ST_NODEV;
    if (result == 0 && (fs.f_type != SQUASHFS_MAGIC || (flags.f_flag & strict) != strict ||
                        (flags.f_flag & ST_NOEXEC))) {
        errno = EPERM;
        result = -1;
    }
    const int error = errno;
    close(fd);
    errno = error;
    return result;
}

static int wine32_attach_loop(int image)
{
    struct loop_config config = {
        .fd = (uint32_t)image,
        .info.lo_flags = LO_FLAGS_READ_ONLY | LO_FLAGS_AUTOCLEAR,
    };
    const int control = open("/dev/loop-control", O_RDWR | O_CLOEXEC | O_NOFOLLOW);
    if (control < 0) return -1;
    int device = -1, error = EBUSY;
    for (unsigned retry = 0; retry < 8; ++retry) {
        const int number = ioctl(control, LOOP_CTL_GET_FREE);
        if (number < 0) { error = errno; break; }
        char path[64];
        snprintf(path, sizeof path, "/dev/loop%d", number);
        device = open(path, O_RDWR | O_CLOEXEC | O_NOFOLLOW);
        if (device < 0) { error = errno; break; }
        struct stat info;
        if (fstat(device, &info) < 0) {
            error = errno;
        } else if (!S_ISBLK(info.st_mode) || major(info.st_rdev) != 7 ||
                   minor(info.st_rdev) != (unsigned)number) {
            error = ENODEV;
        } else if (ioctl(device, LOOP_CONFIGURE, &config) == 0) {
            error = 0;
            break;
        } else {
            error = errno;
        }
        close(device);
        device = -1;
        if (error != EBUSY) break;
    }
    close(control);
    errno = error;
    return device;
}

/* Caller has a private mount namespace and a fresh guest tmpfs; failure
 * aborts the launch. Older unpacked releases have no archive and retain
 * the ordinary trusted-file checks in diamond_debug_windows_preflight. */
static int wine32_prepare_runtime(void)
{
    const int image = open(WINE32_ARCHIVE, O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK);
#ifdef DIAMOND_BOX64
    if (image < 0) return -1;
#else
    if (image < 0) return errno == ENOENT ? 0 : -1;
#endif
    struct stat info;
    struct statvfs flags;
    int device = -1, result = -1;
    if (fstat(image, &info) || fstatvfs(image, &flags)) goto done;
    if (!S_ISREG(info.st_mode) || info.st_uid == 65534 || (info.st_mode & 06022) ||
        info.st_size < 96 || info.st_size > 1024LL * 1024 * 1024 ||
        !(flags.f_flag & ST_RDONLY)) {
        errno = EPERM;
        goto done;
    }
    const dev_t apps_device = info.st_dev;
    /* Keep the mounted root behind a root-only parent in the runner's new
     * private tmpfs. Only the three bind mounts are needed after setuid. */
    if (mkdir(WINE32_WORK, 0700) < 0 || mkdir(WINE32_MOUNT, 0700) < 0) goto done;
    if ((device = wine32_attach_loop(image)) < 0) goto done;
    char source[64];
    snprintf(source, sizeof source, "/proc/self/fd/%d", device);
    if (mount(source, WINE32_MOUNT, "squashfs", WINE32_MOUNT_FLAGS, NULL) < 0 ||
        wine32_check_mount(WINE32_MOUNT) < 0) goto done;

    /* Preserve both original loader paths and relative package symlinks.
     * The staging recipe precreates just these directory mountpoints. */
    static const char *const subtrees[] = {
        "/usr/lib/wine", WINE_UNIX_TREE, "/usr/share/wine",
    };
    for (unsigned i = 0; i < sizeof subtrees / sizeof *subtrees; ++i) {
        char from[128], target[128];
        snprintf(from, sizeof from, WINE32_MOUNT "%s", subtrees[i]);
        snprintf(target, sizeof target, ROOT "%s", subtrees[i]);
        if (lstat(target, &info) < 0) goto done;
        if (!S_ISDIR(info.st_mode) || info.st_dev != apps_device ||
            info.st_uid == 65534 || (info.st_mode & 0022)) {
            errno = EPERM;
            goto done;
        }
        if (mount(from, target, NULL, MS_BIND, NULL) < 0 ||
            mount(NULL, target, NULL, MS_BIND | MS_REMOUNT | WINE32_MOUNT_FLAGS, NULL) < 0 ||
            wine32_check_mount(target) < 0) goto done;
    }
    result = 0;
done:;
    const int error = errno;
    if (device >= 0) close(device);  /* AUTOCLEAR when last private mount exits. */
    close(image);
    errno = error;
    return result;
}

#endif
