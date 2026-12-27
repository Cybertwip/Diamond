# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Exercise the boot component reader against signed media and ordinary host directories."""
import ctypes
import ctypes.util
import hashlib
import os
from pathlib import Path
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import unittest

COMMON = Path(__file__).resolve().parents[1] / "device/common"
sys.path.insert(0, str(COMMON))
import ctw_components as component
import ctw_contents
import split_ctw as ctw
sys.path.pop(0)

BOOKS = component.RUNTIME + "opt/diamond/books/"
CAMERA = component.RUNTIME + "opt/diamond/bin/diamond-camera.py"

HARNESS = r"""
#define _GNU_SOURCE
#define _DARWIN_C_SOURCE
#define _FILE_OFFSET_BITS 64
#include <sys/statvfs.h>

/* Keep real file allocation and inode counts. Bound only the free-space
 * report for a retry on a nearly full filesystem. */
static unsigned free_bytes;
static int fixture_space(int fd, struct statvfs *info) {
    if (fstatvfs(fd, info)) return -1;
    if (free_bytes) info->f_bavail = free_bytes / info->f_frsize;
    return 0;
}
#undef fstatvfs
#define fstatvfs fixture_space
#include "ctw-components.h"

int exercise(int media, int root, const char *slug, unsigned arch, uint64_t installed,
             const unsigned char *key, int write, unsigned available) {
    struct cmp_stream stream = {0};
    if (cmp_open(&stream, media, slug, arch, key)) return -2;
    stream.buf = malloc(CTW3_BLOCK);
    if (!stream.buf) return -99;
    free_bytes = available;
    int result = cmp_process(&stream, root, slug, installed, write);
    free(stream.buf);
    return result;
}

/* Run the real slot state machine on a tag file and a separate temporary
 * directory. Stub only the privileged loop/mount operations. */
static int mounted_root;
static char *fixture_mountpoint(char *point) { return mounted_root < 0 ? NULL : point; }
#undef open
#define open(path,flags) dup(mounted_root)
#define mkdtemp(point) fixture_mountpoint(point)
#define rmdir(point) ((void)(point))
#define mount(dev,point,kind,flags,options) ((void)(flags), 0)
#define umount(point) 0
#define ioctl(fd,command,arg) ((void)(arg), 0)
#define MS_NODEV 0
#define MS_NOSUID 0
#define MS_NOEXEC 0
#define MS_NOATIME 0
#define MS_RDONLY 1
#include "ctw-component-slot.h"

int slot_update(int media, int fd, int root, const unsigned char *key, int writable) {
    mounted_root = root;
    free_bytes = 0;
    if (ctw_components_present(media) != 1) return -3;
    return ctw_component_slot(media,fd,NULL,32,key,writable);
}
"""


def record(path, data, kind=component.FILE, mode=0o644):
    name = path.encode()
    return component.RECORD.pack(kind, len(name), mode, len(data)) + name + data


