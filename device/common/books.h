// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
#pragma once
#include "android-sd.h"

// Give the reader individual read-only books directories, never the card root.
// Only the small private reading-position directory is writable across sessions.
static void books_volume(const char *path, const char *target, bool state, bool create) {
    int volume = open(path, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    if (volume < 0) return;
    diamond_bind_directory(volume, state ? "books-state" : "books", target, state, create);
    close(volume);
}

static void books_card(const char *target, const char *scratch) {
    int card = diamond_sd_find_mounted(true);
    bool temporary = card == -1;
    if (temporary) card = diamond_sd_mount_card(scratch, true);
    if (card < 0) return;
    diamond_bind_directory(card, "books", target, false, !temporary);
    close(card);
    if (temporary) umount(scratch);
}
