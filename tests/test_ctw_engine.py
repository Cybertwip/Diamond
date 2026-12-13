# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Run the initramfs CTW code against the real producer and temporary regular files."""
import ctypes
import ctypes.util
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

COMMON = Path(__file__).resolve().parents[1] / "device/common"
sys.path.insert(0, str(COMMON))
import split_ctw as ctw
sys.path.pop(0)


# Keep pread, pwrite and fsync real. Track write ranges and support one
# controlled corruption after the trailing blocks are flushed.
HARNESS = r"""
#define _GNU_SOURCE
#define _DARWIN_C_SOURCE
#define _FILE_OFFSET_BITS 64
#include <fcntl.h>
#include <stdint.h>
#include <sys/stat.h>
#include <unistd.h>

static uint64_t written, last;
static int corrupt_after;
static ssize_t record_write(int fd, const void *data, size_t n, off_t off) {
    ssize_t r = pwrite(fd, data, n, off);
    if (r > 0) { written += r; last = off; }
    return r;
}
static int record_sync(int fd) {
    if (fsync(fd)) return -1;
    if (corrupt_after > 0 && --corrupt_after == 0) {
        unsigned char byte;
        if (pread(fd, &byte, 1, last) != 1) return -1;
        byte ^= 1;
        if (pwrite(fd, &byte, 1, last) != 1) return -1;
    }
    return 0;
}
#undef pwrite
#define pwrite record_write
#define fsync record_sync
#include "ctw-engine.h"

int exercise(int directory, int target, uint64_t capacity, int resize, unsigned board,
             unsigned bits, int kind, uint64_t installed, const unsigned char *key,
             int corrupt, uint64_t *stats) {
    struct stat st;
    if (target == -1)
        return ctw3_check(directory, board, bits, kind, installed, key, &stats[0]);
    if (fstat(target, &st) || !S_ISREG(st.st_mode)) return -99;
    written = last = 0;
    corrupt_after = corrupt;
    int result = ctw3_apply(directory, target, capacity, resize, board, bits, kind, installed, key);
    stats[0] = written;
    stats[1] = last;
    return result;
}
"""


def apps(version, payload, arch=32):
    return ctw.PART.pack(b"DMAPP003", arch, version).ljust(ctw.BLOCK, b"\0") + payload


