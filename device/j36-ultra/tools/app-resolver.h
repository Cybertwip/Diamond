/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#ifndef DIAMOND_APP_RESOLVER_H
#define DIAMOND_APP_RESOLVER_H

#include <errno.h>
#include <fcntl.h>
#include <string.h>
#include <sys/mount.h>
#include <sys/stat.h>
#include <unistd.h>

/* dhcpcd replaces the host file on renewals. Reopen it through the
 * supervisor's directory descriptor. Keep the guest inode stable because
 * the tablet-compatible image uses a file bind mount at /etc/resolv.conf. */
static inline int refresh_resolver(int directory, const char *target)
{
    char data[4096], previous[sizeof data];
    int source = openat(directory, "resolv.conf", O_RDONLY | O_CLOEXEC);
    ssize_t size = 0;
    if (source >= 0) {
        size = read(source, data, sizeof data);
        close(source);
        if (size < 0) return -1;
        if (size == (ssize_t)sizeof data) { errno = EFBIG; return -1; }
    } else if (errno != ENOENT) return -1;

    int fd = open(target, O_RDWR | O_NOFOLLOW | O_CLOEXEC);
    if (fd < 0) return -1;
    ssize_t old = read(fd, previous, sizeof previous);
    int result = 0;
    if (old < 0) result = -1;
    else if (old != size || memcmp(previous, data, (size_t)size)) {
        /* Blank any old suffix in the same write, so a reader racing a
         * shorter lease never sees the previous nameservers appended. */
        if (old > size) memset(data + size, '\n', (size_t)(old - size));
        ssize_t length = old > size ? old : size;
        if (pwrite(fd, data, (size_t)length, 0) != length ||
            (old > size && ftruncate(fd, size))) result = -1;
    }
    close(fd);
    return result;
}

/* Called on the new private tmpfs before the guest starts. Older J36
 * images already link /etc/resolv.conf to /tmp/resolv.conf. Only the
 * shared image needs a bind. Do not follow a link outside the chroot. */
static inline int prepare_resolver(int directory, const char *target, const char *config)
{
    int fd = open(target, O_CREAT | O_EXCL | O_NOFOLLOW | O_WRONLY | O_CLOEXEC, 0644);
    if (fd < 0) return -1;
    int result = fchmod(fd, 0644);
    close(fd);
    if (result) return -1;
    if (directory >= 0) (void)refresh_resolver(directory, target);

    struct stat st;
    if (lstat(config, &st)) return errno == ENOENT ? 0 : -1;
    if (S_ISLNK(st.st_mode)) return 0;
    if (!S_ISREG(st.st_mode)) { errno = EINVAL; return -1; }
    if (mount(target, config, NULL, MS_BIND, NULL)) return -1;
    return mount(NULL, config, NULL, MS_BIND | MS_REMOUNT | MS_RDONLY |
                 MS_NOSUID | MS_NODEV | MS_NOEXEC, NULL);
}
#endif