@unittest.skipUnless(shutil.which("cc") and shutil.which(ctw.openssl()), "cc and OpenSSL required")
class ComponentEngine(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sodium = ctypes.util.find_library("sodium")
        if not sodium:
            raise unittest.SkipTest("libsodium required for the boot verifier")
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        root = Path(temp.name)
        source, library = root / "component.c", root / "component.so"
        source.write_text(HARNESS)
        (root / "linux").mkdir()
        (root / "linux/loop.h").write_text("/* no loop device */\n")
        link = sodium if os.path.isabs(sodium) else "-l:" + sodium
        shared = "-dynamiclib" if sys.platform == "darwin" else "-shared"
        subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-O2", "-fPIC",
                        shared, "-I", root, "-I", COMMON, source, link, "-o", library], check=True)
        lib = ctypes.CDLL(str(library))
        cls.engine = lib.exercise
        cls.engine.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint,
                               ctypes.c_uint64, ctypes.c_char_p, ctypes.c_int, ctypes.c_uint]
        cls.engine.restype = ctypes.c_int
        cls.slot_update = lib.slot_update
        cls.slot_update.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_char_p, ctypes.c_int]
        cls.slot_update.restype = ctypes.c_int
        cls.keys = dict(key=root / "test.pem", public_key=root / "test.pub")
        subprocess.run([ctw.openssl(), "genpkey", "-algorithm", "Ed25519", "-out", cls.keys["key"]],
                       check=True)
        export = [ctw.openssl(), "pkey", "-in", cls.keys["key"], "-pubout"]
        subprocess.run([*export, "-out", cls.keys["public_key"]], check=True)
        cls.public = subprocess.check_output([*export, "-outform", "DER"])[-32:]

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="component engine ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.slot = self.root / "installed"
        self.slot.mkdir()
        self.state = self.slot / ".diamond-ctw"

    def signed(self, records, slug="books", arch=32, version=20, tail=b""):
        """Also sign malformed records to exercise the independent boot-side checks."""
        folder = Path(tempfile.mkdtemp(dir=self.root)) / slug
        folder.mkdir()
        raw = b"".join(records) + tail
        hashes = []
        for offset in range(0, len(raw), ctw.BLOCK):
            block = raw[offset:offset + ctw.BLOCK]
            digest = hashlib.sha256(block).digest()
            hashes.append(digest)
            (folder / (digest.hex() + ".ctw")).write_bytes(ctw.PART.pack(ctw.PART_MAGIC, arch, version) + block)
        body = component.HEADER.pack(component.MAGIC, arch, version, len(raw), ctw.BLOCK,
                                     len(records), slug.encode()) + b"".join(hashes)
        (folder / component.MANIFEST).write_bytes(body + ctw._signature(body, **self.keys))
        return folder

    def process(self, folder, *, installed=10, write=False, arch=32, slug=None, available=0):
        media = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        root = os.open(self.slot, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            return self.engine(media, root, (slug or folder.name).encode(), arch, installed,
                               self.public, write, available)
        finally:
            os.close(media)
            os.close(root)

    def install(self, folder, **options):
        self.assertEqual(self.process(folder, **options), 1)
        self.assertEqual(self.process(folder, write=True, **options), 1)

    def media(self, *folders, pending=None):
        directory = self.root / "update"
        directory.mkdir()
        for folder in folders:
            folder.rename(directory / folder.name)
        sectors = bytearray(2048)
        ctw.PART.pack_into(sectors, 0, b"DMAPP003", 32, 10)
        if pending:
            header = (directory / pending / component.MANIFEST).read_bytes()
            struct.pack_into("<8sQQB8s32s64s", sectors, 512, b"DMPEND03", 10, 20, 32, b"DMCMP001",
                             hashlib.sha256(header).digest(), pending.encode())
        struct.pack_into("<I", sectors, 1024 + 24, 2)
        struct.pack_into("<H", sectors, 1024 + 56, 0xef53)
        struct.pack_into("<16s", sectors, 1024 + 120, b"DIAMOND_APPS")
        (self.root / "sectors").write_bytes(sectors)
        return directory

    def update(self, writable=True):
        media = os.open(self.root / "update", os.O_RDONLY | os.O_DIRECTORY)
        root = os.open(self.slot, os.O_RDONLY | os.O_DIRECTORY)
        try:
            with (self.root / "sectors").open("r+b") as fd:
                return self.slot_update(media, fd.fileno(), root, self.public, writable)
        finally:
            os.close(root)
            os.close(media)

    @unittest.skipUnless(shutil.which("mke2fs") and ctw_contents.debugfs_path(), "e2fsprogs required")
    def test_books_and_camera_from_real_ext4(self):
        tree, image, update = self.root / "tree", self.root / "apps.img", self.root / "update"
        book = tree / BOOKS / "reader.py"
        book.parent.mkdir(parents=True)
        book.write_bytes(b"reader" + bytes(3 * ctw.BLOCK) + b"end")
        book.chmod(0o751)
        (book.parent / "current").symlink_to(book.name)
        camera = tree / CAMERA
        camera.parent.mkdir(parents=True)
        camera.write_bytes(b"camera")
        subprocess.run(["mke2fs", "-q", "-t", "ext4", "-b", "4096", "-d", tree, "-F", image, "32M"],
                       check=True, capture_output=True)
        component.publish(image, update, 32, 20, **self.keys)
        books, camera_update = update / "books", update / "camera"
        meta = component.read_manifest(books, self.keys["public_key"])
        self.assertEqual(meta.hashes.count(ctw.ZERO_HASH), 2)
        zeros = books / (ctw.ZERO_HASH.hex() + ".ctw")
        missing = zeros.rename(self.root / "removed")
        self.assertEqual(self.process(books), -1)
        missing.rename(zeros)
        self.assertEqual(self.process(books), 1)
        self.assertFalse(list(self.slot.iterdir()))
        self.install(books)
        self.assertFalse((self.slot / CAMERA).exists())
        installed = self.slot / BOOKS / "reader.py"
        self.assertEqual(stat.S_IMODE(installed.stat().st_mode), 0o751)
        self.assertEqual((installed.parent / "current").readlink(), Path("reader.py"))
        self.assertEqual(installed.read_bytes(), book.read_bytes())
        self.install(camera_update, installed=20)
        self.assertEqual((self.slot / CAMERA).read_bytes(), camera.read_bytes())
        self.assertEqual((self.state / "base").read_bytes(), b"10\n")
        for folder in (books, camera_update):
            self.assertEqual((self.state / folder.name).read_bytes(), b"20\n")
            digest = hashlib.sha256((folder / "component.ctw").read_bytes()[24:-64]).hexdigest()
            self.assertEqual((self.state / (folder.name + ".content")).read_text(), f"20 {digest}\n")
            self.assertEqual(self.process(folder, installed=20), 0)

    def test_content_marker_failure_keeps_floor_retriable(self):
        version = 2**64 - 1
        folder = self.signed([record(BOOKS + "new", b"data")], version=version)
        self.state.mkdir()
        marker = self.state / "books.content"
        marker.mkdir()
        self.assertEqual(self.process(folder, write=True), -1)
        self.assertFalse((self.state / "books").exists())
        marker.rmdir()
        self.install(folder)
        digest = hashlib.sha256((folder / "component.ctw").read_bytes()[24:-64]).hexdigest()
        self.assertEqual(marker.read_text(), f"{version} {digest}\n")

    def test_legacy_floors_protect_overlapping_groups_in_both_directions(self):
        self.state.mkdir()
        (self.state / "base").write_text("10\n")
        for old, group in (("usr-bin", "system-runtime"), ("diamond-services", "windows-runtime"),
                           ("arm-linux-gnueabihf-libraries", "system-runtime"), ("box86", "launcher-runtime"),
                           ("wine", "windows-runtime")):
            with self.subTest(old=old, group=group):
                path = component.RUNTIME + "usr/bin/test"
                (self.state / old).write_text("30\n")
                self.assertEqual(self.process(self.signed([record(path, b"x")], group), installed=30), 0)
                (self.state / old).unlink()
                (self.state / group).write_text("30\n")
                self.assertEqual(self.process(self.signed([record(path, b"x")], old), installed=30), 0)
                (self.state / group).unlink()

    def test_legacy_android_and_split_launcher_versions(self):
        path = component.RUNTIME + "opt/diamond-apk/share/apk-starter/apk_starter/launch.py"
        apk = component.RUNTIME + "opt/diamond-apk/bin/apk-starter"
        self.install(self.signed([record(path, b"legacy")], "android-runtime", version=21))
        self.assertFalse((self.state / "android-runtime.content").exists())
        self.assertEqual(self.process(self.signed([record(path, b"x")], "launcher-runtime"), installed=21), 0)
        self.install(self.signed([record(path, b"launcher")], "launcher-runtime", version=25), installed=21)
        self.assertEqual(self.process(self.signed([record(path, b"x")], "android-runtime", version=23),
                                      installed=25), 0)
        self.install(self.signed([record(apk, b"android")], "android-runtime", version=25), installed=25)
        self.install(self.signed([record(apk, b"new")], "android-runtime", version=30), installed=25)
        self.install(self.signed([record(path, b"next")], "launcher-runtime", version=26), installed=30)
        self.assertEqual((self.slot / path).read_bytes(), b"next")

    def test_slot_dependencies_stop_on_incomplete_runtime_and_retry(self):
        folders = [self.signed([record(component.RUNTIME + slug, b"new")], slug)
                   for slug in ("windows", "windows-runtime", "launcher-runtime", "system-runtime")]
        media = self.media(*folders)
        index = media / "launcher-runtime" / component.MANIFEST
        missing = index.rename(self.root / "missing")
        self.assertEqual(self.update(writable=False), -1)
        self.assertFalse(self.state.exists())
        self.assertEqual(self.update(), -1)
        self.assertTrue((self.state / "system-runtime").is_file())
        self.assertFalse((self.state / "windows-runtime").exists())
        self.assertFalse((self.state / "windows").exists())
        missing.rename(index)
        self.assertEqual(self.update(), 1)
        self.assertEqual(self.update(), 0)
        for folder in folders:
            self.assertEqual((self.state / folder.name).read_text(), "20\n")

    def test_pending_digest_stays_pinned_and_remaining_runtimes_stay_ordered(self):
        payload = [record(BOOKS + "reader", b"unchanged")]
        books = self.signed(payload)
        media = self.media(books, self.signed([record(component.RUNTIME + "sys", b"s")], "system-runtime"),
                           self.signed([record(component.RUNTIME + "shared", b"l")], "launcher-runtime"),
                           self.signed([record(component.RUNTIME + "wine", b"w")], "windows-runtime"),
                           pending="books")
        index = media / "books" / component.MANIFEST
        original = index.read_bytes()
        # Equal content with a different signed release must never clear a pending update.
        index.write_bytes((self.signed(payload, version=21) / component.MANIFEST).read_bytes())
        self.assertEqual(self.update(), -2)
        self.assertFalse(self.state.exists())
        index.write_bytes(original)
        launcher = media / "launcher-runtime"
        next(p for p in launcher.iterdir() if p.name != component.MANIFEST).unlink()
        self.assertEqual(self.update(), -1)
        self.assertEqual((self.state / "books").read_text(), "20\n")
        self.assertEqual((self.state / "system-runtime").read_text(), "20\n")
        self.assertFalse((self.state / "windows-runtime").exists())
        self.assertEqual((self.root / "sectors").read_bytes()[512:1024], bytes(512))

    def test_install_preserves_exact_matches_and_rewinds_on_late_mismatch(self):
        root = self.slot / BOOKS
        root.mkdir(parents=True)
        large = b"z" * (ctw.BLOCK + 8192)
        (root / "a").write_bytes(large)
        (root / "a").chmod(0o644)
        (root / "b").symlink_to("a")
        (root / "c").write_bytes(large[:-1] + b"x")
        (root / "c").chmod(0o644)
        (root / "d").write_bytes(b"executable")
        (root / "d").chmod(0o644)
        os.link(root / "d", root / "e")
        (root / "f").write_bytes(b"mode")
        (root / "f").chmod(0o644)
        before = {p.name: p.lstat().st_ino for p in root.iterdir()}
        self.install(self.signed([
            record(BOOKS + "a", large), record(BOOKS + "b", b"a", component.LINK),
            record(BOOKS + "c", large), record(BOOKS + "d", b"executable"),
            record(BOOKS + "f", b"mode", mode=0o755),
        ], "system-runtime"))
        for name in ("a", "b", "e"):
            self.assertEqual((root / name).lstat().st_ino, before[name])
        for name in ("c", "d", "f"):
            self.assertNotEqual((root / name).lstat().st_ino, before[name])
        self.assertEqual((root / "c").read_bytes(), large)
        self.assertEqual((root / "d").stat().st_nlink, 1)
        self.assertEqual(stat.S_IMODE((root / "f").stat().st_mode), 0o755)
        self.assertEqual((self.state / "system-runtime").read_text(), "20\n")

    def test_independent_floors_and_corrupt_state(self):
        def books(v):
            return self.signed([record(BOOKS + "version", str(v).encode())], version=v)
        self.assertEqual(self.process(books(10)), 0)
        self.assertFalse(self.state.exists())
        self.install(books(30))
        camera = self.signed([record(CAMERA, b"new camera")], slug="camera", version=18)
        self.install(camera, installed=30)
        self.assertEqual(self.process(books(29), installed=30), 0)
        self.assertEqual(self.process(camera, installed=30), 0)
        self.assertEqual((self.slot / BOOKS / "version").read_bytes(), b"30")
        self.assertEqual((self.state / "camera").read_text(), "18\n")
        newer = books(31)
        for invalid in (b"9\n", b"0\n", b"30", b"30x\n", b"18446744073709551616\n"):
            with self.subTest(invalid=invalid):
                (self.state / "books").write_bytes(invalid)
                self.assertEqual(self.process(newer, installed=30), -1)

    def test_media_removed_after_preflight_retries_without_advancing_floor(self):
        old = self.slot / BOOKS / "reader"
        old.parent.mkdir(parents=True)
        old.write_bytes(b"original")
        payload = b"x" * ctw.BLOCK
        folder = self.signed([record(BOOKS + "index", b"first"), record(BOOKS + "reader", payload)])
        meta = component.read_manifest(folder, self.keys["public_key"])
        last = folder / (meta.hashes[-1].hex() + ".ctw")
        self.assertEqual(self.process(folder), 1)
        removed = last.rename(self.root / "removed")
        self.assertEqual(self.process(folder, write=True), -1)
        self.assertEqual((old.parent / "index").read_bytes(), b"first")
        self.assertEqual(old.read_bytes(), b"original")
        self.assertFalse((self.state / "books").exists())
        removed.rename(last)
        self.install(folder)
        self.assertEqual(old.read_bytes(), payload)
        self.assertEqual((self.state / "books").read_text(), "20\n")
        self.assertFalse((self.state / ".stage").exists())

    def test_record_header_straddles_two_chunks(self):
        prefix = BOOKS + "a"
        data = b"a" * (ctw.BLOCK - len(record(prefix, b"")) - 5)
        folder = self.signed([record(prefix, data), record(BOOKS + "b", b"tail")], arch=64)
        self.assertEqual(self.process(folder), -2)
        self.install(folder, arch=64)
        self.assertEqual((self.slot / prefix).read_bytes(), data)
        self.assertEqual((self.slot / BOOKS / "b").read_bytes(), b"tail")

    def test_updater_installs_when_unchanged_runtime_library_exceeds_free_space(self):
        updater = component.RUNTIME + "usr/bin/diamond-ota"
        library = component.RUNTIME + "usr/lib/libLLVM.so"
        for path in (updater, library):
            (self.slot / path).parent.mkdir(parents=True)
        data = b"l" * (ctw.BLOCK + 8129)
        old = self.slot / updater
        old.write_bytes(b"old client")
        large = self.slot / library
        large.write_bytes(data)
        large.chmod(0o644)
        inode = large.stat().st_ino
        folder = self.signed([record(updater, b"new client", mode=0o755),
                              record(library, data)], "system-runtime")
        free = 64 << 10
        # Do not trust a matching size, or modify the updater on a failed pass.
        large.write_bytes(data[:-1] + b"x")
        self.assertEqual(self.process(folder, available=free), -1)
        self.assertEqual(old.read_bytes(), b"old client")
        large.write_bytes(data)
        os.link(large, self.root / "also-linked")
        self.assertEqual(self.process(folder, available=free), -1)
        (self.root / "also-linked").unlink()
        self.install(folder, available=free)
        self.assertEqual(large.stat().st_ino, inode)
        self.assertEqual(old.read_bytes(), b"new client")
        self.assertEqual(old.stat().st_mode & 0o777, 0o755)
        self.assertEqual((self.state / "system-runtime").read_text(), "20\n")

    def test_nearly_full_slot_only_credits_its_own_interrupted_stage(self):
        data = os.urandom(512 << 10)
        folder = self.signed([record(BOOKS + "reader", data)])
        self.state.mkdir()
        (self.state / "base").write_text("10\n")
        stage = self.state / ".stage"
        available = 64 << 10
        self.assertEqual(self.process(folder, available=available), -1)
        other = self.root / "other"
        other.write_bytes(data)
        stage.symlink_to(other)
        self.assertEqual(self.process(folder, available=available), -1)
        stage.unlink()
        os.link(other, stage)
        self.assertEqual(self.process(folder, available=available), -1)
        other.unlink()
        self.assertEqual(self.process(folder, available=available), 1)
        self.assertEqual(stage.read_bytes(), data)
        self.assertEqual(self.process(folder, write=True), 1)
        self.assertFalse(stage.exists())
        self.assertEqual((self.slot / BOOKS / "reader").read_bytes(), data)

    def test_manifest_chunk_and_link_checks_before_install(self):
        folder = self.signed([record(BOOKS + "file", b"valid")])
        manifest = folder / component.MANIFEST
        block = next(p for p in folder.iterdir() if p != manifest)
        self.assertEqual(self.process(folder, slug="camera"), -2)
        for file, result in ((manifest, -2), (block, -1)):
            raw = file.read_bytes()
            file.write_bytes(raw[:-1] + bytes([raw[-1] ^ 1]))
            self.assertEqual(self.process(folder), result)
            file.write_bytes(raw)
            outside = file.rename(self.root / file.name)
            file.symlink_to(outside)
            self.assertEqual(self.process(folder), result)
            file.unlink()
            outside.rename(file)
        raw = block.read_bytes()
        block.write_bytes(ctw.PART.pack(ctw.PART_MAGIC, 32, 19) + raw[ctw.PART.size:])
        self.assertEqual(self.process(folder), -1)
        self.assertFalse(list(self.slot.iterdir()))

    def test_unsafe_paths_and_records(self):
        valid = record(BOOKS + "a", b"data")
        for path in ("/etc/shadow", "opt/diamond/bin/other", BOOKS + "../../x", BOOKS + "./a",
                     BOOKS + "dir//a", BOOKS + "a\0b", BOOKS + "a\\b", BOOKS + "x" * 256):
            with self.subTest(path=path):
                self.assertEqual(self.process(self.signed([record(path, b"data")])), -1)
        for target in (b"/outside", b"../../../../outside", b"a\0b", b"a\\b"):
            with self.subTest(target=target):
                folder = self.signed([record(BOOKS + "link", target, kind=component.LINK)])
                self.assertEqual(self.process(folder), -1)
        for records in ([valid, valid], [valid, record(BOOKS + "a/child", b"")],
                        [record(BOOKS + "z", b""), valid],
                        [record(BOOKS + "mode", b"", mode=0o4755)], [valid[:-1]]):
            self.assertEqual(self.process(self.signed(records)), -1)
        self.assertEqual(self.process(self.signed([valid], tail=b"extra")), -1)
        self.assertFalse(list(self.slot.iterdir()))

    def test_installed_parent_symlink_is_never_followed(self):
        folder = self.signed([record(BOOKS + "file", b"data")])
        outside = self.root / "outside"
        outside.mkdir()
        for path in (self.slot / "opt", self.state):
            path.symlink_to(outside, target_is_directory=True)
            self.assertEqual(self.process(folder), -1)
            path.unlink()
        self.assertFalse(list(outside.iterdir()))


if __name__ == "__main__":
    unittest.main()
