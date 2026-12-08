/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
/* Signed trailer for a Linux ROMFS with a board-specific file layout.
 * authenticate() validates the manifest before using any image size or offset.
 * CTW01 keeps the original full-size apps image; CTW02 permits compact images.
 * The update process keeps its USB fd open and revalidates each write buffer. */
#include "update-key.h"
#include <stdint.h>
#include <sys/ioctl.h>

#define CTW_CHUNK (1024u * 1024u)
#define APPS_BYTES (1200u * CTW_CHUNK) /* Physical partition capacity, not payload size. */
#define BOOT_LIMIT (9u * CTW_CHUNK)
#define MANIFEST_BASE 69u

extern size_t crypto_hash_sha256_statebytes(void);
extern int crypto_hash_sha256_init(void *);
extern int crypto_hash_sha256_update(void *, const unsigned char *, unsigned long long);
extern int crypto_hash_sha256_final(void *, unsigned char *);

struct update {
    int fd;
    uint32_t bytes, apps, boot, manifest_size;
    unsigned char manifest[MANIFEST_BASE + 1209 * 32], sig[64];
};

static uint32_t ctw_u32(const unsigned char *b) {
    return (uint32_t)b[0]<<24 | (uint32_t)b[1]<<16 | (uint32_t)b[2]<<8 | b[3];
}

static int exact_io(int fd, unsigned char *b, size_t n, off_t at, int write_data) {
    while (n) {
        ssize_t rc = write_data ? pwrite(fd,b,n,at) : pread(fd,b,n,at);
        if (rc < 0 && errno == EINTR) continue;
        if (rc <= 0) return -1;
        n -= rc; at += rc; b += rc;
    }
    return 0;
}

static int authenticate(struct update *u) {
    unsigned char head[16];
    struct stat st;
    u->apps = u->boot = 0;
    if (fstat(u->fd,&st) || !S_ISREG(st.st_mode) ||
        exact_io(u->fd,head,sizeof head,0,0) || memcmp(head,"-rom1fs-",8)) return -1;
    u->bytes = ctw_u32(head+8);
    /* Only bounded envelope lengths are used before signature verification.
     * The signed apps/boot sizes below determine all payload offsets. */
    if (u->bytes < 128u || u->bytes > APPS_BYTES + BOOT_LIMIT + 1024u ||
        st.st_size < (off_t)u->bytes + (off_t)MANIFEST_BASE + 64 ||
        st.st_size > (off_t)u->bytes + (off_t)sizeof u->manifest + 64) return -1;
    u->manifest_size = st.st_size - u->bytes - 64;
    unsigned char *m = u->manifest;
    if (exact_io(u->fd,m,u->manifest_size,u->bytes,0) ||
        exact_io(u->fd,u->sig,64,st.st_size-64,0) ||
        crypto_sign_ed25519_verify_detached(u->sig,m,u->manifest_size,release_key)) return -1;
    uint32_t apps = ctw_u32(m+12), boot = ctw_u32(m+16);
    int legacy = !memcmp(m,"J36CTW01",8);
    if ((!legacy && memcmp(m,"J36CTW02",8)) || ctw_u32(m+8)!=u->bytes ||
        !apps || apps>APPS_BYTES || apps%CTW_CHUNK || (legacy && apps!=APPS_BYTES) ||
        !boot || boot>BOOT_LIMIT || boot%512 ||
        u->bytes!=((128u+apps+boot+1023u)&~1023u) ||
        u->manifest_size!=MANIFEST_BASE+32u*(apps/CTW_CHUNK+(boot+CTW_CHUNK-1)/CTW_CHUNK)) return -1;
    u->apps = apps;
    u->boot = boot;
    return 0;
}

static int verify_rom(const struct update *u, unsigned char *buf) {
    void *state = malloc(crypto_hash_sha256_statebytes());
    if (!state) return -1;
    unsigned char hash[32];
    int rc = crypto_hash_sha256_init(state);
    for (uint32_t pos=0; !rc && pos<u->bytes;) {
        uint32_t n=u->bytes-pos;
        if (n>CTW_CHUNK) n=CTW_CHUNK;
        rc=exact_io(u->fd,buf,n,pos,0) || crypto_hash_sha256_update(state,buf,n);
        pos+=n;
    }
    if (!rc) rc=crypto_hash_sha256_final(state,hash) || memcmp(hash,u->manifest+37,32);
    free(state);
    return rc;
}

static int transfer_slot(const struct update *u, unsigned char *buf, int target, int boot, int readback) {
    uint32_t size=boot ? u->boot : u->apps;
    uint32_t start=boot ? 128u+u->apps : 96u;
    const unsigned char *expected=u->manifest+MANIFEST_BASE+(boot ? (u->apps/CTW_CHUNK)*32u : 0);
    unsigned char hash[32];
    for (uint32_t pos=0; pos<size; expected+=32) {
        uint32_t n=size-pos;
        if (n>CTW_CHUNK) n=CTW_CHUNK;
        if (exact_io(readback ? target : u->fd,buf,n,readback ? pos : start+pos,0) ||
            crypto_hash_sha256(hash,buf,n) || memcmp(hash,expected,32)) return -1;
        if (!readback && target>=0 && exact_io(target,buf,n,pos,1)) return -1;
        pos+=n;
    }
    return 0;
}

static int update_command(int argc,char **argv) {
    struct update u;
    if (argc!=3 && argc!=6) return 2;
    u.fd=open(argv[2],O_RDONLY|O_NOFOLLOW|O_NONBLOCK|O_CLOEXEC);
    if (u.fd<0 || authenticate(&u)) return 1;
    char id[65];
    hex_encode(u.manifest+37,32,id);
    if (!strcmp(argv[1],"--ctw-identify") && argc==3) {
        printf("%s %.17s\n",id,u.manifest+20);
        return 0;
    }
    int install=!strcmp(argv[1],"--ctw-install") && argc==6;
    if (!install && (argc!=3 || strcmp(argv[1],"--ctw-verify"))) return 2;
    if (install && strcmp(id,argv[3])) return 1;
    unsigned char *buf=malloc(CTW_CHUNK);
    if (!buf || verify_rom(&u,buf)) return 1;
    for (int boot=0; boot<=1; ++boot) {
        if (transfer_slot(&u,buf,-1,boot,0)) return 1;
    }
    if (install) {
        for (int boot=0; boot<=1; ++boot) {
            int fd=open(argv[4+boot],O_RDWR|O_EXCL|O_NOFOLLOW|O_CLOEXEC);
            uint64_t capacity=0;
            if (fd<0 || ioctl(fd,_IOR(0x12,114,size_t),&capacity) ||
                capacity!=(boot ? BOOT_LIMIT : APPS_BYTES) ||
                transfer_slot(&u,buf,fd,boot,0) || fsync(fd) ||
                ioctl(fd,0x1261,0) || transfer_slot(&u,buf,fd,boot,1) || close(fd)) return 1;
        }
    }
    free(buf);
    return 0;
}
