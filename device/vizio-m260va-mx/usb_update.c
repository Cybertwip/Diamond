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

static int authenticate(const uint8_t *file, uint32_t bytes) {
    if (bytes <= HEADER || memcmp(file, "DMTV0001vizio-m260va-mx", 24) ||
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

enum update_result tv_usb_update(const struct tv_upgrade *io, struct tv_pending *pending) {
    struct tv_pending expected = *pending;
    pending->version = 0;
    if (!io || !io->prepare_inactive || !io->read_inactive || !io->write_inactive ||
        !io->schedule_trial || !io->bank_bytes) return USB_UNAVAILABLE;
    uint32_t length;
    enum update_result result = tv_read_fat(io, &length);
    if (result != USB_READY) return result;
    uint8_t *file = io->staging;
    if (!authenticate(file, length)) return USB_INVALID;
    uint32_t version = le32(file+24);
    if (version <= io->running_version) return USB_OLD;
    if (!expected.version) {
        pending->version = version;
        memcpy(pending->digest, file+DIGEST, 32);
        return USB_READY;
    }
    if (version != expected.version || memcmp(expected.digest, file+DIGEST, 32)) return USB_CHANGED;

    /* All writes target a separate bank. A failure before the final atomic
     * boot selection leaves the last confirmed bank selected. */
    void *ctx = io->context;
    if (io->prepare_inactive(ctx, length)) return USB_FAILED;
    for (uint32_t at = 0; at < length;) {
        uint32_t n = length-at < 4096 ? length-at : 4096;
        if (io->write_inactive(ctx, at, file+at, n)) return USB_FAILED;
        at += n;
    }
    if (io->read_inactive(ctx, 0, file, length) || !authenticate(file, length) ||
        le32(file+24) != version || memcmp(expected.digest, file+DIGEST, 32)) return USB_FAILED;
    return io->schedule_trial(ctx, version) ? USB_FAILED : USB_RESTART;
}
