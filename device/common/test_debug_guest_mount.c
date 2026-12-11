/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
/*
 * Run in an unprivileged user namespace: unshare -Urnm ./test <empty-directory>.
 * Mount source before cloning again, so both APK and directory FDs actually
 * belong to the old namespace. No block device or existing mount is changed.
 */
#define _GNU_SOURCE
#include <assert.h>
#include <sched.h>
#include <sys/statvfs.h>
#include "debug-apk.h"

int main(int argc, char **argv)
{
    assert(argc == 2);
    assert(mount(NULL, "/", NULL, MS_REC|MS_PRIVATE, NULL) == 0);
    assert(mount("tmpfs", argv[1], "tmpfs", MS_NOSUID|MS_NODEV, "size=1m") == 0);
    assert(chdir(argv[1]) == 0);
    assert(mkdir("tmp", 0700) == 0);
    assert(mkdir("source", 0700) == 0);
    int source = open("source/base.apk", O_CREAT|O_EXCL|O_RDWR|O_CLOEXEC, 0644);
    char bytes[32] = "PK\003\004";
    assert(source >= 0 && write(source, bytes, sizeof bytes) == sizeof bytes);
    int directory = open("source", O_RDONLY|O_CLOEXEC|O_DIRECTORY);
    assert(directory >= 0);
    char apk_path[PATH_MAX], directory_path[PATH_MAX], stale_path[PATH_MAX];
    assert(diamond_debug_guest_source(source, apk_path) == 0);
    assert(diamond_debug_guest_source(directory, directory_path) == 0);
    int orphan = open("orphan", O_CREAT|O_EXCL|O_RDWR|O_CLOEXEC, 0644);
    assert(orphan >= 0 && diamond_debug_guest_source(orphan, stale_path) == 0);
    assert(unshare(CLONE_NEWNS) == 0);
    assert(mount(NULL, "/", NULL, MS_REC|MS_PRIVATE, NULL) == 0);
    assert(diamond_debug_apk_check(source, "base.apk") == 0);
    assert(diamond_debug_apk_check(source, "base.elf") < 0);
    if (diamond_debug_apk_mount(source, apk_path, argv[1])) { perror("diamond_debug_apk_mount"); return 1; }

    struct stat content, pinned;
    struct statvfs options;
    assert(fstat(source, &pinned) == 0);
    assert(lstat("tmp/diamond-debug.apk", &content) == 0);
    assert(pinned.st_ino == content.st_ino && pinned.st_dev == content.st_dev);
    assert(statvfs("tmp/diamond-debug.apk", &options) == 0);
    assert((options.f_flag & (ST_RDONLY|ST_NOSUID|ST_NODEV|ST_NOEXEC)) ==
           (ST_RDONLY|ST_NOSUID|ST_NODEV|ST_NOEXEC));
    assert(open("tmp/diamond-debug.apk", O_WRONLY) < 0 && errno == EROFS);

    assert(mkdir("guest", 0700) == 0);
    assert(diamond_debug_guest_bind(directory, directory_path, "guest", false) == 0);
    assert(lstat("guest/base.apk", &content) == 0 && content.st_ino == pinned.st_ino);
    assert(statvfs("guest/base.apk", &options) == 0);
    assert((options.f_flag & (ST_RDONLY|ST_NOSUID|ST_NODEV|ST_NOEXEC)) ==
           (ST_RDONLY|ST_NOSUID|ST_NODEV));

    int stale = open("stale", O_CREAT|O_EXCL|O_RDWR|O_CLOEXEC, 0644);
    assert(stale >= 0 && unlink("orphan") == 0);
    int replacement = open("orphan", O_CREAT|O_EXCL|O_RDWR|O_CLOEXEC, 0644);
    assert(replacement >= 0);
    assert(diamond_debug_guest_bind(orphan, stale_path, "stale", true) < 0 && errno == ESTALE);
    assert(lstat("stale", &content) == 0 && content.st_size == 0);
    close(stale); close(replacement);
    assert(diamond_debug_apk_available(argv[1]) < 0);
    close(orphan); close(directory); close(source);
    return 0;
}
