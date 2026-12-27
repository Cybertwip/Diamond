# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Exercise signed CTW production with a disposable Ed25519 key and local test images."""
import hashlib
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "device/common"))
import split_ctw as ctw
import update_package
sys.path.pop(0)


BLOCK = 4194304
HEADER = struct.Struct("<8sBBHQQI32s")
PREFIX = struct.Struct("<8sBQ")


def digest(data):
    return hashlib.sha256(data).digest()


@unittest.skipUnless(shutil.which(ctw.openssl()), "OpenSSL required for signing fixtures")
class SplitUpdateTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.image = self.root / "image"
        self.directory = self.root / "arm/update"
        self.boot = self.root / "arm/j36-ultra/update.ctw"
        self.key = self.root / "private.pem"
        self.public = self.root / "public.pem"
        self.keys = dict(key=self.key, public_key=self.public)
        self.run_openssl("genpkey", "-algorithm", "Ed25519", "-out", self.key)
        self.run_openssl("pkey", "-in", self.key, "-pubout", "-out", self.public)

    @staticmethod
    def run_openssl(*args):
        subprocess.run([ctw.openssl(), *args], capture_output=True, check=True)

    def verify(self, path, kind, arch, board, version, image):
        raw = path.read_bytes()
        self.assertEqual(HEADER.unpack_from(raw), (b"DMCTW003", kind, arch, board, version, len(image),
                                                   BLOCK, digest(image)))
        start = HEADER.size
        for offset in range(0, len(image), BLOCK):
            self.assertEqual(raw[start:start + 32], digest(image[offset:offset + BLOCK]))
            start += 32
        message = self.root / "message"
        signature = self.root / "signature"
        message.write_bytes(raw[:start])
        signature.write_bytes(raw[start:start + 64])
        self.run_openssl("pkeyutl", "-verify", "-pubin", "-inkey", self.public,
                         "-rawin", "-in", message, "-sigfile", signature)
        self.assertEqual(raw[start + 64:], image if kind == 2 else b"")

    def apps(self, image, version, arch=32):
        self.image.write_bytes(image)
        return ctw.publish_apps(self.image, self.directory, arch, version, **self.keys)

    def part(self, data):
        return self.directory / (digest(data).hex() + ".ctw")

    def test_raw_apps_checksum_retired_only_after_signed_publication(self):
        publish = ctw.publish_apps
        for arch in (32, 64):
            folder = self.root / f"arm{arch}"
            folder.mkdir()
            raw = folder / "apps.img"
            checksum = folder / "apps.img.sha256"
            data = PREFIX.pack(b"DMAPP003", arch, 10) + b"image"
            self.image.write_bytes(data)
            sha = digest(data).hex()
            update_package.release_package.publish_shared_image(self.image, raw, sha)
            self.assertEqual(checksum.read_text(), f"{sha}  apps.img\n")
            with patch.object(ctw, "publish_apps", side_effect=OSError("failed")), self.assertRaises(OSError):
                update_package.sign_apps(raw, arch)
            self.assertEqual(checksum.read_text(), f"{sha}  apps.img\n")
            with patch.object(ctw, "publish_apps", side_effect=lambda *args: publish(*args, **self.keys)):
                update_package.sign_apps(raw, arch)
            self.assertFalse(checksum.exists())
            self.verify(folder / "update/apps.ctw", 1, arch, 0, 10, data)

    def test_pack_preserves_signed_index_omits_zero_and_duplicate_blocks(self):
        for arch in (32, 64):
            with self.subTest(arch=arch):
                folder = self.root / f"arm{arch}"
                folder.mkdir()
                image = folder / "apps.img"
                a = b"A" * BLOCK
                image.write_bytes(bytes(BLOCK) + a + a + bytes(BLOCK) + b"tail")
                with patch.dict(os.environ, DIAMOND_CTW_VERSION="100"):
                    self.assertEqual(update_package.stamp_apps(image, arch), 100)
                    with self.assertRaises(ValueError):
                        update_package.stamp_apps(image, arch)
                self.assertEqual(update_package.apps_version(image, arch), 100)
                with self.assertRaises(ValueError):
                    update_package.apps_version(image, 96 - arch)
                index = ctw.publish_apps(image, folder / "update", arch, 100, **self.keys)
                output = folder / "apps.ctwpack"
                update_package.pack(folder, arch, "apps", output, self.public)
                first = image.read_bytes()[:BLOCK]
                expected = index.read_bytes() + b"".join(
                    PREFIX.pack(b"DMBLK003", arch, 100) + block for block in (first, a, b"tail"))
                self.assertEqual(output.read_bytes(), expected)
                part = index.parent / (digest(a).hex() + ".ctw")
                with part.open("r+b") as stream:
                    stream.seek(-1, 2)
                    stream.write(b"x")
                with self.assertRaises(ValueError):
                    update_package.pack(folder, arch, "apps", output, self.public)
                self.assertEqual(output.read_bytes(), expected)

    def test_pack_boot_checks_architecture_and_payload_before_publication(self):
        self.image.write_bytes(b"boot image")
        board = "alcatel-pixi7"
        path = self.root / board / "update.ctw"
        ctw.publish_boot(self.image, path, 64, board, 100, **self.keys)
        output = self.root / "boot.ctwpack"
        with self.assertRaises(ValueError):
            update_package.pack(path.parent, 32, board, output, self.public)
        self.assertFalse(output.exists())
        update_package.pack(path.parent, 64, board, output, self.public)
        self.assertEqual(output.read_bytes(), path.read_bytes())
        path.write_bytes(path.read_bytes()[:-1] + b"x")
        with self.assertRaises(ValueError):
            update_package.pack(path.parent, 64, board, output, self.public)

    def test_signed_boot_per_board_and_architecture(self):
        data = b"a" * BLOCK + b"short last block"
        self.image.write_bytes(data)
        for board, ident, arch in (("alcatel-pixi7", 1, 32), ("alcatel-pixi7", 1, 64),
                                   ("j36-ultra", 2, 32), ("joinet-j13", 3, 32)):
            with self.subTest(board=board, arch=arch):
                path = self.root / f"arm{arch}" / board / "update.ctw"
                self.assertEqual(ctw.publish_boot(self.image, path, arch, board, 101, **self.keys), path)
                self.verify(path, 2, arch, ident, 101, data)
                listing = ctw.list_contents(path.parent, public_key=self.public)
                self.assertIn(f"{board}   ARM{arch}   Version 101", listing)
                self.assertIn("Kernel and ramdisk", listing)
                self.assertIn(digest(data).hex(), listing)
                with self.assertRaises(ValueError):
                    ctw.publish_boot(self.image, path, arch, board, 100, **self.keys)
                self.verify(path, 2, arch, ident, 101, data)
                path.write_bytes(path.read_bytes()[:-1] + b"x")
                with self.assertRaisesRegex(ValueError, "does not match"):
                    ctw.list_contents(path, public_key=self.public)

    @unittest.skipUnless(shutil.which("mke2fs") and ctw.ctw_contents.debugfs_path(), "requires e2fsprogs")
    def test_apps_contents_match_physical_blocks_and_signed_image(self):
        root = self.root / "tree"
        runtime = root / "opt/diamond/runtime"
        programs = runtime / "usr/bin"
        programs.mkdir(parents=True)
        (programs / "neogeo").write_bytes(b"n" * (BLOCK + 4096))
        (programs / "box64").hardlink_to(programs / "neogeo")
        (programs / "openxcloud").symlink_to("neogeo")
        books = runtime / "opt/diamond/books"
        books.mkdir(parents=True)
        (books / "reader with spaces.py").write_text("books")
        self.directory.parent.mkdir(parents=True)
        image = self.directory.parent / "apps.img"
        subprocess.run(["mke2fs", "-q", "-t", "ext4", "-b", "4096", "-d", root,
                        "-F", image, "24M"], check=True, capture_output=True)
        for arch in (32, 64):
            directory = self.root / f"arm{arch}" / "update"
            index = ctw.publish_apps(image, directory, arch, 11, **self.keys)
            report = directory / "contents.txt"
            listing = report.read_text()
            self.assertEqual(listing, ctw.list_contents(index, image, public_key=self.public))
            self.assertIn(f"ARM{arch}   Version 11", listing)
            self.assertIn("Books", listing)
            self.assertNotIn("OpenXCloud", listing)
            self.assertIn("\nNeoGeo ", listing)
            rows = [line for line in listing.splitlines() if "NeoGeo" in line and ".ctw" in line]
            self.assertGreaterEqual(len(rows), 2)
            for row in rows:
                self.assertIn("Box64", row)
                block, filename, _ = row.split(maxsplit=2)
                with image.open("rb") as stream:
                    stream.seek(int(block) * BLOCK)
                    data = stream.read(BLOCK)
                self.assertIn(b"n" * 1024, data)
                self.assertEqual(filename, digest(data).hex() + ".ctw")
            part = directory / filename
            self.assertIn(rows[-1], ctw.list_contents(part, image, public_key=self.public))
            ctw.publish_apps(image, directory, arch, 12, **self.keys)
            self.assertIn("Version 12", report.read_text())
            report.write_text("keep this unrelated file")
            with self.assertRaisesRegex(ValueError, "Unexpected file"):
                ctw.publish_apps(image, directory, arch, 13, **self.keys)
            self.assertEqual(report.read_text(), "keep this unrelated file")

    def test_listing_rejects_unrelated_images_and_blocks(self):
        index = self.apps(b"the apps image", 7)
        part = self.part(b"the apps image")
        part.write_bytes(PREFIX.pack(b"DMBLK003", 64, 7) + b"the apps image")
        with self.assertRaisesRegex(ValueError, "target or version"):
            ctw.list_contents(part, self.image, public_key=self.public)
        part.write_bytes(PREFIX.pack(b"DMBLK003", 32, 7) + b"wrong payload")
        with self.assertRaisesRegex(ValueError, "filename"):
            ctw.list_contents(part, self.image, public_key=self.public)
        self.image.write_bytes(b"different")
        with self.assertRaisesRegex(ValueError, "does not match"):
            ctw.list_contents(index, self.image, public_key=self.public)

    def test_local_ctw_generation_is_independent_of_the_prior_package(self):
        self.directory = self.root / "build/package/arm/update"
        data = b"shared"
        self.apps(data, 10)
        with self.part(data).open("rb") as prior:
            self.apps(data, 11)
            self.assertFalse(os.path.samestat(os.fstat(prior.fileno()), self.part(data).stat()))
            self.assertEqual(self.part(data).read_bytes(), prior.read())
        self.assertEqual(list((self.root / "build/stage/publish").iterdir()), [])
        self.assertEqual(set(self.directory.parent.iterdir()), {self.directory})

    def test_signed_apps_reuse_unique_blocks_omit_zeros_and_drop_obsolete_parts(self):
        a = b"1" * BLOCK
        original = a + bytes(BLOCK) + a + b"end"
        manifest = self.apps(original, 10, arch=64)
        self.verify(manifest, 1, 64, 0, 10, original)
        self.assertEqual(set(self.directory.iterdir()), {manifest, self.part(a), self.part(b"end")})
        inode = self.part(a).stat().st_ino
        after = a + b"tail" + bytes(24)
        self.apps(after, 11, arch=64)
        self.verify(manifest, 1, 64, 0, 11, after)
        self.assertEqual(self.part(a).stat().st_ino, inode)
        self.assertEqual(self.part(a).read_bytes(), PREFIX.pack(b"DMBLK003", 64, 10) + a)
        self.assertEqual(self.part(after[BLOCK:]).read_bytes(),
                         PREFIX.pack(b"DMBLK003", 64, 11) + after[BLOCK:])
        self.assertFalse(self.part(b"end").exists())
        self.apps(bytes(BLOCK + 1), 12, arch=64)
        self.assertEqual(list(self.directory.iterdir()), [manifest])

    def test_delta_matches_offsets_with_duplicate_moved_blocks_and_checks_sources(self):
        a, b = b"a" * BLOCK, b"b" * BLOCK
        previous = self.root / "previous.ctw"
        shutil.copyfile(self.apps(a + b + bytes(BLOCK), 10), previous)
        current = self.apps(a + a + bytes(BLOCK) + b"change", 11)
        output = self.root / "delta"
        index = ctw.export_delta(self.directory, previous, output, public_key=self.public)
        self.assertEqual(index.read_bytes(), current.read_bytes())
        self.assertEqual(set(output.iterdir()),
                         {index, output / self.part(a).name, output / self.part(b"change").name})
        self.part(b"change").write_bytes(PREFIX.pack(b"DMBLK003", 32, 10) + b"broken")
        with self.assertRaisesRegex(ValueError, "corrupt"):
            ctw.export_delta(self.directory, previous, self.root / "broken", public_key=self.public)
        self.assertFalse((self.root / "broken").exists())
        self.apps(a + a + bytes(BLOCK) + b"change", 11)
        self.assertEqual(self.part(b"change").read_bytes(), PREFIX.pack(b"DMBLK003", 32, 11) + b"change")
        previous.write_bytes(previous.read_bytes()[:-64] + bytes(64))
        with self.assertRaisesRegex(ValueError, "signature"):
            ctw.export_delta(self.directory, previous, self.root / "broken", public_key=self.public)

    def test_delta_for_usb_without_hardlinks_and_wrong_versions(self):
        previous = self.root / "previous.ctw"
        shutil.copyfile(self.apps(b"before", 20), previous)
        output = self.root / "usb/update"
        output.mkdir(parents=True)
        with self.assertRaisesRegex(ValueError, "newer"):
            ctw.export_delta(self.directory, previous, output, public_key=self.public)
        current = self.apps(b"after", 21)
        with patch.object(ctw.os, "link", side_effect=OSError("cross-device link")):
            index = ctw.export_delta(self.directory, previous, output, public_key=self.public)
        self.assertEqual(index.read_bytes(), current.read_bytes())
        part = self.part(b"after")
        self.assertEqual((output / part.name).read_bytes(), part.read_bytes())
        self.assertFalse((output / part.name).samefile(part))

    def test_signing_key_version_architecture_and_failure_are_checked_before_publication(self):
        path = self.apps(b"good", 101)
        before = path.read_bytes()
        for version, arch in ((0, 32), (1 << 64, 32), (100, 32), (101, 32), (102, 64), (102, 16)):
            with self.subTest(version=version, arch=arch), self.assertRaises(ValueError):
                self.apps(b"other", version, arch)
        with self.assertRaisesRegex(ValueError, "signature"):
            ctw.publish_boot(self.image, self.boot, 32, "j36-ultra", 99, key=self.key)
        self.assertFalse(self.boot.exists())
        with patch.object(ctw, "_swap", side_effect=OSError("interrupted")), self.assertRaises(OSError):
            self.apps(b"interrupted", 103)
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(set(self.directory.iterdir()), {path, self.part(b"good")})
        self.assertFalse(list(self.root.rglob(".ctw-*")))
        (self.directory / "notes").write_bytes(b"retain this")
        with self.assertRaisesRegex(ValueError, "Unexpected file"):
            self.apps(b"unrelated", 104)
        self.assertEqual((self.directory / "notes").read_bytes(), b"retain this")

    def test_key_precedence(self):
        with patch.dict(os.environ, {"DIAMOND_UPDATE_KEY": str(self.key), "J36_UPDATE_KEY": "legacy"}):
            self.assertEqual(ctw.signing_key(), self.key)
            del os.environ["DIAMOND_UPDATE_KEY"]
            self.assertEqual(ctw.signing_key(), Path("legacy"))
            del os.environ["J36_UPDATE_KEY"]
            self.assertEqual(ctw.signing_key(), ctw.DEFAULT_KEY)


if __name__ == "__main__":
    unittest.main()
