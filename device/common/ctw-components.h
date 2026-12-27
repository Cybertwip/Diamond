/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#ifndef DIAMOND_CTW_COMPONENTS_H
#define DIAMOND_CTW_COMPONENTS_H
/* A component is a signed sequence of files. Its block numbers are offsets
 * into that sequence, never offsets into ext4 or the full CTW3 image. */
#include <dirent.h>
#include <stdio.h>
#include <sys/statvfs.h>
#include "ctw-engine.h"

#define CMP_RUNTIME "opt/diamond/runtime/"
#define CMP_LICENSE "opt/diamond/share/licenses/"
#define CMP_STATE ".diamond-ctw"
#define CMP_DIR (O_RDONLY | O_DIRECTORY | O_CLOEXEC | O_NOFOLLOW)
enum { CMP_HEADER = 104, CMP_PATH = 4096, CMP_MAX = 128 };

struct cmp_stream {
    struct ctw3_image image;
    unsigned char id[32], content[32], *buf;
    unsigned files;
    uint64_t pos;
};

static int cmp_slug(const char *name) {
    size_t n = strlen(name);
    return n && n < 64 && name[0] != '-' && name[n-1] != '-' && !strstr(name, "--") &&
        strcmp(name, "full") && strcmp(name, "base") &&
        strspn(name, "abcdefghijklmnopqrstuvwxyz0123456789-") == n;
}

static int cmp_open(struct cmp_stream *s, int dir, const char *slug, unsigned arch,
                    const unsigned char *key) {
    struct stat st;
    int fd = ctw3_file(dir, "component.ctw", &st);
    if (fd < 0) return -1;
    struct ctw3_image *im = &s->image;
    /* The CTW3 block reader expects hashes at offset 64. Verify the native
     * component header first, then move only its authenticated hash array. */
    unsigned char raw[CMP_HEADER + CTW3_BLOCKS * 32 + CTW3_SIGNATURE];
    int result = -1;
    if (!cmp_slug(slug) || st.st_size < CMP_HEADER + 32 + CTW3_SIGNATURE ||
        (uint64_t)st.st_size > sizeof raw || ctw3_io(fd, raw, st.st_size, 0, 0)) goto done;
    size_t body = st.st_size - CTW3_SIGNATURE;
    char expected[64] = {0};
    memcpy(expected, slug, strlen(slug));
    if (crypto_sign_ed25519_verify_detached(raw + body, raw, body, key) ||
        memcmp(raw,"DMCMP001",8) || ctw3_le(raw+8,8) != arch ||
        ctw3_le(raw+32,4) != CTW3_BLOCK || memcmp(raw+40, expected, 64)) goto done;
    im->version = ctw3_le(raw+16,8);
    im->length = ctw3_le(raw+24,8);
    s->files = ctw3_le(raw+36,4);
    if (!im->version || !s->files || s->files > 65536 || im->length < s->files * 17ULL ||
        im->length > (uint64_t)CTW3_BLOCKS * CTW3_BLOCK) goto done;
    im->blocks = (im->length + CTW3_BLOCK - 1) / CTW3_BLOCK;
    /* Keep the exact signed identity for power-cut recovery. Content IDs
     * omit the release header and signature for cross-release comparisons. */
    if (body != CMP_HEADER + im->blocks * 32 || crypto_hash_sha256(s->id,raw,st.st_size) ||
        crypto_hash_sha256(s->content,raw+24,body-24)) goto done;
    im->directory = dir;
    im->data[8] = CTW_COMPONENT;
    im->data[9] = arch;
    memcpy(im->data + CTW3_HEADER, raw + CMP_HEADER, im->blocks * 32);
    result = 0;
done:
    close(fd);
    return result;
}

/* Authenticate each chunk again immediately before consuming it, even if
 * the card was swapped after preflight. Records may straddle chunks. */
