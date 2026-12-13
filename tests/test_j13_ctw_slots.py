# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Exercise the J13 CTW writer using only temporary directory descriptors."""
import ctypes
import ctypes.util
import hashlib
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
STOCK = ROOT / "firmware/joinet-j13"
sys.path.insert(0, str(ROOT / "device/common"))
import split_ctw as ctw
sys.path.pop(0)
MIB = 1 << 20

# Test with real fd-relative lookups, writes, hashes, fsync and renames. The
# caller never invokes mount, opens devices or needs root. Simulate ownership,
# bounded free space, and an anonymous /run scratch file on the host.
HARNESS = r"""
#define _GNU_SOURCE
#define _DARWIN_C_SOURCE
#define _FILE_OFFSET_BITS 64
#include "common/ctw-engine.h"
#include <sys/mount.h>
#include <sys/statvfs.h>
#include <stdio.h>
#ifdef __APPLE__
#define MS_RDONLY 1
#define MS_NOSUID 2
#define MS_NODEV 4
#define MS_NOEXEC 8
#endif
static int no_mount(const char *a,const char *b,const char *c,unsigned long d,const void *e) {
    (void)a;(void)b;(void)c;(void)d;(void)e; return -1;
}
static int no_umount(const char *p) { (void)p; return -1; }
#define mount no_mount
#define umount no_umount

static uint64_t budget;
static int scratch;
static int file_stat(int fd, struct stat *s) {
    int rc = fstat(fd, s);
    if (!rc) s->st_uid = 0;
    return rc;
}
static int space(int fd, struct statvfs *v) {
    struct stat st;
    if (fstat(fd, &st) || fstatvfs(fd, v)) return -1;
    if (S_ISDIR(st.st_mode) || st.st_nlink) {
        v->f_frsize = 1;
        v->f_bavail = budget;
        if (!fstatat(fd, "boot.img", &st, AT_SYMLINK_NOFOLLOW) && st.st_size == 11585536)
            v->f_bavail += 5 << 20;
    }
    return 0;
}
#undef fstat
#undef fstatvfs
#define fstat file_stat
#define fstatvfs space
#define mkstemp(p) dup(scratch)
#define unlink(p) ((void)(p), 0)
#ifdef DIAMOND_CTW_COMPONENTS
/* Stand in for the shared loop mount. Check the J13 file descriptor and
 * access mode on each call, without mounting anything on the test host. */
static int calls, preflight = 1, install = 1;
void component_results(int check, int write) { preflight = check; install = write; }
int component_calls(void) { return calls; }
static int ctw_components_present(int media) {
    struct stat st;
    return !fstatat(media, "test-component.ctw", &st, AT_SYMLINK_NOFOLLOW);
}
static int ctw_component_slot(int media, int fd, const char *device, unsigned arch,
                              const unsigned char *key, int writable) {
    struct stat st;
    if (!ctw_components_present(media) || device || arch != 32 || !key ||
        fstat(fd, &st) || !S_ISREG(st.st_mode) || calls != writable ||
        (fcntl(fd, F_GETFL) & O_ACCMODE) != (writable ? O_RDWR : O_RDONLY)) return -99;
    ++calls;
    return writable ? install : preflight;
}
#endif
#include "joinet-j13/ctw-slots.h"

int exercise(int root, int media, int tmpfd, const unsigned char *key, int kind,
             uint64_t version, uint64_t available) {
    (void)j13_apply;
    scratch = tmpfd;
    budget = available;
    struct j13_update p = {.media = media, .installed = version, .staged = -1,
                            .stock = -1, .key = key};
    int rc = j13_check(&p, kind, version, &p.size);
#ifdef DIAMOND_CTW_COMPONENTS
    calls = 0;
#endif
    for (int write = 0; rc == 1 && write <= 1; ++write) {
        if (write && kind == CTW3_APPS &&
            renameat(root, "replacement.img", root, "diamond/diamond-apps.img") && errno != ENOENT)
            return -98;
        rc = kind == CTW3_BOOT ? j13_boot(root, write, &p) : j13_apps(root, write, &p);
    }
    if (p.staged >= 0) close(p.staged);
    if (p.stock >= 0) close(p.stock);
    return rc;
}
int replace_boot(int root, int source, uint64_t bytes, const char *digest) {
    budget = 16 << 20;
    return j13_replace_boot(root, source, bytes, digest);
}
"""


