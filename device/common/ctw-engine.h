/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#ifndef DIAMOND_CTW_ENGINE_H
#define DIAMOND_CTW_ENGINE_H

/* Shared by the initramfs tools. The caller owns media selection, the pinned
 * public key and exclusive access to a verified, bounded installation slot.
 * Define _FILE_OFFSET_BITS=64 before including system headers on ARM32. */
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>
#ifdef __linux__
#include <sys/ioctl.h>
#endif

_Static_assert(sizeof(off_t) >= 8, "CTW requires 64-bit file offsets");
extern int crypto_sign_ed25519_verify_detached(const unsigned char *, const unsigned char *,
                                                unsigned long long, const unsigned char *);
extern int crypto_hash_sha256(unsigned char *, const unsigned char *, unsigned long long);
extern size_t crypto_hash_sha256_statebytes(void);
extern int crypto_hash_sha256_init(void *);
extern int crypto_hash_sha256_update(void *, const unsigned char *, unsigned long long);
extern int crypto_hash_sha256_final(void *, unsigned char *);

enum {
    CTW3_APPS = 1, CTW3_BOOT = 2,
    CTW3_BLOCK = 4u << 20, CTW3_BLOCKS = 512,
    CTW3_HEADER = 64, CTW3_SIGNATURE = 64, CTW3_TAG = 17
};

struct ctw3_image {
    int manifest, directory;
    unsigned blocks;
    uint64_t length, version;
    unsigned char data[CTW3_HEADER + CTW3_BLOCKS * 32 + CTW3_SIGNATURE];
    unsigned char changed[CTW3_BLOCKS];
};

static uint64_t ctw3_le(const unsigned char *p, unsigned n) {
    uint64_t v = 0;
    while (n) v = (v << 8) | p[--n];
    return v;
}

static int ctw3_io(int fd, unsigned char *buf, size_t n, off_t off, int writing) {
    while (n) {
        ssize_t r = writing ? pwrite(fd, buf, n, off) : pread(fd, buf, n, off);
        if (r < 0 && errno == EINTR) continue;
        if (r <= 0) return -1;
        off += r;
        buf += r;
        n -= r;
    }
    return 0;
}

static int ctw3_file(int dirfd, const char *name, struct stat *st) {
    int fd = openat(dirfd, name, O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK);
    if (fd >= 0 && (fstat(fd, st) || !S_ISREG(st->st_mode))) {
        close(fd);
        errno = EINVAL;
        return -1;
    }
    return fd;
}

/* Only lengths bounded by the fixed arrays are consumed before authentication.
 * On success the caller keeps the manifest fd through all boot payload reads. */
static int ctw3_open(struct ctw3_image *im, int dirfd, unsigned board, unsigned arch,
                     int kind, uint64_t installed, const unsigned char key[32]) {
    if ((kind != CTW3_APPS && kind != CTW3_BOOT) || (arch != 32 && arch != 64) ||
        board > 3 || (kind == CTW3_BOOT && !board) || (arch == 64 && board > 1)) return -1;
    struct stat st;
    int fd = ctw3_file(dirfd, kind == CTW3_APPS ? "apps.ctw" : "update.ctw", &st);
    if (fd < 0) return errno == ENOENT ? 0 : -1;
    unsigned char *p = im->data;
    int result = -1;
    if (ctw3_io(fd, p, CTW3_HEADER, 0, 0) || memcmp(p, "DMCTW003", 8) ||
        p[8] != kind || ctw3_le(p + 28, 4) != CTW3_BLOCK) goto out;
    im->version = ctw3_le(p + 12, 8);
    im->length = ctw3_le(p + 20, 8);
    if (!im->version || im->length < (kind == CTW3_APPS ? CTW3_TAG : 8u) ||
        im->length > (kind == CTW3_APPS ? 2ull << 30 : 32ull << 20)) goto out;
    im->blocks = (unsigned)((im->length + CTW3_BLOCK - 1) / CTW3_BLOCK);
    size_t body = CTW3_HEADER + 32 * im->blocks;
    if ((uint64_t)st.st_size != body + CTW3_SIGNATURE + (kind == CTW3_BOOT ? im->length : 0) ||
        ctw3_io(fd, p + CTW3_HEADER, body - CTW3_HEADER + CTW3_SIGNATURE, CTW3_HEADER, 0) ||
        crypto_sign_ed25519_verify_detached(p + body, p, body, key)) goto out;
    if (p[9] != arch || ctw3_le(p + 10, 2) != (kind == CTW3_APPS ? 0 : board) ||
        im->version <= installed) {
        result = 0;
        goto out;
    }
    im->manifest = fd;
    im->directory = dirfd;
    return 1;
out:
    close(fd);
    return result;
}

