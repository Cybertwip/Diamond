/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
/* Diamond's post-install update. Never interpret OEM PKG files as Diamond. */
#include "usb_update.h"
#include "update-key.h"
#include <string.h>
#include <wolfssl/wolfcrypt/ed25519.h>
#include <wolfssl/wolfcrypt/sha256.h>

enum { HEADER = 128, MANIFEST = 64, DIGEST = 32 };
static uint32_t le32(const uint8_t *p) {
    return p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

/* Little-endian lengths precede the three contiguous payloads. No load
 * addresses are accepted from the media. The board owns its memory map. */
int tv_linux_parse(const uint8_t *data, uint32_t bytes, struct tv_linux *out) {
    if (!data || !out || bytes < 12) return -1;
    uint32_t kernel = le32(data), dtb = le32(data+4), initrd = le32(data+8);
    if (kernel < 48 || kernel > bytes-12 || dtb < 40 || dtb > bytes-12-kernel ||
        initrd < 18 || initrd != bytes-12-kernel-dtb) return -1;
    const uint8_t *k = data+12, *f = k+kernel, *r = f+dtb;
    if (le32(k+36) != 0x016f2818 || le32(k+44) < le32(k+40) ||
        le32(k+44)-le32(k+40) != kernel || le32(f) != 0xedfe0dd0 ||
        __builtin_bswap32(le32(f+4)) != dtb || memcmp(r, "\x1f\x8b\x08", 3)) return -1;
    *out = (struct tv_linux){k, f, r, kernel, dtb, initrd};
    return 0;
}

static int authenticate(const uint8_t *file, uint32_t bytes, int ram_only) {
#ifdef TV_RAM_BOOT
    static const char board[16] = "qemu-versatile";
#else
    static const char board[16] = "vizio-m260va-mx";
#endif
    if (bytes <= HEADER || memcmp(file, ram_only ? "DMLX0001" : "DMTV0001", 8) ||
        memcmp(file+8, board, sizeof(board)) || !le32(file+24) ||
        le32(file+28) != bytes - HEADER) return 0;
    ed25519_key key;
    if (wc_ed25519_init(&key)) return 0;
    int verified = 0;
    int rc = wc_ed25519_import_public(release_key, sizeof(release_key), &key);
    if (!rc) rc = wc_ed25519_verify_msg(file+MANIFEST, 64, file, MANIFEST, &verified, &key);
    wc_ed25519_free(&key);
    if (rc || verified != 1) return 0;

    wc_Sha256 hash;
    uint8_t digest[32];
    if (wc_InitSha256(&hash)) return 0;
    rc = wc_Sha256Update(&hash, file+HEADER, bytes-HEADER);
    if (!rc) rc = wc_Sha256Final(&hash, digest);
    wc_Sha256Free(&hash);
    return !rc && !memcmp(digest, file+DIGEST, sizeof(digest));
}

int tv_linux_verify(const uint8_t *file, uint32_t bytes, struct tv_linux *out) {
    if (!file || !authenticate(file, bytes, 1)) return -1;
    return tv_linux_parse(file+HEADER, bytes-HEADER, out);
}

enum update_result tv_usb_update(const struct tv_upgrade *io, struct tv_pending *pending) {
    if (!pending) return USB_UNAVAILABLE;
    struct tv_pending expected = *pending;
    pending->version = 0;
    if (!io) return USB_UNAVAILABLE;
    int can_install = io->prepare_inactive && io->read_inactive && io->write_inactive &&
                      io->schedule_trial && io->bank_bytes;
    if (!can_install && !io->run_linux) return USB_UNAVAILABLE;
    uint32_t length;
    enum update_result result = tv_read_fat(io, &length);
    if (result != USB_READY) return result;
    uint8_t *file = io->staging;
    int ram_only = length >= 8 && !memcmp(file, "DMLX0001", 8);
    struct tv_linux linux_image;
    if (ram_only) {
        if (tv_linux_verify(file, length, &linux_image)) return USB_INVALID;
        if (!io->run_linux) return USB_UNAVAILABLE;
    } else {
        if (!authenticate(file, length, 0)) return USB_INVALID;
        if (!can_install) return USB_UNAVAILABLE;
        if (length > io->bank_bytes) return USB_INVALID;
    }
    uint32_t version = le32(file+24);
    if (version < io->running_version || (!ram_only && version == io->running_version)) return USB_OLD;
    if (!expected.version) {
        pending->version = version;
        pending->ram_only = ram_only;
        memcpy(pending->digest, file+DIGEST, 32);
        return ram_only ? USB_RAM_READY : USB_READY;
    }
    if (expected.ram_only != ram_only || version != expected.version ||
        memcmp(expected.digest, file+DIGEST, 32)) return USB_CHANGED;
    if (ram_only) {
        io->run_linux(io->context, &linux_image);
        return USB_FAILED;  /* A successful handoff does not return. */
    }

    /* All writes target a separate bank. A failure before the final atomic
     * boot selection leaves the last confirmed bank selected. */
    void *ctx = io->context;
    if (io->prepare_inactive(ctx, length)) return USB_FAILED;
    for (uint32_t at = 0; at < length;) {
        uint32_t n = length-at < 4096 ? length-at : 4096;
        if (io->write_inactive(ctx, at, file+at, n)) return USB_FAILED;
        at += n;
    }
    if (io->read_inactive(ctx, 0, file, length) || !authenticate(file, length, 0) ||
        le32(file+24) != version || memcmp(expected.digest, file+DIGEST, 32)) return USB_FAILED;
    return io->schedule_trial(ctx, version) ? USB_FAILED : USB_RESTART;
}
