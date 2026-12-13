# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Build real ext4 fixtures, independently decode their signed component streams."""
import hashlib
from pathlib import Path
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "device/common"))
import ctw_components as components
import ctw_contents
import split_ctw as ctw
sys.path.pop(0)

BLOCK = 4 << 20
HEADER = struct.Struct("<8sB7xQQII64s")
RECORD = struct.Struct("<HHIQ")
PART = struct.Struct("<8sBQ")
RUNTIME = "opt/diamond/runtime/"


@unittest.skipUnless(shutil.which(ctw.openssl()) and shutil.which("mke2fs") and ctw_contents.debugfs_path(),
                     "requires OpenSSL and e2fsprogs")
class Components(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="components with spaces ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.tree = self.root / "tree"
        self.runtime = self.tree / RUNTIME
        self.books = self.runtime / "opt/diamond/books"
        self.books.mkdir(parents=True)
        (self.books / "reader.py").write_bytes(b"book data")
        self.image = self.root / "apps.img"
        self.destination = self.root / "update"
        self.key = self.root / "private.pem"
        self.public = self.root / "public.pem"
        self.run_openssl("genpkey", "-algorithm", "Ed25519", "-out", self.key)
        self.run_openssl("pkey", "-in", self.key, "-pubout", "-out", self.public)

    def run_openssl(self, *args):
        subprocess.run([ctw.openssl(), *args], check=True, capture_output=True)

    def publish(self, bits=32, version=123):
        subprocess.run(["mke2fs", "-q", "-t", "ext4", "-b", "4096", "-d", self.tree, "-F",
                        self.image, "32M"], check=True, capture_output=True)
        return components.publish(self.image, self.destination, bits, version,
                                  key=self.key, public_key=self.public)

    def test_migrate_flat_catalog_and_republish_from_finder(self):
        keys = dict(key=self.key, public_key=self.public)
        self.image.write_bytes(b"previous image")
        ctw.publish_apps(self.image, self.destination, 32, 100, **keys)
        self.assertTrue((self.destination / "apps.ctw").is_file())
        camera = self.runtime / "opt/diamond/bin/diamond-camera.py"
        camera.parent.mkdir(parents=True)
        camera.write_bytes(b"camera data")
        subprocess.run(["mke2fs", "-q", "-t", "ext4", "-b", "4096", "-d", self.tree, "-F",
                        self.image, "32M"], check=True, capture_output=True)
        for version in (101, 102):
            with self.image.open("r+b") as out:
                out.write(PART.pack(b"DMAPP003", 32, version))
            index = ctw.publish_apps(self.image, self.destination, 32, version, **keys)
            self.assertEqual(index, self.destination / "full/apps.ctw")
            self.assertFalse(list(self.destination.glob("*.ctw")))
            report = (self.destination / "contents.txt").read_text()
            for folder in (self.destination, self.destination / "full", self.destination / "books"):
                (folder / ".DS_Store").write_bytes(b"\0\0\0\1Bud1finder")
            self.assertEqual(ctw.list_contents(self.destination, public_key=self.public), report)
            for name in ("books", "camera"):
                self.assertIn(name + "/", report)
                self.assertIn(f"Version {version}", ctw.list_contents(
                    self.destination / name, public_key=self.public))
        (self.destination / "books/.DS_Store").write_bytes(b"keep me")
        with self.assertRaisesRegex(ValueError, "unexpected file"):
            ctw.publish_apps(self.image, self.destination, 32, 102, **keys)
        self.assertEqual((self.destination / "books/.DS_Store").read_bytes(), b"keep me")

    def decode(self, slug, bits, version):
        directory = self.destination / slug
        raw = (directory / "component.ctw").read_bytes()
        message, signature = self.root / "body", self.root / "signature"
        message.write_bytes(raw[:-64])
        signature.write_bytes(raw[-64:])
        self.run_openssl("pkeyutl", "-verify", "-rawin", "-pubin", "-inkey", self.public,
                         "-in", message, "-sigfile", signature)
        magic, arch, ver, size, block_size, count, label = HEADER.unpack_from(raw)
        self.assertEqual((magic, arch, ver, block_size, label),
                         (b"DMCMP001", bits, version, BLOCK, slug.encode().ljust(64, b"\0")))
        self.assertEqual(len(raw), HEADER.size + 32 * ((size + BLOCK - 1) // BLOCK) + 64)
        stream = bytearray()
        for offset in range(HEADER.size, len(raw) - 64, 32):
            digest = raw[offset:offset + 32]
            data = (directory / (digest.hex() + ".ctw")).read_bytes()
            self.assertEqual(PART.unpack_from(data), (b"DMBLK003", bits, version))
            self.assertEqual(len(data), PART.size + min(BLOCK, size - len(stream)))
            self.assertEqual(hashlib.sha256(data[PART.size:]).digest(), digest)
            stream.extend(data[PART.size:])
        self.assertEqual(len(stream), size)
        files = {}
        cursor = 0
        for _ in range(count):
            kind, length, mode, size = RECORD.unpack_from(stream, cursor)
            cursor += RECORD.size
            name = stream[cursor:cursor + length].decode()
            cursor += length
            files[name] = kind, mode, bytes(stream[cursor:cursor + size])
            cursor += size
        self.assertEqual(cursor, len(stream))
        self.assertEqual(len(files), count)
        self.assertEqual(list(files), sorted(files))
        return files

    def test_sorted_mixed_files_links_and_inventory_exclusion(self):
        (self.books / "reader.py").chmod(0o751)
        (self.books / "empty file").touch(mode=0o600)
        (self.books / "alias").symlink_to("reader.py")
        long_name = "a" * 60
        (self.books / long_name).write_bytes(b"long")
        (self.books / "long link").symlink_to(long_name)
        (self.runtime / "bin").symlink_to("usr/bin")
        (self.runtime / "usr/bin").mkdir(parents=True)
        (self.runtime / "usr/bin/extra").touch()
        (self.runtime / "usr/bin/neogeo").write_bytes(b"game")
        (self.runtime / "usr/lib").mkdir()
        (self.runtime / "usr/lib/regular").write_bytes(b"runtime")
        (self.runtime / "usr/lib/alias").symlink_to("../bin/extra")
        for path in ("libexec/alice.py", "libexec/phone.py", "bin/diamond-camera.py"):
            target = self.runtime / "opt/diamond" / path
            target.parent.mkdir(exist_ok=True)
            target.write_text("demo")
        (self.tree / "etc").mkdir()
        (self.tree / "etc/diamond-apps.sha256").write_text("protected")
        (self.tree / "unrelated.bin").write_bytes(b"outside")
        labels = self.publish(64)
        self.assertEqual(set(labels), {"books", "alice", "phone", "camera", "runtime-settings",
                                       "usr-bin", "usr-lib", "neogeo"})
        self.assertEqual(set(d.name for d in self.destination.iterdir()), set(labels))
        self.assertEqual(labels["alice"], "Alice (SMS)")
        for slug in labels:
            meta = components.validate_previous(self.destination / slug, self.public, 64, 123)
            self.assertEqual(meta.slug, slug)
        files = self.decode("books", 64, 123)
        self.assertEqual(len(files), 5)
        for path in self.books.iterdir():
            kind = 2 if path.is_symlink() else 1
            content = str(path.readlink()).encode() if kind == 2 else path.read_bytes()
            self.assertEqual(files[path.relative_to(self.tree).as_posix()],
                             (kind, stat.S_IMODE(path.lstat().st_mode), content))
        mode = stat.S_IMODE((self.runtime / "bin").lstat().st_mode)
        self.assertEqual(self.decode("runtime-settings", 64, 123), {RUNTIME + "bin": (2, mode, b"usr/bin")})
        self.assertEqual(self.decode("usr-lib", 64, 123)[RUNTIME + "usr/lib/alias"], (2, mode, b"../bin/extra"))

    def test_windows_catalog_and_native_helper_ship_together(self):
        paths = {"opt/diamond-apk/bin/diamond-box86", "usr/bin/diamond-windows"}
        for name in paths | {"opt/diamond-apk/bin/apk-starter", "usr/bin/box86"}:
            program = self.runtime / name
            program.parent.mkdir(parents=True, exist_ok=True)
            program.write_text(name)
            program.chmod(0o755)
        self.publish()
        self.assertEqual(set(self.decode("windows", 32, 123)), {RUNTIME + name for name in paths})
        self.assertEqual(set(self.decode("android-runtime", 32, 123)),
                         {RUNTIME + "opt/diamond-apk/bin/apk-starter"})
        self.assertEqual(set(self.decode("box86", 32, 123)), {RUNTIME + "usr/bin/box86"})

    def test_large_stream_includes_zero_chunks_and_handles_duplicate_hashes(self):
        data = b"prefix" + bytes(3 * BLOCK) + b"last"
        (self.books / "reader.py").write_bytes(data)
        self.publish()
        folder = self.destination / "books"
        self.assertEqual(len(list(folder.glob("*.ctw"))), 4)
        meta = components.validate_previous(folder, self.public)
        self.assertEqual(meta.file_count, 1)
        self.assertEqual(meta.hashes[1:3], (hashlib.sha256(bytes(BLOCK)).digest(),) * 2)
        self.assertEqual(self.decode("books", 32, 123)[RUNTIME + "opt/diamond/books/reader.py"][2], data)

    def test_reject_unmanaged_damaged_or_mixed_component(self):
        self.publish()
        directory = self.destination / "books"
        manifest = directory / "component.ctw"
        valid = components.read_manifest(manifest, self.public)
        self.assertEqual(valid, components.validate_previous(directory, self.public))
        for arch, version in ((32, 122), (64, 123)):
            with self.assertRaisesRegex(ValueError, "identity"):
                components.validate_previous(directory, self.public, arch, version)
        notes = directory / "notes"
        notes.write_text("keep this")
        with self.assertRaisesRegex(ValueError, "unexpected"):
            components.validate_previous(directory, self.public)
        with self.assertRaisesRegex(ValueError, "empty"):
            components.publish(self.image, self.destination, 32, 124, key=self.key, public_key=self.public)
        self.assertEqual(notes.read_text(), "keep this")
        notes.unlink()
        manifest.write_bytes(valid.signed[:-64] + bytes(64))
        with self.assertRaisesRegex(ValueError, "signature"):
            components.validate_previous(directory, self.public)
        manifest.write_bytes(valid.signed)
        part = directory / (valid.hashes[0].hex() + ".ctw")
        good = part.read_bytes()
        for data in (good[:-1], good[:-1] + b"x", PART.pack(b"DMBLK003", 64, 123) + good[PART.size:]):
            part.write_bytes(data)
            with self.assertRaises(ValueError):
                components.validate_previous(directory, self.public)
        part.unlink()
        with self.assertRaises(ValueError):
            components.validate_previous(directory, self.public)
        copy = self.root / "unmanaged"
        copy.write_bytes(good)
        part.symlink_to(copy)
        with self.assertRaises(ValueError):
            components.validate_previous(directory, self.public)

    def test_reject_link_escaping_runtime(self):
        (self.books / "escape").symlink_to("../../../../etc/passwd")
        with self.assertRaisesRegex(ValueError, "Escaping"):
            self.publish()


if __name__ == "__main__":
    unittest.main()