/* Probe only the signed metadata. Always re-open and verify before applying. */
static inline int ctw3_check(int dirfd, unsigned board, unsigned arch, int kind,
                             uint64_t installed, const unsigned char key[32], uint64_t *size) {
    struct ctw3_image im;
    int ret = ctw3_open(&im, dirfd, board, arch, kind, installed, key);
    if (ret == 1) {
        *size = im.length;
        close(im.manifest);
    }
    return ret;
}

static size_t ctw3_length(const struct ctw3_image *im, unsigned i) {
    uint64_t left = im->length - (uint64_t)i * CTW3_BLOCK;
    return left < CTW3_BLOCK ? (size_t)left : CTW3_BLOCK;
}

static int ctw3_matches(const struct ctw3_image *im, unsigned i, const unsigned char *buf) {
    unsigned char digest[32];
    return !crypto_hash_sha256(digest, buf, ctw3_length(im, i)) &&
           !memcmp(digest, im->data + CTW3_HEADER + 32 * i, 32);
}

/* Every filename comes from a signed digest. The tag records the first release
 * of this part so an unchanged block can be shared by newer releases. */
static int ctw3_source(const struct ctw3_image *im, unsigned i, unsigned char *buf) {
    size_t n = ctw3_length(im, i);
    if (im->data[8] == CTW3_BOOT) {
        off_t start = CTW3_HEADER + 32 * im->blocks + CTW3_SIGNATURE;
        if (ctw3_io(im->manifest, buf, n, start + (off_t)i * CTW3_BLOCK, 0)) return -1;
    } else {
        const unsigned char *hash = im->data + CTW3_HEADER + 32 * i;
        const char hex[] = "0123456789abcdef";
        char name[64 + sizeof(".ctw")];
        for (unsigned j = 0; j < 32; ++j) {
            name[2 * j] = hex[hash[j] >> 4];
            name[2 * j + 1] = hex[hash[j] & 15];
        }
        memcpy(name + 64, ".ctw", sizeof(".ctw"));
        struct stat st;
        int part = ctw3_file(im->directory, name, &st);
        if (part < 0) {
            if (errno != ENOENT) return -1;
            /* Zero blocks have no file. Their signed digest must still match. */
            memset(buf, 0, n);
        } else {
            unsigned char tag[CTW3_TAG];
            int bad = (uint64_t)st.st_size != n + sizeof tag ||
                      ctw3_io(part, tag, sizeof tag, 0, 0) || memcmp(tag, "DMBLK003", 8) ||
                      tag[8] != im->data[9] || !ctw3_le(tag + 9, 8) ||
                      ctw3_le(tag + 9, 8) > im->version || ctw3_io(part, buf, n, sizeof tag, 0);
            close(part);
            if (bad) return -1;
        }
    }
    return ctw3_matches(im, i, buf) ? 0 : -1;
}

/* Authenticate the whole prospective image before touching storage. A delta
 * may omit a part only when the slot already contains those exact bytes. */
