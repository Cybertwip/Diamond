// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
#pragma once
#include "android-sd.h"

// Give the reader individual read-only books directories, never the card root.
// Only the small private reading-position directory is writable across sessions.
static bool books_directory(int volume, const char *name, const char *target, bool state, bool create) {
    if (volume < 0) return false;
    struct stat parent, item;
    bool created = create && mkdirat(volume, name, state ? 0700 : 0755) == 0;
    int fd = openat(volume, name, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    if (fd < 0) return false;
    bool ok = false;
    if (state && created && (fchown(fd, 65534, 65534) || fchmod(fd, 0700))) goto done;
    if (fstat(volume, &parent) || fstat(fd, &item) || item.st_dev != parent.st_dev ||
        (state && (item.st_uid != 65534 || item.st_gid != 65534 || (item.st_mode & 0777) != 0700))) goto done;
    char source[64];
    snprintf(source, sizeof source, "/proc/self/fd/%d", fd);
    if (mkdir(target, 0700) || mount(source, target, NULL, MS_BIND, NULL)) goto done;
    unsigned long flags = MS_BIND | MS_REMOUNT | MS_NOSUID | MS_NODEV | MS_NOEXEC;
    ok = !mount(NULL, target, NULL, flags | (state ? 0 : MS_RDONLY), NULL);
    if (!ok) umount(target);
done:
    close(fd);
    return ok;
}

static void books_volume(const char *path, const char *target, bool state, bool create) {
    int volume = open(path, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    if (volume < 0) return;
    books_directory(volume, state ? "books-state" : "books", target, state, create);
    close(volume);
}

static void books_card(const char *target, const char *scratch) {
    int card = diamond_sd_find_mounted(true);
    bool temporary = card == -1;
    if (temporary) card = diamond_sd_mount_card(scratch, true);
    if (card < 0) return;
    books_directory(card, "books", target, false, !temporary);
    close(card);
    if (temporary) umount(scratch);
}