static int cmp_read(struct cmp_stream *s, void *dst, int out, uint64_t size) {
    if (size > s->image.length - s->pos) return -1;
    for (uint64_t used = 0; used < size;) {
        size_t at = s->pos % CTW3_BLOCK;
        if (!at && ctw3_source(&s->image, s->pos / CTW3_BLOCK, s->buf)) return -1;
        size_t n = CTW3_BLOCK - at;
        if (n > size - used) n = size - used;
        if (dst) memcpy((char *)dst + used, s->buf + at, n);
        if (out >= 0 && ctw3_io(out, s->buf + at, n, used, 1)) return -1;
        s->pos += n;
        used += n;
    }
    return 0;
}

static int cmp_safe_path(const char *path, int link) {
    if (strncmp(path, CMP_RUNTIME, sizeof CMP_RUNTIME - 1) &&
        (link || (strcmp(path,"opt/diamond/bin/diamond-app-supervisor") &&
                  strncmp(path, CMP_LICENSE, sizeof CMP_LICENSE - 1)))) return 0;
    for (const char *p = path; p;) {
        size_t n = strcspn(p, "/");
        if (!n || n > 255 || (n == 1 && *p == '.') || (n == 2 && !memcmp(p,"..",2))) return 0;
        for (size_t i=0; i<n; ++i)
            if ((unsigned char)p[i] < 32 || p[i] == '\\' || p[i] == 127) return 0;
        p = p[n] ? p+n+1 : NULL;
    }
    return 1;
}

static int cmp_link(const char *path, const char *target) {
    if (!*target || *target == '/' || strchr(target,'\\')) return 0;
    int depth = 0;
    for (const char *p = path + sizeof CMP_RUNTIME - 1; *p; ++p) depth += *p == '/';
    for (const char *p = target; p;) {
        size_t n = strcspn(p,"/");
        if (n == 2 && !memcmp(p,"..",2)) --depth;
        else if (n && !(n == 1 && *p == '.')) ++depth;
        if (depth < 0) return 0;
        p = p[n] ? p+n+1 : NULL;
    }
    return depth > 0;
}

/* Never follow even an intermediate symlink in the installed tree. */
static int cmp_parent(int root, char *path, int create) {
    int dir = dup(root);
    for (char *p=path, *end; dir >= 0 && (end=strchr(p,'/')); p=end+1) {
        *end = 0;
        int next = openat(dir,p,CMP_DIR);
        if (next < 0 && create && errno == ENOENT && !mkdirat(dir,p,0755) && !fsync(dir))
            next = openat(dir,p,CMP_DIR);
        int saved = errno;
        *end = '/';
        close(dir);
        dir = next;
        errno = saved;
    }
    return dir;
}

static int cmp_version(int state, const char *name, uint64_t *v) {
    struct stat st;
    int fd = ctw3_file(state,name,&st);
    if (fd < 0) return errno == ENOENT ? 0 : -1;
    char text[22] = {0};
    int bad = st.st_size < 2 || st.st_size > 21 || ctw3_io(fd,(unsigned char *)text,st.st_size,0,0);
    close(fd);
    if (bad || text[0]=='0' || text[st.st_size-1]!='\n' ||
        strspn(text,"0123456789") != (size_t)st.st_size-1) return -1;
    errno = 0;
    *v = strtoull(text,NULL,10);
    return errno ? -1 : 1;
}

/* Dependency order and the former owners of each group's files. Wine's
 * compressed guest images used to be included in diamond-services. */
static const struct {
    const char *slug;
    const char *previous[20];
} cmp_groups[] = {
    {"system-runtime", {"7-zip", "aarch64-linux-gnu-libraries", "arm-linux-gnueabihf-libraries",
        "diamond-app-supervisor", "diamond-input", "diamond-services", "diamond-updater",
        "ffplay", "licenses", "python", "runtime-settings", "usr-bin", "usr-lib",
        "usr-libexec", "usr-sbin", "usr-share", "var-lib", NULL}},
    {"launcher-runtime", {"box86", "box64", "android-runtime", NULL}},
    {"windows-runtime", {"wine", "i386-linux-gnu-libraries", "x86-64-linux-gnu-libraries",
        "diamond-services", NULL}},
};
enum { CMP_GROUPS = sizeof cmp_groups / sizeof cmp_groups[0] };

