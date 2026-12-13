// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
#pragma once
#include "android-sd.h"

static bool neogeo_slug(const char *id) {
    size_t n = strlen(id);
    return n && n <= 63 && id[0] != '-' && strcmp(id, "neogeo") &&
           strspn(id, "abcdefghijklmnopqrstuvwxyz0123456789-") == n;
}

// The card need not be mounted outside the application. Let the same trusted
// client enumerate signed receipts in a private mount namespace, without X.
static int neogeo_library(const char *root) {
    if (geteuid() || unshare(CLONE_NEWNS) ||
        mount(NULL, "/", NULL, MS_REC | MS_PRIVATE, NULL) || chdir(root) ||
        mount("tmpfs", "tmp", "tmpfs", MS_NOSUID | MS_NODEV, "mode=0755,size=1m")) return 1;
    int card = diamond_sd_mounted_root();
    if (card == -1) card = diamond_sd_unmounted_root("tmp/card");
    if (card < 0) return 0;
    int home = openat(card, "NeoGeo", O_DIRECTORY | O_NOFOLLOW | O_RDONLY | O_CLOEXEC);
    struct stat st, base;
    if (home < 0 || fstat(home, &st) || fstat(card, &base) || st.st_dev != base.st_dev ||
        st.st_uid != 65534 || st.st_gid != 65534 || (st.st_mode & 0777) != 0700) return 0;
    char source[64];
    snprintf(source, sizeof source, "/proc/self/fd/%d", home);
    if (mkdir("tmp/diamond-neogeo", 0700) ||
        mount(source, "tmp/diamond-neogeo", NULL, MS_BIND, NULL) ||
        chroot(".") || chdir("/") || setgroups(0, NULL) || setgid(65534) || setuid(65534) ||
        prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0)) return 1;
    execl("/usr/bin/neogeo", "neogeo", "--library", (char *)NULL);
    return 1;
}
