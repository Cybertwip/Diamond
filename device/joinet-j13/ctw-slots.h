/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#ifndef DIAMOND_J13_CTW_SLOTS_H
#define DIAMOND_J13_CTW_SLOTS_H

/* Include after ctw-engine.h. Only the two named
 * files are slots. The Actions logical devices are never raw write targets. */
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mount.h>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include <unistd.h>

enum { J13_MIB = 1 << 20, J13_RESERVE = J13_MIB, J13_STOCK_BYTES = 11585536 };
static const char j13_stock_hash[] = "0b46d3a46f1acc1f03d0e8e1b967921bbdd29e91415a31bc110ef5f10485fba0";

static void j13_hex(const unsigned char hash[32], char out[65]) {
    static const char hex[] = "0123456789abcdef";
    for (unsigned i = 0; i < 32; ++i) {
        out[2*i] = hex[hash[i] >> 4];
        out[2*i+1] = hex[hash[i] & 15];
    }
    out[64] = 0;
}

static int j13_hash(int fd, off_t start, uint64_t bytes, char out[65]) {
    unsigned char buf[32768], hash[32];
    void *state = malloc(crypto_hash_sha256_statebytes());
    int bad = !state || crypto_hash_sha256_init(state);
    while (bytes && !bad) {
        size_t n = bytes < sizeof(buf) ? (size_t)bytes : sizeof(buf);
        bad = ctw3_io(fd, buf, n, start, 0) || crypto_hash_sha256_update(state, buf, n);
        bytes -= n;
        start += n;
    }
    bad = bad || crypto_hash_sha256_final(state, hash);
    free(state);
    if (bad) return -1;
    j13_hex(hash, out);
    return 0;
}

static int j13_matches(int fd, off_t start, uint64_t size, const char *expected) {
    char hash[65];
    return !j13_hash(fd, start, size, hash) && !strcmp(hash, expected);
}

static int j13_file_matches(int dir, const char *name, uint64_t size, const char *expected) {
    struct stat st;
    int fd = ctw3_file(dir, name, &st);
    if (fd < 0) return 0;
    int ok = st.st_nlink == 1 && (uint64_t)st.st_size == size && j13_matches(fd, 0, size, expected);
    close(fd);
    return ok;
}

static int j13_attr(const char *path, const char *expected) {
    char line[256];
    FILE *f = fopen(path, "r");
    if (!f) return 0;
    int ok = fgets(line, sizeof line, f) && !strcmp(line, expected) && fgetc(f) == EOF && feof(f);
    fclose(f);
    return ok;
}

static int j13_idle(void) {
    char line[4096];
    unsigned major_id, minor_id, rows = 0;
    FILE *f = fopen("/proc/self/mountinfo", "r");
    if (!f) return 0;
    while (fgets(line, sizeof line, f)) {
        if (!strchr(line, '\n') || sscanf(line, "%*u %*u %u:%u", &major_id, &minor_id) != 2 ||
            (major_id == 93 && (minor_id == 0 || minor_id == 8 || minor_id == 24)) ||
            (major_id == 7 && minor_id == 0)) {
            rows = 0;
            break;
        }
        ++rows;
    }
    int ok = rows && feof(f);
    fclose(f);
    struct stat st;
    return ok && lstat("/sys/class/block/loop0/loop/backing_file", &st) < 0 && errno == ENOENT;
}

/* Check both the kernel's device identity and the actual node used for mount.
 * Early mdev and stock Android place the same device in different directories. */
static int j13_node(char letter, unsigned minor_id, const char *size, char path[64]) {
    char attr[80], number[24];
    struct stat st;
    snprintf(attr, sizeof attr, "/sys/class/block/act%c/size", letter);
    if (!j13_attr(attr, size)) return -1;
    snprintf(attr, sizeof attr, "/sys/class/block/act%c/dev", letter);
    snprintf(number, sizeof number, "93:%u\n", minor_id);
    if (!j13_attr(attr, number)) return -1;
    snprintf(path, 64, "/dev/act%c", letter);
    if (lstat(path, &st)) {
        if (errno != ENOENT) return -1;
        snprintf(path, 64, "/dev/block/act%c", letter);
        if (lstat(path, &st)) return -1;
    }
    return S_ISBLK(st.st_mode) && st.st_rdev == (dev_t)(93 * 256 + minor_id) ? 0 : -1;
}