/* Old Android streams included the shared launcher. Treat a missing or
 * stale marker as an old stream so it still protects those files. */
static int cmp_android_split(int state, uint64_t version) {
    struct stat st;
    int fd = ctw3_file(state,"android-runtime.content",&st);
    if (fd < 0) return errno == ENOENT ? 0 : -1;
    char prefix[24], text[88] = {0};
    int n = snprintf(prefix,sizeof prefix,"%llu ",(unsigned long long)version);
    int valid = st.st_size == n+65 && !ctw3_io(fd,(unsigned char *)text,st.st_size,0,0) &&
                !memcmp(text,prefix,n) && text[n+64] == '\n' &&
                strspn(text+n,"0123456789abcdef") == 64;
    close(fd);
    return valid;
}

static int cmp_related_floor(int state, const char *slug, uint64_t *floor) {
    for (int i=0; i<CMP_GROUPS; ++i) {
        int grouped = !strcmp(slug,cmp_groups[i].slug);
        for (const char *const *p=cmp_groups[i].previous; *p; ++p) {
            if (!grouped && strcmp(slug,*p)) continue;
            /* Incoming Android records are checked for shared files below. */
            if (!grouped && !strcmp(slug,"android-runtime")) continue;
            uint64_t v = 0;
            if (cmp_version(state,grouped ? *p : cmp_groups[i].slug,&v) < 0) return -1;
            if (v <= *floor) continue;
            if (grouped && !strcmp(*p,"android-runtime")) {
                int split = cmp_android_split(state,v);
                if (split < 0) return -1;
                if (split) continue;
            }
            *floor = v;
        }
    }
    return 0;
}

static int cmp_new_file(int dir) {
    if (unlinkat(dir,".stage",0) && errno != ENOENT) return -1;
    return openat(dir,".stage",O_CREAT|O_EXCL|O_NOFOLLOW|O_WRONLY|O_CLOEXEC,0600);
}

static int cmp_save_text(int state, const char *name, unsigned char *text, size_t n) {
    int fd = cmp_new_file(state);
    if (fd < 0) return -1;
    int bad = ctw3_io(fd,text,n,0,1) || fsync(fd);
    return close(fd) || bad || renameat(state,".stage",state,name) || fsync(state) ? -1 : 0;
}

static int cmp_save(int state, const char *name, uint64_t version) {
    unsigned char text[24];
    int n = snprintf((char *)text,sizeof text,"%llu\n",(unsigned long long)version);
    return cmp_save_text(state,name,text,n);
}

static int cmp_save_content(int state, const char *slug, const struct cmp_stream *s) {
    char name[64 + sizeof ".content"];
    snprintf(name,sizeof name,"%s.content",slug);
    unsigned char text[88];
    int n = snprintf((char *)text,sizeof text,"%llu ",(unsigned long long)s->image.version);
    const char hex[] = "0123456789abcdef";
    for (unsigned i=0; i<32; ++i) {
        text[n++] = hex[s->content[i] >> 4];
        text[n++] = hex[s->content[i] & 15];
    }
    text[n++] = '\n';
    return cmp_save_text(state,name,text,n);
}

struct cmp_space { int64_t bytes; uint64_t inodes; };

/* The slot is exclusively mounted during installation. A shared runtime can
 * contain thousands of unchanged files. Compare against authenticated bytes
 * to avoid replacing and syncing each of their inodes on every release. */