static int ctw3_preflight(struct ctw3_image *im, int fd, uint64_t existing, unsigned char *buf) {
    void *state = malloc(crypto_hash_sha256_statebytes());
    if (!state) return -1;
    int result = -1;
    unsigned char hash[32];
    if (crypto_hash_sha256_init(state)) goto out;
    for (unsigned i = 0; i < im->blocks; ++i) {
        off_t off = (off_t)i * CTW3_BLOCK;
        size_t n = ctw3_length(im, i);
        im->changed[i] = 1;
        if (im->data[8] == CTW3_APPS && (uint64_t)off + n <= existing) {
            if (ctw3_io(fd, buf, n, off, 0)) goto out;
            im->changed[i] = !ctw3_matches(im, i, buf);
        }
        if (im->changed[i] && ctw3_source(im, i, buf)) goto out;
        if (i == 0) {
            if (im->data[8] == CTW3_BOOT) {
                if (memcmp(buf, "ANDROID!", 8)) goto out;
            } else if (memcmp(buf, "DMAPP003", 8) || buf[8] != im->data[9] ||
                       ctw3_le(buf + 9, 8) != im->version) goto out;
        }
        if (crypto_hash_sha256_update(state, buf, n)) goto out;
    }
    if (!crypto_hash_sha256_final(state, hash) && !memcmp(hash, im->data + 32, 32)) result = 0;
out:
    free(state);
    return result;
}

static int ctw3_sync(int fd, int block_device) {
    if (fsync(fd)) return -1;
#ifdef __linux__
    if (block_device) return ioctl(fd, 0x1261 /* BLKFLSBUF */, 0);
    (void)posix_fadvise(fd, 0, 0, POSIX_FADV_DONTNEED);
#else
    (void)block_device;
#endif
    return 0;
}

/* 0 absent, different target or old. 1 installed. -1 refused before mutation.
 * -2 installation interrupted or readback failed. Never mount after -2.
 * Only a caller-authorized regular image file may change length. */
static inline int ctw3_apply(int dirfd, int fd, uint64_t capacity, int regular_file,
                             unsigned board, unsigned arch, int kind, uint64_t installed,
                             const unsigned char key[32]) {
    struct ctw3_image im;
    int result = ctw3_open(&im, dirfd, board, arch, kind, installed, key);
    if (result != 1) return result;
    result = -1;
    unsigned char *buf = NULL;
    struct stat st;
    int flags = fcntl(fd, F_GETFL);
    if (im.length > capacity || fstat(fd, &st) || (flags & (O_ACCMODE | O_APPEND)) != O_RDWR ||
        (!S_ISREG(st.st_mode) && (regular_file || !S_ISBLK(st.st_mode)))) goto out;
    uint64_t existing = S_ISREG(st.st_mode) ? (uint64_t)st.st_size : capacity;
    if (!regular_file && existing < im.length) goto out;
    buf = malloc(CTW3_BLOCK);
    if (!buf || ctw3_preflight(&im, fd, existing, buf)) goto out;
    if (regular_file && existing != im.length) {
        if (ftruncate(fd, (off_t)im.length)) goto out;
        result = -2;
    }
    /* Keep the previous header/version until all other changed blocks have
     * been flushed and verified. Recheck each removable-media read immediately
     * before writing the exact same buffer to the bounded slot. */
    for (unsigned pass = 0; pass < 2; ++pass) {
        unsigned first = pass ? 0 : 1, end = pass ? 1 : im.blocks;
        for (unsigned i = first; i < end; ++i) {
            if (!im.changed[i]) continue;
            if (ctw3_source(&im, i, buf)) goto out;
            result = -2;
            if (ctw3_io(fd, buf, ctw3_length(&im, i), (off_t)i * CTW3_BLOCK, 1)) goto out;
        }
        if (ctw3_sync(fd, S_ISBLK(st.st_mode))) goto out;
        for (unsigned i = first; i < end; ++i) {
            if (im.changed[i] && (ctw3_io(fd, buf, ctw3_length(&im, i), (off_t)i * CTW3_BLOCK, 0) ||
                                  !ctw3_matches(&im, i, buf))) goto out;
        }
    }
    result = 1;
out:
    free(buf);
    close(im.manifest);
    return result;
}
#endif