static int j13_identity(int kind, char source[64]) {
    char line[256], hardware[64], acta[64], actb[64], actd[64];
    if (geteuid() || !j13_attr("/run/diamond-j13-initramfs", "joinet-j13\n") ||
        !j13_attr("/sys/class/block/loop0/dev", "7:0\n") || !j13_idle() ||
        j13_node('a', 0, "98304\n", acta) || j13_node('b', 8, "98304\n", actb) ||
        j13_node('d', 24, "13221888\n", actd)) return -1;
    FILE *f = fopen("/etc/j13-version", "r");
    if (!f) return -1;
    int ok = fgets(line, sizeof line, f) && !strncmp(line, "Linux version 3.4.0+ ", 21) &&
             j13_attr("/proc/version", line);
    fclose(f);
    if (!ok || !(f = fopen("/proc/cpuinfo", "r"))) return -1;
    ok = 0;
    while (fgets(line, sizeof line, f))
        if (sscanf(line, "Hardware : %63s", hardware) == 1) ok = !strcmp(hardware, "gs702c");
    fclose(f);
    if (!ok) return -1;
    strcpy(source, kind == CTW3_BOOT ? actb : actd);
    return 0;
}

static int j13_check_recovery(void) {
    char path[64];
    if (j13_node('a', 0, "98304\n", path)) return -1;
    int fd = open(path, O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
    if (fd < 0) return -1;
    struct stat st;
    int ok = !fstat(fd, &st) && S_ISBLK(st.st_mode) && st.st_rdev == (dev_t)(93 * 256) &&
             j13_matches(fd, 0, 48 * J13_MIB, "cd692772d336471624d0453c73958f3e9d2d660b4871e9d29d6da63e5730ccc7");
    close(fd);
    return ok ? 0 : -1;
}

static int j13_space(int fd, uint64_t *available) {
    struct statvfs v;
    if (fstatvfs(fd, &v) || !v.f_frsize || v.f_bavail > UINT64_MAX / v.f_frsize) return -1;
    *available = (uint64_t)v.f_bavail * v.f_frsize;
    return 0;
}

/* All mounts are below a newly created root-only directory in /run. A
 * read-only preflight cannot replay the Android userdata journal. */
static int j13_mount(const char *source, const char *point, int kind, int writable) {
    unsigned long flags = MS_NODEV | MS_NOSUID | MS_NOEXEC | (writable ? 0 : MS_RDONLY);
    int data = kind == CTW3_APPS;
    char node[64];
    if (!j13_idle() || j13_node(data ? 'd' : 'b', data ? 24 : 8, data ? "13221888\n" : "98304\n", node) ||
        strcmp(node, source) || mount(source, point, data ? "ext4" : "vfat", flags,
                                     data && !writable ? "noload" : NULL)) return -1;
    int fd = open(point, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    struct stat st;
    struct statvfs v;
    if (fd >= 0 && !fstat(fd, &st) && st.st_dev == (dev_t)(93 * 256 + (data ? 24 : 8)) &&
        !fstatvfs(fd, &v) && (v.f_flag & (MS_NODEV | MS_NOSUID | MS_NOEXEC | MS_RDONLY)) == flags)
        return fd;
    if (fd >= 0) close(fd);
    return umount(point) ? -2 : -1;
}

static int j13_hex8(const unsigned char *p, uint32_t *out) {
    uint32_t value = 0;
    for (unsigned i = 0; i < 8; ++i) {
        unsigned c = p[i];
        if (c >= '0' && c <= '9') c -= '0';
        else if ((c | 32) >= 'a' && (c | 32) <= 'f') c = (c | 32) - 'a' + 10;
        else return -1;
        value = value * 16 + c;
    }
    *out = value;
    return 0;
}

/* Parse uncompressed newc entries, never search executable contents for a
 * version substring. Check the stock kernel and J13 boot addresses as well. */
static int j13_diamond_boot(int fd, uint64_t size, uint64_t version) {
    unsigned char page[2048], digest[32], h[110], name[256], value[24];
    char expected[24], header[65];
    int len = snprintf(expected, sizeof expected, "%" PRIu64 "\n", version);
    if (ctw3_io(fd, page, sizeof page, 0, 0)) return -1;
    uint64_t at = 8962048, bytes = ctw3_le(page+16, 4), end = at + bytes;
    /* build-boot.py changes only the ramdisk length and mkbootimg ID.
     * Bind every other byte of the header to the captured J13 boot page. */
    memset(page+16, 0, 4);
    memset(page+576, 0, 32);
    if (crypto_hash_sha256(digest, page, sizeof page)) return -1;
    j13_hex(digest, header);
    if (strcmp(header, "95b5cd43ebcb0c7135d58d9479dc63214fcfd6df6a75f938e6b370461f936d99") ||
        !bytes || bytes > 16 * J13_MIB || size != ((end + 2047) & ~UINT64_C(2047)) ||
        !j13_matches(fd, 2048, 8958892, "3ed820f771eacf08266cc87354ab7b28344160a9090de42e3e6da29b7578e10c")) return -1;
    int modules = 0, target = 0, marker = 0;
    while (at + sizeof h <= end) {
        uint32_t n, data, mode;
        if (ctw3_io(fd, h, sizeof h, at, 0) || memcmp(h, "070701", 6) ||
            j13_hex8(h+94, &n) || j13_hex8(h+54, &data) || j13_hex8(h+14, &mode) ||
            n < 2 || n > sizeof name || at + sizeof h + n > end ||
            ctw3_io(fd, name, n, at + sizeof h, 0) || name[n-1] || memchr(name, 0, n-1)) return -1;
        at = (at + sizeof h + n + 3) & ~UINT64_C(3);
        if (at + data > end) return -1;
        if (!strcmp((char *)name, "TRAILER!!!"))
            return !data && modules == 1 && target == 1 && marker == (version != 0) ? 0 : -1;
        if (S_ISREG(mode)) {
            if (!strcmp((char *)name, "etc/j13-modules")) ++modules;
            if (!strcmp((char *)name, "sbin/diamond-target")) ++target;
            if (!strcmp((char *)name, "etc/diamond-ctw-version")) {
                if (data != (unsigned)len || ctw3_io(fd, value, data, at, 0) || memcmp(value, expected, data)) return -1;
                ++marker;
            }
        }
        at = (at + data + 3) & ~UINT64_C(3);
    }
    return -1;
}

struct j13_update {
    int media, staged, stock;
    const unsigned char *key;
    uint64_t installed, size, previous_size;
    ino_t inode;
    char previous[65], digest[65];
};

static int j13_apps_target(int root, int writable, struct stat *st) {
    struct stat base, sub;
    int dir = openat(root, "diamond", O_DIRECTORY | O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
    if (dir < 0) return -1;
    int fd = -1;
    if (!fstat(root, &base) && !fstat(dir, &sub) && sub.st_dev == base.st_dev &&
        !sub.st_uid && (sub.st_mode & 07777) == 0700) {
        fd = openat(dir, "diamond-apps.img", (writable ? O_RDWR : O_RDONLY) |
                                            O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC);
        if (fd >= 0 && (fstat(fd, st) || !S_ISREG(st->st_mode) || st->st_nlink != 1 ||
                        st->st_dev != base.st_dev || st->st_uid || (st->st_mode & 07777) != 0600)) {
            close(fd);
            fd = -1;
        }
    }
    close(dir);
    return fd;
}

static int j13_extent(const unsigned char *sb, uint64_t size, int legacy) {
    uint64_t blocks = ctw3_le(sb+4, 4), total = blocks;
    if (ctw3_le(sb+56, 2) != 0xef53 || ctw3_le(sb+24, 4) != 2 ||
        (ctw3_le(sb+96, 4) & ~UINT64_C(0x42)) || blocks < 2 ||
        memcmp(sb+120, "DIAMOND_APPS\0\0\0", 16)) return 0;
    if (legacy && size == blocks * 4096) return 1;
    while (blocks > 1) {
        blocks = (blocks + 127) / 128;
        total += blocks;
    }
    return ((total * 4096 + J13_MIB - 1) / J13_MIB) * J13_MIB == size;
}

/* The first block always changes because it carries the signed version.
 * Check it before a write mount, including when resuming a failed resize. */
static int j13_next_apps(struct j13_update *plan) {
    struct ctw3_image im;
    int rc = ctw3_open(&im, plan->media, 3, 32, CTW3_APPS, plan->installed, plan->key);
    if (rc != 1) return rc;
    unsigned char *block = malloc(CTW3_BLOCK);
    int valid = block && im.length == plan->size && !ctw3_source(&im, 0, block) &&
                j13_extent(block + 1024, im.length, 0);
    free(block);
    close(im.manifest);
    return valid ? 1 : -1;
}

/* Probe before mounting actd, then recheck against the installed version
 * during both passes. A zero size means a component update in place.
 * A malformed whole-image manifest must never trigger this fallback. */
static int j13_check(struct j13_update *plan, int kind, uint64_t version, uint64_t *size) {
    int rc = ctw3_check(plan->media, 3, 32, kind, version, plan->key, size);
#ifdef DIAMOND_CTW_COMPONENTS
    if (rc == 0 && kind == CTW3_APPS) {
        *size = 0;
        return ctw_components_present(plan->media);
    }
#endif
    return rc;
}

static int j13_apps(int root, int writable, struct j13_update *plan) {
    struct stat st;
    int fd = j13_apps_target(root, writable, &st);
    if (fd < 0) return -1;
    uint64_t version = 0, size = 0, avail;
    unsigned char sb[136], pending[8];
    int result = -1;
    if (st.st_size < J13_MIB || st.st_size > (2LL << 30) || st.st_size % J13_MIB ||
        ctw3_installed(fd, 32, &version) < 0 || ctw3_io(fd, pending, sizeof pending, 512, 0) ||
        ctw3_io(fd, sb, sizeof sb, 1024, 0)) goto done;
    if (writable && (version != plan->installed || plan->inode != st.st_ino ||
                     plan->previous_size != (uint64_t)st.st_size)) goto done;
    int ready = j13_check(plan, CTW3_APPS, version, &size);
    if (ready != 1) {
        result = ready;
        goto done;
    }
    if (writable && size != plan->size) goto done;
    /* A failed resize may leave the original superblock and a different
     * extent. Only a whole-image update can resume it. */
    int interrupted = !memcmp(pending, "DMPEND03", 8);
    if (!size) {
        unsigned char marker[8];
        if (!version || (interrupted && (ctw3_io(fd,marker,8,537,0) ||
                                         memcmp(marker,"DMCMP001",8)))) goto done;
    }
    if ((!interrupted || !size) && !j13_extent(sb, (uint64_t)st.st_size, !version)) goto done;
    if (size % J13_MIB || j13_space(fd, &avail) || st.st_blocks < 0) goto done;
    uint64_t allocated = (uint64_t)st.st_blocks * 512;
    uint64_t existing = (uint64_t)st.st_size;
    uint64_t holes = allocated < existing ? existing - allocated : 0;
    uint64_t growth = size > existing ? size - existing : 0;
    if (avail < holes + growth + J13_RESERVE) goto done;
    if (!writable) {
        plan->installed = version;
        plan->inode = st.st_ino;
        plan->previous_size = existing;
        plan->size = size;
    }
#ifdef DIAMOND_CTW_COMPONENTS
    if (!size) {
        result = ctw_component_slot(plan->media, fd, NULL, 32, plan->key, writable);
        goto done;
    }
#endif
    result = writable ? ctw3_apply(plan->media, fd, size, 1, 3, 32, CTW3_APPS, version, plan->key)
                      : j13_next_apps(plan);
done:
    if (close(fd) && result == 1 && writable) result = -2;
    return result;
}

/* Keep the entire authenticated new boot in RAM. Even on the small FAT
 * fallback path, removing the SD card cannot strand a partial boot image. */
static int j13_stage_boot(struct j13_update *plan) {
    struct ctw3_image im;
    int rc = ctw3_open(&im, plan->media, 3, 32, CTW3_BOOT, plan->installed, plan->key);
    if (rc != 1) return rc;
    close(im.manifest);
    if (im.length != plan->size || im.length % 2048 || im.length > 8962048 + 16 * J13_MIB) return -1;
    char tmp[] = "/run/.j13-boot-XXXXXX";
    plan->staged = mkstemp(tmp);
    uint64_t avail;
    if (plan->staged < 0 || unlink(tmp) || j13_space(plan->staged, &avail) ||
        avail < im.length + J13_RESERVE) return -1;
    rc = ctw3_apply(plan->media, plan->staged, im.length, 1, 3, 32, CTW3_BOOT, plan->installed, plan->key);
    if (rc != 1) return rc == 0 ? 0 : -1; /* Only the RAM scratch file could have changed. */
    struct stat st;
    j13_hex(im.data + 32, plan->digest);
    if (fstat(plan->staged, &st) || (uint64_t)st.st_size != im.length ||
        j13_diamond_boot(plan->staged, im.length, im.version) ||
        !j13_matches(plan->staged, 0, im.length, plan->digest)) return -1;
    return 1;
}

/* Keep boot.img intact until a newly allocated sibling has been flushed
 * and checked. Never delete an existing staging file or truncate boot.img. */
static int j13_replace_boot(int root, int source, uint64_t size, const char *digest) {
    const char *temp = "ctwboot.tmp";
    uint64_t avail;
    if (j13_space(root, &avail) || avail < size + J13_RESERVE) return -1;
    int fd = openat(root, temp, O_RDWR | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0600);
    if (fd < 0) return -1;
    unsigned char buf[32768];
    int bad = 0;
    for (uint64_t at = 0; !bad && at < size;) {
        size_t n = size - at < sizeof buf ? (size_t)(size - at) : sizeof buf;
        bad = ctw3_io(source, buf, n, at, 0) || ctw3_io(fd, buf, n, at, 1);
        at += n;
    }
    bad = bad || ctw3_sync(fd, 0) || !j13_matches(fd, 0, size, digest);
    if (close(fd) || bad || renameat(root, temp, root, "boot.img")) {
        return unlinkat(root, temp, 0) ? -2 : -1;
    }
    return !fsync(root) && j13_file_matches(root, "boot.img", size, digest) ? 1 : -2;
}

static int j13_boot(int root, int writable, struct j13_update *plan) {
    if (!j13_file_matches(root, "boot_info.xml", 3547,
                          "fe2743ecd961387f4d3e016576664b03dbd441dfc154d217787297dce8945d7e") ||
        !j13_file_matches(root, "config.xml", 14115,
                          "c145d35cd659f31a11442f6e31f41c9304e54b9eac32425afcaf8947fcc83e40")) return -1;
    if (writable) {
        if (!j13_file_matches(root, "boot.img", plan->previous_size, plan->previous)) return -1;
        if (plan->stock >= 0) {
            int rc = j13_replace_boot(root, plan->stock, J13_STOCK_BYTES, j13_stock_hash);
            if (rc != 1) return rc;
        }
        int rc = j13_replace_boot(root, plan->staged, plan->size, plan->digest);
        return rc == 1 || plan->stock < 0 ? rc : -2;
    }
    struct stat st;
    int boot = ctw3_file(root, "boot.img", &st);
    if (boot < 0) return -1;
    plan->previous_size = (uint64_t)st.st_size;
    int valid = st.st_nlink == 1 && plan->previous_size <= 32 * J13_MIB &&
                !j13_hash(boot, 0, plan->previous_size, plan->previous) &&
                ((!plan->installed && !strcmp(plan->previous, j13_stock_hash)) ||
                 !j13_diamond_boot(boot, plan->previous_size, plan->installed));
    close(boot);
    uint64_t avail;
    if (!valid || j13_space(root, &avail)) return -1;
    if (avail < plan->size + J13_RESERVE) {
        /* As in stock recovery, stage the smaller, exact factory boot first
         * only if both replacements will fit with the safety margin. */
        if (avail < J13_STOCK_BYTES + J13_RESERVE ||
            avail - J13_STOCK_BYTES + plan->previous_size < plan->size + J13_RESERVE) return -1;
        plan->stock = ctw3_file(plan->media, "stock-boot.img", &st);
        if (plan->stock < 0 || st.st_size != J13_STOCK_BYTES ||
            !j13_matches(plan->stock, 0, J13_STOCK_BYTES, j13_stock_hash)) return -1;
    }
    return j13_stage_boot(plan);
}

/* 0 absent/old, 1 installed, -1 rejected before changing a live target,
 * -2 possibly changed or still mounted. Never mount apps after -2. */
static int j13_apply(int dirfd, int kind, uint64_t boot_version, const unsigned char key[32]) {
    if (kind != CTW3_APPS && kind != CTW3_BOOT) return -1;
    struct j13_update plan = {.media = dirfd, .key = key, .staged = -1, .stock = -1,
                              .installed = kind == CTW3_BOOT ? boot_version : 0};
    int rc = j13_check(&plan, kind, plan.installed, &plan.size);
    if (rc != 1) return rc;
    char source[64], point[] = "/run/.j13-ctw-XXXXXX";
    if (j13_identity(kind, source) || !mkdtemp(point)) return -1;
    for (int writable = 0; writable <= 1; ++writable) {
        if (writable && j13_check_recovery()) { rc = -1; break; }
        int root = j13_mount(source, point, kind, writable);
        if (root < 0) { rc = root; break; }
        rc = kind == CTW3_APPS ? j13_apps(root, writable, &plan) : j13_boot(root, writable, &plan);
        close(root);
        if (umount(point)) rc = -2;
        if (rc != 1) break;
    }
    rmdir(point);
    if (plan.staged >= 0) close(plan.staged);
    if (plan.stock >= 0) close(plan.stock);
    return rc;
}
#endif