@unittest.skipUnless(shutil.which("cc") and shutil.which(ctw.openssl()), "cc and OpenSSL needed")
class EngineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sodium = ctypes.util.find_library("sodium")
        if not sodium:
            raise unittest.SkipTest("libsodium required to run the initramfs verifier")
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        root = Path(temp.name)
        source, library = root / "reader.c", root / "reader.so"
        source.write_text(HARNESS)
        link = sodium if os.path.isabs(sodium) else "-l:" + sodium
        shared = "-dynamiclib" if sys.platform == "darwin" else "-shared"
        subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-O2", "-fPIC",
                        shared, "-I", COMMON, source, link, "-o", library], check=True)
        cls.engine = ctypes.CDLL(str(library)).exercise
        integer, u64 = ctypes.c_int, ctypes.c_uint64
        cls.engine.argtypes = [integer, integer, u64, integer, ctypes.c_uint, ctypes.c_uint, integer,
                               u64, ctypes.c_char_p, integer, ctypes.POINTER(u64)]
        cls.engine.restype = integer
        cls.keys = dict(key=root / "test.pem", public_key=root / "test.pub")
        subprocess.run([ctw.openssl(), "genpkey", "-algorithm", "Ed25519", "-out", cls.keys["key"]],
                       check=True)
        export = [ctw.openssl(), "pkey", "-in", cls.keys["key"], "-pubout"]
        subprocess.run([*export, "-out", cls.keys["public_key"]], check=True)
        cls.public = subprocess.check_output([*export, "-outform", "DER"])[-32:]

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.media = self.root / "update"
        self.media.mkdir()
        self.image, self.slot = self.root / "image", self.root / "slot"
        self.slot.write_bytes(b"original")

    def exercise(self, *, installed=1, arch=32, board=1, kind=ctw.APPS, check=False,
                 capacity=2 << 30, resize=True, corrupt_after=0):
        directory = os.open(self.media, os.O_DIRECTORY | os.O_RDONLY)
        try:
            with self.slot.open("r+b") as target:
                self.stats = (ctypes.c_uint64 * 2)()
                return self.engine(directory, -1 if check else target.fileno(), capacity, resize,
                                   board, arch, kind, installed, self.public,
                                   corrupt_after, self.stats)
        finally:
            os.close(directory)

    def publish(self, data, version=2, arch=32):
        self.image.write_bytes(data)
        return ctw.publish_apps(self.image, self.media, arch, version, **self.keys)

    def test_delta_skips_unchanged_blocks_and_commits_header_last(self):
        block = ctw.BLOCK
        keep = b"keep" * (block // 4)
        old = apps(1, keep + b"x" * block + b"old")
        new = apps(2, keep + bytes(block) + b"new")
        previous = self.publish(old, 1)
        previous = shutil.copyfile(previous, self.root / "previous.ctw")
        self.publish(new)
        delta = self.root / "delta"
        ctw.export_delta(self.media, previous, delta, public_key=self.keys["public_key"])
        self.media = delta
        self.assertEqual(len(list(delta.iterdir())), 3)
        self.slot.write_bytes(old + b"guard")
        self.assertEqual(self.exercise(check=True), 1)
        self.assertEqual(self.stats[0], len(new))
        self.assertEqual(self.exercise(capacity=len(new), resize=False), 1)
        self.assertEqual(self.slot.read_bytes(), new + b"guard")
        # One extra sector records an interrupted installation on power loss.
        self.assertEqual(list(self.stats), [len(new) - block + 512, 512])
        # A missing delta baseline must be detected before any writes.
        self.slot.write_bytes(apps(1, bytes(block) + b"x" * block + b"old"))
        self.assertEqual(self.exercise(), -1)
        self.assertEqual(self.stats[0], 0)

    def test_boot_probe_staging_signature_capacity_and_version(self):
        self.assertEqual(self.exercise(check=True, kind=ctw.BOOT), 0)
        image = b"ANDROID!" + bytes(ctw.BLOCK)
        self.image.write_bytes(image)
        version = 1 << 45
        manifest = ctw.publish_boot(self.image, self.media / "update.ctw", 32,
                                    "joinet-j13", version, **self.keys)
        args = dict(kind=ctw.BOOT, board=3)
        for board in (1, 2):
            self.assertEqual(self.exercise(kind=ctw.BOOT, board=board), 0)
        for installed in (version, version + 1):
            self.assertEqual(self.exercise(**args, installed=installed), 0)
        self.assertEqual(self.exercise(**args, capacity=len(image) - 1), -1)
        self.assertEqual(self.exercise(**args, resize=False), -1)
        self.assertEqual(self.slot.read_bytes(), b"original")
        self.slot.write_bytes(b"")
        self.assertEqual(self.exercise(**args, check=True), 1)
        self.assertEqual(self.stats[0], len(image))
        self.assertEqual(self.exercise(**args), 1)
        self.assertEqual(self.slot.read_bytes(), image)
        signed = manifest.read_bytes()
        self.slot.write_bytes(b"original")
        for i in (12, 32, 64, 128, -1):
            damaged = bytearray(signed)
            damaged[i] ^= 1
            manifest.write_bytes(damaged)
            self.assertEqual(self.exercise(**args), -1)
            self.assertEqual(self.slot.read_bytes(), b"original")

    def test_reject_linked_truncated_and_incompatible_parts_before_resize(self):
        self.publish(apps(2, b"tail"))
        self.assertEqual(self.exercise(arch=64), 0)
        self.assertEqual(self.exercise(installed=2), 0)
        part = self.media / (hashlib.sha256(b"tail").hexdigest() + ".ctw")
        data = part.read_bytes()
        moved = part.rename(self.root / "outside")
        part.symlink_to(moved)
        self.assertEqual(self.exercise(), -1)
        part.unlink()
        os.mkfifo(part)
        self.assertEqual(self.exercise(), -1)
        part.unlink()
        for bad in (data[:-1], data + b"\0", data[:-1] + b"x",
                    ctw.PART.pack(b"DMBLK003", 64, 2) + b"tail",
                    ctw.PART.pack(b"DMBLK003", 32, 3) + b"tail"):
            part.write_bytes(bad)
            self.assertEqual(self.exercise(), -1)
            self.assertEqual(self.slot.read_bytes(), b"original")
        part.write_bytes(data)
        manifest = self.media / "apps.ctw"
        moved = manifest.rename(self.root / "other-index")
        manifest.symlink_to(moved)
        self.assertEqual(self.exercise(check=True), -1)

    def test_signed_but_inconsistent_image_refused(self):
        self.publish(apps(1, b"bad version"))
        self.assertEqual(self.exercise(), -1)
        self.publish(apps(3, b"bad arch", 64), 3)
        self.assertEqual(self.exercise(), -1)
        manifest = self.publish(apps(4, b"bad full hash"), 4)
        body = bytearray(manifest.read_bytes()[:-ctw.SIGNATURE])
        body[32] ^= 1
        manifest.write_bytes(body + ctw._signature(body, **self.keys))
        self.assertEqual(self.exercise(), -1)
        self.assertEqual(self.slot.read_bytes(), b"original")

    def test_regular_image_shrink_and_64_bit_target(self):
        data = apps(2, b"ok", 64)
        self.publish(data, arch=64)
        self.slot.write_bytes(apps(1, b"longer payload", 64))
        self.assertEqual(self.exercise(arch=64), 1)
        self.assertEqual(self.slot.read_bytes(), data)

    def test_target_version_prevents_rollback_even_when_caller_floor_is_stale(self):
        self.publish(apps(2, b"older"))
        newer = apps(3, b"newer")
        self.slot.write_bytes(newer)
        self.assertEqual(self.exercise(installed=0), 0)
        self.assertEqual(self.stats[0], 0)
        self.assertEqual(self.slot.read_bytes(), newer)

    def test_readback_error_leaves_pending_flag_and_allows_same_release_retry(self):
        old = apps(1, b"old")
        new = apps(8, b"new")
        self.publish(new, 8)
        # Force a failure on the trailing payload, then on the first block.
        for phase in (2, 3):
            with self.subTest(phase=phase):
                self.slot.write_bytes(old)
                self.assertEqual(self.exercise(corrupt_after=phase), -2)
                self.assertEqual(self.slot.read_bytes()[512:520], b"DMPEND03")
                self.assertEqual(self.exercise(), 1)
                self.assertEqual(self.slot.read_bytes(), new)


if __name__ == "__main__":
    unittest.main()
