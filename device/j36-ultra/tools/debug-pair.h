/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#ifndef DIAMOND_DEBUG_PAIR_H
#define DIAMOND_DEBUG_PAIR_H
#include <sys/random.h>
#include <time.h>
#include "debug-ipc.h"

/* Stable libsodium ABI. OpenSSH signs a namespaced SSHSIG over the USB challenge. */
extern int crypto_sign_ed25519_verify_detached(const unsigned char *, const unsigned char *, unsigned long long, const unsigned char *);
extern int crypto_hash_sha512(unsigned char *, const unsigned char *, unsigned long long);
extern int crypto_hash_sha256(unsigned char *, const unsigned char *, unsigned long long);

struct trust_paths { const char *store, *temporary, *ready, *dashboard; };
struct pairing {
    unsigned char nonce[32], key[32];
    char identity[65], name[64];
    int challenge, proven, authorized, prompt_dir;
    struct dashboard_call consent;
    time_t expires;
};

static void pairing_reset(struct pairing *p)
{
    if (p->consent.fd >= 0) close(p->prompt_dir);
    dashboard_close(&p->consent);
    *p = (struct pairing){ .consent.fd = -1 };
}

static void hex_encode(const unsigned char *bytes, size_t n, char *out)
{
    static const char digits[] = "0123456789abcdef";
    for (size_t i = 0; i < n; ++i) { *out++ = digits[bytes[i] >> 4]; *out++ = digits[bytes[i] & 15]; }
    *out = 0;
}

static int hex_decode(const char *text, unsigned char *out, size_t n)
{
    if (strlen(text) != 2*n) return -1;
    for (size_t i = 0; i < n; ++i) {
        unsigned value = 0;
        for (int j = 0; j < 2; ++j) {
            unsigned char c = *text++;
            if (c >= '0' && c <= '9') value = 16*value + c - '0';
            else if (c >= 'a' && c <= 'f') value = 16*value + c - 'a' + 10;
            else return -1;
        }
        out[i] = value;
    }
    return 0;
}

static int trust_directory(const char *path, int create)
{
    if (create && mkdir(path, 0700) && errno != EEXIST) return -1;
    int fd = open(path, O_RDONLY | O_DIRECTORY | O_CLOEXEC | O_NOFOLLOW);
    if (fd < 0) return -1;
    struct stat st;
    if (fstat(fd, &st) || st.st_uid != geteuid() || (st.st_mode & 0077)) {
        close(fd); errno = EACCES; return -1;
    }
    return fd;
}

static int known_key(const char *path, const char *key)
{
    int dir = trust_directory(path, 0);
    if (dir < 0) return 0;
    struct stat st;
    int known = !fstatat(dir, key, &st, AT_SYMLINK_NOFOLLOW) && S_ISREG(st.st_mode) &&
        st.st_uid == geteuid() && !(st.st_mode & 0077) && st.st_size > 0;
    close(dir);
    return known;
}

static int still_paired(const struct trust_paths *paths, const char *key)
{
    return (!access(paths->ready, F_OK) && known_key(paths->store, key)) ||
        known_key(paths->temporary, key);
}

static int trust_key(const char *path, struct pairing *p)
{
    int dir = trust_directory(path, 1);
    if (dir < 0) return -1;
    int fd = openat(dir, p->identity, O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW|O_CLOEXEC, 0600);
    int error = 0;
    if (fd < 0) { if (errno != EEXIST || !known_key(path,p->identity)) error = errno; }
    else {
        size_t len = strlen(p->name);
        if (write(fd,p->name,len) != (ssize_t)len || fsync(fd) || fsync(dir)) {
            error = errno ? errno : EIO;
            unlinkat(dir,p->identity,0);
        }
        close(fd);
    }
    close(dir);
    errno = error;
    return error ? -1 : 0;
}

static int pair_text(const char *text) { return snprintf(reply, sizeof reply, "%s\n", text); }
static int pair_error(int error) { errno = error; return -1; }
static time_t pair_time(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC,&t); return t.tv_sec; }