static int cmp_same_bytes(struct cmp_stream *s, int fd, uint64_t size) {
    unsigned char old[16384];
    uint64_t start = s->pos;
    for (uint64_t used = 0; used < size;) {
        size_t at = s->pos % CTW3_BLOCK;
        size_t n = CTW3_BLOCK - at;
        if (n > sizeof old) n = sizeof old;
        if (n > size - used) n = size - used;
        if (cmp_read(s,NULL,-1,n)) return -1;
        if (ctw3_io(fd,old,n,used,0) || memcmp(s->buf+at,old,n)) {
            /* A mismatch can appear several blocks into a file. Restore
             * the first partial block before the normal atomic rewrite.
             * At a block boundary cmp_read reloads it automatically. */
            if (start % CTW3_BLOCK && start / CTW3_BLOCK != (s->pos-1) / CTW3_BLOCK &&
                ctw3_source(&s->image,start / CTW3_BLOCK,s->buf)) return -1;
            s->pos = start;
            return 0;
        }
        used += n;
    }
    return 1;
}

static int cmp_record(struct cmp_stream *s, int root, int state, char *path, int link,
                      unsigned mode, uint64_t size, struct cmp_space *space) {
    char target[CMP_PATH];
    if (link) {
        if (!size || size >= sizeof target || cmp_read(s,target,-1,size) || memchr(target,0,size))
            return -1;
        target[size] = 0;
        if (!cmp_link(path,target)) return -1;
    }
    const char *name = strrchr(path,'/')+1;
    int dir = cmp_parent(root,path,space == NULL);
    if (dir < 0 && (!space || errno != ENOENT)) return -1;
    struct stat st;
    int exists = dir >= 0 && !fstatat(dir,name,&st,AT_SYMLINK_NOFOLLOW);
    int rc = -1;
    if (exists ? !S_ISREG(st.st_mode) && !S_ISLNK(st.st_mode) : errno != ENOENT) goto out;
    /* A compact apps slot can have less free space than a single unchanged
     * library. In that case preflight must prove the same match as the writer.
     * Also check sparse files before charging for their expanded size. On the
     * normal path avoid an extra read of the entire installed runtime. */
    int64_t need = (int64_t)((size + 4095) / 4096) * 4096;
    int64_t old_bytes = exists && st.st_nlink == 1 ? (int64_t)st.st_blocks * 512 : 0;
    if (exists && st.st_nlink == 1 && (uint64_t)st.st_size == size &&
        (!space || space->bytes < need || !space->inodes || old_bytes != need)) {
        if (link && S_ISLNK(st.st_mode) && st.st_uid == geteuid() && st.st_gid == getegid()) {
            char old[CMP_PATH];
            if (readlinkat(dir,name,old,sizeof old) == (ssize_t)size && !memcmp(old,target,size)) {
                rc = 0;
                goto out;
            }
        } else if (!link && S_ISREG(st.st_mode) && (st.st_mode & 07777) == mode) {
            int fd = ctw3_file(dir,name,&st);
            if (fd >= 0) {
                int same = cmp_same_bytes(s,fd,size);
                /* mke2fs -d preserves the build user's uid/gid. Restore the
                 * installer's ownership on the verified, single-link inode
                 * without allocating a second copy of its contents. */
                if (same == 1 && !space && (st.st_uid != geteuid() || st.st_gid != getegid()) &&
                    (fchown(fd,geteuid(),getegid()) || fsync(fd))) same = -1;
                close(fd);
                if (same < 0) goto out;
                if (same) { rc = 0; goto out; }
            }
        }
    }
    if (space) {
        /* Changed files still need space for an atomic replacement. */
        if (space->bytes < need || !space->inodes) goto out;
        space->bytes -= need;
        if (!exists || st.st_nlink > 1) --space->inodes;
        else space->bytes += old_bytes;
        rc = link ? 0 : cmp_read(s,NULL,-1,size);
        goto out;
    }
    if (link) {
        if ((unlinkat(state,".stage",0) && errno != ENOENT) ||
            symlinkat(target,state,".stage")) goto out;
    } else {
        int fd = cmp_new_file(state);
        if (fd < 0) goto out;
        int bad = cmp_read(s,NULL,fd,size) || fchmod(fd,mode) || fsync(fd);
        if (close(fd) || bad) goto out;
    }
    if (!renameat(state,".stage",dir,name) && !fsync(dir)) rc = 0;
out:
    if (dir >= 0) close(dir);
    return rc;
}