def apps_image(size, version):
    data = bytearray(size)
    if version:
        data[:17] = struct.pack("<8sBQ", b"DMAPP003", 32, version)
    struct.pack_into("<I", data, 1028, (size - MIB) // 4096)
    struct.pack_into("<I", data, 1048, 2)
    data[1080:1082] = b"\x53\xef"
    data[1120] = 0x42
    data[1144:1156] = b"DIAMOND_APPS"
    return data


@unittest.skipUnless(shutil.which("cc") and shutil.which(ctw.openssl()), "requires cc and OpenSSL")
class J13Slots(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sodium = ctypes.util.find_library("sodium")
        if not sodium:
            raise unittest.SkipTest("requires libsodium")
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        root = Path(temp.name)
        src, lib = root / "slots.c", root / "slots.so"
        src.write_text(HARNESS)
        link = sodium if os.path.isabs(sodium) else "-l:" + sodium
        shared = "-dynamiclib" if sys.platform == "darwin" else "-shared"
        compile_cmd = ["cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-fPIC",
                       "-I", ROOT / "device", src]
        subprocess.run([*compile_cmd, "-fsyntax-only"], check=True)
        subprocess.run([*compile_cmd, "-DDIAMOND_CTW_COMPONENTS", shared, link, "-o", lib], check=True)
        cls.slots = ctypes.CDLL(str(lib))
        i, u, p = ctypes.c_int, ctypes.c_uint64, ctypes.c_char_p
        cls.slots.exercise.argtypes = [i, i, i, p, i, u, u]
        cls.slots.replace_boot.argtypes = [i, i, u, p]
        cls.slots.component_results.argtypes = [i, i]
        cls.slots.component_results.restype = None
        cls.keys = dict(key=root / "temp.pem", public_key=root / "temp.pub")
        subprocess.run([ctw.openssl(), "genpkey", "-algorithm", "Ed25519", "-out", cls.keys["key"]],
                       check=True)
        export = [ctw.openssl(), "pkey", "-in", cls.keys["key"], "-pubout"]
        subprocess.run([*export, "-out", cls.keys["public_key"]], check=True)
        cls.key = subprocess.check_output([*export, "-outform", "DER"])[-32:]

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.root, self.media = self.base / "slot", self.base / "media"
        self.root.mkdir()
        self.media.mkdir()
        self.rootfd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY)
        self.addCleanup(os.close, self.rootfd)
        self.app = self.root / "diamond/diamond-apps.img"
        self.app.parent.mkdir(mode=0o700)
        self.app.write_bytes(apps_image(2*MIB, 0))
        self.app.chmod(0o600)
        self.new = self.base / "image"
        self.slots.component_results(1, 1)

    def apply(self, kind=ctw.APPS, version=0, free=32*MIB):
        media = os.open(self.media, os.O_RDONLY | os.O_DIRECTORY)
        try:
            with tempfile.TemporaryFile() as scratch:
                return self.slots.exercise(self.rootfd, media, scratch.fileno(), self.key, kind, version, free)
        finally:
            os.close(media)

    def publish_full(self, version):
        # The fixture contains only a synthetic superblock. Exercise the real
        # whole-image signer without asking debugfs to extract app files.
        previous = self.media
        self.media = self.base / str(version) / "full"
        self.media.mkdir(parents=True)
        ctw._produce(self.new, ctw.APPS, 32, 0, version, previous=None,
                     output=self.media / "apps.ctw", old_dir=previous, **self.keys)

    def test_apps_grow_shrink_and_stale(self):
        for size, version in ((5*MIB, 2), (2*MIB, 3)):
            self.new.write_bytes(apps_image(size, version))
            self.publish_full(version)
            inode = self.app.stat().st_ino
            self.assertEqual(self.apply(), 1)
            self.assertEqual(self.app.stat().st_ino, inode)
            self.assertEqual(self.app.read_bytes(), self.new.read_bytes())
            self.assertEqual(self.apply(), 0)

    def test_component_updates_use_two_passes_and_propagate_failures(self):
        self.app.write_bytes(apps_image(2*MIB, 2))
        (self.media / "test-component.ctw").touch()
        self.assertEqual(self.apply(ctw.BOOT), 0)
        self.assertEqual(self.slots.component_calls(), 0)
        for check, write, result, calls in ((0, 1, 0, 1), (-1, 1, -1, 1), (1, -2, -2, 2), (1, 1, 1, 2)):
            self.slots.component_results(check, write)
            self.assertEqual(self.apply(), result)
            self.assertEqual(self.slots.component_calls(), calls)

    def test_components_require_a_complete_versioned_arm32_extent_and_space(self):
        (self.media / "test-component.ctw").touch()
        for offset, data in ((0, bytes(17)), (8, b"@"), (9, bytes(8)), (1144, b"X"),
                             (512, struct.pack("<8sQQB", b"DMPEND03", 2, 4, 32))):
            image = apps_image(2*MIB, 2)
            image[offset:offset+len(data)] = data
            self.app.write_bytes(image)
            self.assertEqual(self.apply(), -1)
            self.assertEqual(self.slots.component_calls(), 0)
        self.app.write_bytes(apps_image(2*MIB, 2))
        self.assertEqual(self.apply(free=MIB-1), -1)
        self.assertEqual(self.slots.component_calls(), 0)
        replacement = self.root / "replacement.img"
        replacement.write_bytes(self.app.read_bytes())
        replacement.chmod(0o600)
        self.assertEqual(self.apply(), -1)
        self.assertEqual(self.slots.component_calls(), 1)

    def test_whole_image_has_priority_and_invalid_manifest_blocks_components(self):
        self.app.write_bytes(apps_image(2*MIB, 2))
        self.new.write_bytes(apps_image(3*MIB, 3))
        self.publish_full(3)
        (self.media / "test-component.ctw").touch()
        self.assertEqual(self.apply(), 1)
        self.assertEqual(self.slots.component_calls(), 0)
        self.assertEqual(self.app.read_bytes(), self.new.read_bytes())
        self.assertEqual(self.apply(), 1)
        self.assertEqual(self.slots.component_calls(), 2)
        (self.media / "apps.ctw").write_bytes(b"broken")
        self.assertEqual(self.apply(), -1)
        self.assertEqual(self.slots.component_calls(), 0)

    def test_signed_wrong_filesystem_is_refused_before_mutation(self):
        before = self.app.read_bytes()
        incompatible = apps_image(3*MIB, 4)
        incompatible[1120] |= 0x80
        self.new.write_bytes(incompatible)
        self.publish_full(4)
        self.assertEqual(self.apply(), -1)
        self.assertEqual(self.app.read_bytes(), before)

    def test_interrupted_resize_only_resumes_the_same_or_a_newer_version(self):
        pending = apps_image(4*MIB, 2)[:2*MIB]
        struct.pack_into("<8sQQB", pending, 512, b"DMPEND03", 2, 4, 32)
        self.app.write_bytes(pending)
        for version, expected in ((3, 0), (4, 1)):
            self.new.write_bytes(apps_image(2*MIB, version))
            self.publish_full(version)
            self.assertEqual(self.apply(), expected)
        self.assertEqual(self.app.read_bytes(), self.new.read_bytes())

    def test_rejects_aliases_and_insufficient_space_before_modification(self):
        self.new.write_bytes(apps_image(4*MIB, 2))
        self.publish_full(2)
        old = self.app.read_bytes()
        self.assertEqual(self.apply(free=MIB), -1)
        self.app.parent.chmod(0o755)
        self.assertEqual(self.apply(), -1)
        self.app.parent.chmod(0o700)
        other = self.base / "other"
        os.link(self.app, other)
        self.assertEqual(self.apply(), -1)
        self.app.unlink()
        self.app.symlink_to(other)
        self.assertEqual(self.apply(), -1)
        self.assertEqual(other.read_bytes(), old)

    def test_boot_staging_retains_live_file_and_siblings_on_failure(self):
        boot = self.root / "boot.img"
        boot.write_bytes(b"current boot")
        temp = self.root / "ctwboot.tmp"
        self.new.write_bytes(b"new boot")
        digest = hashlib.sha256(self.new.read_bytes()).hexdigest().encode()
        with self.new.open("rb") as source:
            args = self.rootfd, source.fileno(), self.new.stat().st_size
            self.assertEqual(self.slots.replace_boot(*args, b"0" * 64), -1)
            self.assertFalse(temp.exists())
            temp.write_bytes(b"unrelated")
            self.assertEqual(self.slots.replace_boot(*args, digest), -1)
            self.assertEqual(temp.read_bytes(), b"unrelated")
            self.assertEqual(boot.read_bytes(), b"current boot")
            temp.unlink()
            self.assertEqual(self.slots.replace_boot(*args, digest), 1)
            self.assertEqual(boot.read_bytes(), self.new.read_bytes())

    @unittest.skipUnless((STOCK / "stock-boot.img").is_file() and (STOCK / "stock/misc/config.xml").is_file(),
                         "requires the owner's local J13 stock capture")
    def test_real_stock_kernel_and_low_space_boot_fallback(self):
        stock = (STOCK / "stock-boot.img").read_bytes()
        for name in ("config.xml", "boot_info.xml"):
            shutil.copyfile(STOCK / "stock/misc" / name, self.root / name)

        def boot(version):
            # Temporary, unbootable test archive with the real kernel and board header.
            archive = bytearray()
            for name, content in (("etc/j13-modules", b"test"), ("sbin/diamond-target", bytes(8*MIB)),
                                  ("etc/diamond-ctw-version", f"{version}\n".encode()), ("TRAILER!!!", b"")):
                fields = (1, 0o100600, 0, 0, 1, 0, len(content), 0, 0, 0, 0, len(name)+1, 0)
                archive.extend(b"070701" + b"".join(b"%08x" % x for x in fields) + name.encode() + b"\0")
                archive.extend(bytes(-len(archive) % 4) + content + bytes(-len(content) % 4))
            out = bytearray(stock[:8962048])
            struct.pack_into("<I", out, 16, len(archive))
            return out + archive + bytes(-len(archive) % 2048)

        current = self.root / "boot.img"
        original = boot(10)
        current.write_bytes(original)
        self.new.write_bytes(boot(11))
        ctw.publish_boot(self.new, self.media / "update.ctw", 32, "joinet-j13", 11, **self.keys)
        self.assertEqual(self.apply(ctw.BOOT, 9), -1)
        self.assertEqual(self.apply(ctw.BOOT, 10, 14*MIB), -1)
        self.assertEqual(current.read_bytes(), original)
        (self.media / "stock-boot.img").write_bytes(stock)
        self.assertEqual(self.apply(ctw.BOOT, 10, 14*MIB), 1)
        self.assertEqual(current.read_bytes(), self.new.read_bytes())