/* Returns -2 for commands outside the handshake. A proof is valid for one fresh nonce. */
static int pairing_command(struct pairing *p, char *command, const struct trust_paths *paths)
{
    int persistent = access(paths->ready, F_OK) == 0;
    if (!strcmp(command, "challenge")) {
        pairing_reset(p);
        ssize_t n;
        do n = getrandom(p->nonce, sizeof p->nonce, 0); while (n < 0 && errno == EINTR);
        if (n != sizeof p->nonce) return pair_error(EIO);
        p->challenge = 1;
        hex_encode(p->nonce,sizeof p->nonce,reply);
        return 64;
    }
    if (!strncmp(command,"prove ",6)) {
        unsigned char signature[64];
        char *key = command+6, *sig = strchr(key,' ');
        if (!p->challenge || !sig) return pair_error(EACCES);
        p->challenge = 0;
        *sig++ = 0;
        if (hex_decode(key,p->key,32) || hex_decode(sig,signature,64)) return pair_error(EINVAL);
        static const unsigned char prefix[] = "SSHSIG\0\0\0\x0b" "diamond-usb\0\0\0\0\0\0\0\x06sha512\0\0\0\x40";
        unsigned char signed_message[sizeof prefix - 1 + 64];
        memcpy(signed_message, prefix, sizeof prefix - 1);
        crypto_hash_sha512(signed_message + sizeof prefix - 1, p->nonce, sizeof p->nonce);
        if (crypto_sign_ed25519_verify_detached(signature,signed_message,sizeof signed_message,p->key))
            return pair_error(EACCES);
        strcpy(p->identity,key);
        p->proven = 1;
        p->authorized = still_paired(paths,key);
        return pair_text(p->authorized ? "trusted" : "unpaired");
    }
    if (!strncmp(command,"pair ",5)) {
        if (!p->proven || p->authorized || p->consent.fd >= 0) return pair_error(EACCES);
        const char *name = command+5;
        size_t n = strlen(name);
        if (!n || n >= sizeof p->name) return pair_error(EINVAL);
        for (size_t i=0;i<n;++i) if ((unsigned char)name[i]<32 || name[i]==127) return pair_error(EINVAL);
        strcpy(p->name,name);
        unsigned char digest[32]; char fingerprint[25], message[128];
        crypto_hash_sha256(digest,p->key,sizeof p->key);
        hex_encode(digest,12,fingerprint);
        snprintf(message,sizeof message,"PAIR %s %s",fingerprint,p->name);
        // Keep the original directory open while the prompt is visible.
        // Revoke All retires it under the same lock used to save consent.
        p->prompt_dir = trust_directory(paths->temporary, 1);
        if (p->prompt_dir < 0) return -1;
        if (dashboard_send(&p->consent, paths->dashboard, message)) {
            close(p->prompt_dir);
            return -1;
        }
        p->expires = pair_time()+65;
        return pair_text("pending");
    }
    if (!strcmp(command,"pair-result")) {
        if (p->consent.fd < 0) return pair_error(EACCES);
        char result[96];
        ssize_t n=recv(p->consent.fd,result,sizeof result-1,0);
        if (n < 0 && errno==EAGAIN && pair_time()<p->expires) return pair_text("pending");
        dashboard_close(&p->consent);
        struct stat st;
        int error = n <= 0 ? ETIMEDOUT : EACCES;
        if (n == 5 && !memcmp(result,"allow",5) && !flock(p->prompt_dir,LOCK_EX) &&
            !fstat(p->prompt_dir,&st) && st.st_nlink) {
            error = trust_key(persistent ? paths->store : paths->temporary,p) ? errno : 0;
        }
        close(p->prompt_dir);
        if (error) return pair_error(error);
        p->authorized=1;
        return pair_text(persistent ? "paired" : "paired for this boot");
    }
    if (!strcmp(command,"unpair")) {
        if (!p->authorized) return pair_error(EACCES);
        const char *stores[] = { paths->temporary, paths->store };
        for (size_t i=0; i < (persistent ? 2u : 1u); ++i) {
            int dir=trust_directory(stores[i],0);
            if (dir < 0) { if (errno!=ENOENT) return -1; continue; }
            int error=unlinkat(dir,p->identity,0) && errno!=ENOENT ? errno : 0;
            if (!error && fsync(dir)) error=errno;
            close(dir);
            if (error) return pair_error(error);
        }
        pairing_reset(p);
        return pair_text("unpaired");
    }
    return -2;
}
#endif