/* Called first on a read-only mount. Only a fully checked, newer component
 * can advance to the second pass with an active interruption marker. */
static int cmp_process(struct cmp_stream *s, int root, const char *slug, uint64_t installed, int write) {
    int state = openat(root,CMP_STATE,CMP_DIR);
    uint64_t base = installed, current;
    int rc = -1;
    if (state < 0 && errno != ENOENT) return -1;
    if (state >= 0 && (cmp_version(state,"base",&base) < 0 || base > installed)) goto out;
    current = base;
    if (state >= 0 && (cmp_version(state,slug,&current) < 0 || current < base ||
                       cmp_related_floor(state,slug,&current))) goto out;
    if (s->image.version <= current) { rc = 0; goto out; }
    struct cmp_space space = {0};
    if (!write) {
        struct statvfs info;
        if (fstatvfs(root,&info) || info.f_favail < 5) goto out;
        space.bytes = (int64_t)info.f_bavail * info.f_frsize - 20480;
        space.inodes = info.f_favail - 4;
        /* A failed write can leave most of the free space in our private
         * staging inode. cmp_save unlinks it before the first new write. */
        struct stat temp;
        if (state >= 0 && !fstatat(state,".stage",&temp,AT_SYMLINK_NOFOLLOW) &&
            S_ISREG(temp.st_mode) && temp.st_nlink == 1) {
            space.bytes += (int64_t)temp.st_blocks * 512;
            ++space.inodes;
        }
    } else if (state < 0) {
        if (mkdirat(root,CMP_STATE,0755) || fsync(root)) goto out;
        state = openat(root,CMP_STATE,CMP_DIR);
        if (state < 0) goto out;
    }
    if (write && cmp_save(state,"base",base)) goto out;
    char path[CMP_PATH], last[CMP_PATH] = {0};
    int old_android = 0;
    s->pos = 0;
    for (unsigned i=0; i<s->files; ++i) {
        unsigned char record[16];
        if (cmp_read(s,record,-1,sizeof record)) goto out;
        unsigned kind = ctw3_le(record,2), n = ctw3_le(record+2,2), mode = ctw3_le(record+4,4);
        uint64_t size = ctw3_le(record+8,8);
        if ((kind != 1 && kind != 2) || !n || n >= sizeof path || mode > 0777 ||
            size > s->image.length || cmp_read(s,path,-1,n) || memchr(path,0,n)) goto out;
        path[n] = 0;
        static const char python[] = CMP_RUNTIME "opt/diamond-apk/share/apk-starter/apk_starter/";
        static const char locale[] = CMP_RUNTIME "opt/diamond-apk/share/locale/";
        if (!old_android && !strcmp(slug,"android-runtime") &&
            (!strncmp(path,python,sizeof python-1) || !strncmp(path,locale,sizeof locale-1))) {
            old_android = 1;
            uint64_t launcher = 0;
            if (state >= 0 && cmp_version(state,"launcher-runtime",&launcher) < 0) goto out;
            if (s->image.version <= launcher) { rc = 0; goto out; }
        }
        size_t prev = strlen(last);
        if (strcmp(last,path) >= 0 || (prev && !strncmp(last,path,prev) && path[prev]=='/') ||
            !cmp_safe_path(path,kind == 2) ||
            cmp_record(s,root,state,path,kind == 2,mode,size,write ? NULL : &space)) goto out;
        memcpy(last,path,n+1);
    }
    if (s->pos != s->image.length) goto out;
    /* The version is the commit point. Until then a mismatched sidecar is
     * ignored. Legacy Android must remain identifiable by its unknown ID. */
    if (write && ((!old_android && cmp_save_content(state,slug,s)) ||
                  cmp_save(state,slug,s->image.version))) goto out;
    rc = 1;
out:
    if (state >= 0) close(state);
    return rc;
}
#endif
