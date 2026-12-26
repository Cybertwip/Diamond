# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Build real ext4 fixtures, independently decode their signed component streams."""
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


class Policy(unittest.TestCase):
    def test_only_applications_are_selectable(self):
        self.assertEqual(set(components.APPS), {
            "openxcloud", "virtua", "windows", "android-runtime", "aurora-store",
            "music", "video", "neogeo", "camera", "books", "phone", "alice", "wi-fi"})
        for slug in components.APPS:
            expected = ["system-runtime"]
            if slug in ("virtua", "windows", "android-runtime"):
                expected.append("launcher-runtime")
            if slug == "windows":
                expected.append("windows-runtime")
            self.assertEqual(components.dependencies(slug), tuple(expected))
        for slug in (*components.RUNTIMES, "usr-bin", "libc", "box64", "wine"):
            with self.assertRaises(ValueError):
                components.dependencies(slug)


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
        inventory = components.tree_inventory(self.tree, 64)
        (self.tree / components.INVENTORY).write_bytes(inventory)
        labels = self.publish(64)
        self.assertEqual(set(labels), {"books", "alice", "phone", "camera", "system-runtime", "neogeo"})
        self.assertEqual(set(d.name for d in self.destination.iterdir()), set(labels))
        self.assertEqual(labels["alice"], "Alice (SMS)")
        lines = []
        for slug in sorted(labels):
            meta = components.validate_previous(self.destination / slug, self.public, 64, 123)
            self.assertEqual(meta.slug, slug)
            digest = hashlib.sha256(meta.signed[24:-64]).hexdigest()
            self.assertEqual(components.content_id(meta), digest)
            lines.append(f"{slug} {digest}\n")
        self.assertEqual(inventory, "".join(lines).encode("ascii"))
        files = self.decode("books", 64, 123)
        self.assertEqual(len(files), 5)
        for path in self.books.iterdir():
            kind = 2 if path.is_symlink() else 1
            content = str(path.readlink()).encode() if kind == 2 else path.read_bytes()
            self.assertEqual(files[path.relative_to(self.tree).as_posix()],
                             (kind, stat.S_IMODE(path.lstat().st_mode), content))
        mode = stat.S_IMODE((self.runtime / "bin").lstat().st_mode)
        system = self.decode("system-runtime", 64, 123)
        self.assertEqual(system[RUNTIME + "bin"], (2, mode, b"usr/bin"))
        self.assertEqual(system[RUNTIME + "usr/lib/alias"], (2, mode, b"../bin/extra"))
        self.assertEqual(system[RUNTIME + "usr/lib/regular"][2], b"runtime")
        self.assertEqual(system[RUNTIME + "usr/bin/extra"][2], b"")

    def test_grouped_dependencies_and_catalog(self):
        packages = {
            "windows": {"opt/diamond-apk/bin/diamond-box86", "usr/bin/diamond-windows"},
            "android-runtime": {"opt/diamond-apk/bin/apk-starter", "opt/diamond-apk/lib/libandroid.so"},
            "virtua": {"opt/diamond-apk/bin/diamond-virtua"},
            "openxcloud": {"usr/bin/openxcloud"},
            "aurora-store": {"opt/diamond-apk/share/apk-starter/aurora.apk"},
            "launcher-runtime": {"usr/bin/box86", "usr/bin/box64",
                                 "opt/diamond-apk/share/locale/de/LC_MESSAGES/apk-starter.mo",
                                 "opt/diamond-apk/share/apk-starter/apk_starter/launch/run.py"},
            "windows-runtime": {"usr/lib/i386-linux-gnu/libc.so.6", "usr/lib/x86_64-linux-gnu/libc.so.6",
                                "opt/diamond/wow64-runtime.squashfs", "opt/diamond/wine32-runtime.squashfs",
                                "opt/diamond/wow64-debian-packages.json",
                                "usr/share/wine/icon.svg", "usr/lib/wine/wineserver"},
            "system-runtime": {"usr/bin/7zz", "usr/bin/ffplay", "usr/bin/diamond-ota", "etc/config",
                               "usr/lib/diamond-gles/libGL.so",
                               "usr/lib/arm-linux-gnueabihf/libc.so.6", "usr/lib/aarch64-linux-gnu/libc.so.6",
                               "usr/lib/python3.13/os.py", "opt/diamond/licenses/wine/NOTICE", "new/tool"},
        }
        for paths in packages.values():
            for name in paths:
                program = self.runtime / name
                program.parent.mkdir(parents=True, exist_ok=True)
                program.write_text(name)
                program.chmod(0o755)
        (self.tree / "etc").mkdir()
        (self.tree / components.INVENTORY).write_bytes(components.tree_inventory(self.tree, 32))
        (self.tree / "etc/diamond-apps.sha256").write_text("protected")
        self.assertEqual(set(self.publish()), set(packages) | {"books"})
        for slug, paths in packages.items():
            self.assertEqual(set(self.decode(slug, 32, 123)), {RUNTIME + name for name in paths})
        with self.image.open("r+b") as out:
            out.write(PART.pack(b"DMAPP003", 32, 124))
        release = self.root / "release"
        ctw.publish_apps(self.image, release, 32, 124, key=self.key, public_key=self.public)
        report = (release / "contents.txt").read_text()
        self.assertIn("requires system-runtime/, launcher-runtime/, windows-runtime/", report)
        for slug in packages:
            old = components.read_manifest(self.destination / slug, self.public)
            new = components.read_manifest(release / slug, self.public)
            self.assertNotEqual(old.version, new.version)
            self.assertEqual(components.content_id(old), components.content_id(new))

    def test_reject_inventory_after_runtime_change(self):
        library = self.runtime / "usr/lib/libc.so.6"
        library.parent.mkdir(parents=True)
        library.write_bytes(b"old")
        (self.tree / "etc").mkdir()
        before = components.tree_inventory(self.tree, 32)
        (self.tree / components.INVENTORY).write_bytes(before)
        library.write_bytes(b"new")
        after = components.tree_inventory(self.tree, 32)
        self.assertEqual(before.splitlines()[0], after.splitlines()[0])
        self.assertNotEqual(before.splitlines()[1], after.splitlines()[1])
        with self.assertRaisesRegex(ValueError, "component inventory"):
            self.publish()

    def test_app_change_does_not_republish_unchanged_factory_runtime(self):
        library = self.runtime / "usr/lib/libc.so.6"
        library.parent.mkdir(parents=True)
        library.write_bytes(b"shared library")
        metadata = self.tree / "etc"
        metadata.mkdir()
        (metadata / "diamond-apps-release").write_text("factory\n")
        before = components.tree_inventory(self.tree, 32)
        (self.tree / components.INVENTORY).write_bytes(before)
        factory = dict(line.split() for line in before.decode().splitlines())

        # New image metadata, timestamps and inode assignments are not file stream fields.
        (metadata / "diamond-apps-release").write_text("next\n")
        (metadata / "diamond-apps.sha256").write_text("new checksums\n")
        replacement = library.with_suffix(".tmp")
        replacement.write_bytes(library.read_bytes())
        replacement.chmod(stat.S_IMODE(library.stat().st_mode))
        os.utime(replacement, (1234, 1234))
        replacement.replace(library)
        self.assertEqual(components.tree_inventory(self.tree, 32), before)
        (self.books / "reader.py").write_bytes(b"new reader")
        (self.tree / components.INVENTORY).write_bytes(components.tree_inventory(self.tree, 32))
        slugs = self.publish(version=124)
        self.assertEqual(set(slugs), {"books", "system-runtime"})
        changed = {slug for slug in slugs if factory[slug] != components.content_id(
            components.read_manifest(self.destination / slug, self.public))}
        self.assertEqual(changed, {"books"})

    def test_large_stream_includes_zero_chunks_and_handles_duplicate_hashes(self):
        data = b"prefix" + bytes(3 * BLOCK) + b"last"
        (self.books / "reader.py").write_bytes(data)
        (self.tree / "etc").mkdir()
        (self.tree / components.INVENTORY).write_bytes(components.tree_inventory(self.tree, 32))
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
