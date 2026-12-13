# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Offline J13 FAT16 fixtures and optional local stock-image readback."""

import hashlib
import json
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
with patch.object(sys, "path", [str(ROOT / "device/joinet-j13"), *sys.path]):
    import misc_volume as misc

FACTORY = ROOT / "firmware/joinet-j13/actb.img"
PACKAGE = ROOT / "build/package/arm/joinet-j13"
FAT = 2 * 512
FAT_BYTES = 95 * 512
ROOT_DIR = FAT + 2 * FAT_BYTES
DATA = ROOT_DIR + 512 * 32
CLUSTER = 2048


def sha(data):
    return hashlib.sha256(data).hexdigest()


def entry(name, cluster, size, attr=32):
    row = bytearray(32)
    row[:11] = name
    row[11] = attr
    struct.pack_into("<HI", row, 26, cluster, size)
    return row


def mtools_readback(image, paths):
    # Only adapt a disposable second copy for an independent FAT reader.
    # mtools requires CHS and rejects a BPB with unaddressable tail sectors.
    scratch = image.with_suffix(".readback")
    shutil.copyfile(image, scratch)
    with scratch.open("r+b") as out:
        out.seek(24)
        out.write(struct.pack("<HH", 63, 16))
        out.seek(32)
        out.write(struct.pack("<I", 224 + 4 * (95 * 256 - 2)))
    return {name: sha(subprocess.check_output(["mcopy", "-i", scratch, "::/" + name, "-"]))
            for name in paths}


class MiscTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.stock = self.directory / "source.img"
        self.output = self.directory / "output.img"
        # The actual factory geometry has zero CHS and 808 untracked sectors.
        header = bytearray(512)
        struct.pack_into("<HBHBHHBHHHII", header, 11, 512, 4, 2, 2, 512, 0, 248, 95, 0, 0, 0, 98304)
        header[510:] = b"\x55\xaa"
        table = bytearray(FAT_BYTES)
        struct.pack_into("<9H", table, 0, 0xfff8, 0xffff, 4, 0xffff, 0xffff, 0xffff, 0xffff, 8, 0xffff)
        self.boot = b"boot" * 683
        self.splash = b"splash"
        with self.stock.open("xb") as out:
            out.truncate(48 * 1024 * 1024)
            out.write(header)
            out.seek(FAT)
            out.write(table * 2)
            out.write(entry(b"BOOT    IMG", 2, len(self.boot)))
            out.write(entry(b"BOOT_PICBIN", 3, len(self.splash)))
            out.write(entry(b"CONFIG  XML", 5, 6))
            out.write(entry(b"MODULES    ", 6, 0, 16))
            for i, data in enumerate((
                    self.boot[:CLUSTER], self.splash, self.boot[CLUSTER:], b"config",
                    entry(b"DRIVER  KO ", 7, CLUSTER + 6), b"d" * CLUSTER, b"driver")):
                out.seek(DATA + i * CLUSTER)
                out.write(data)
            out.seek(-4, 2)
            out.write(b"tail")
        self.release = {"images": {}, "stock_boot_sha256": sha(self.boot), "stock_splash_sha256": sha(self.splash)}
        for component, payload in (("diamond", b"new boot" * 2000), ("splash", b"picture" * 243)):
            file, target = misc.package.FILES[component]
            (self.directory / file).write_bytes(payload)
            self.release["images"][component] = dict(
                filename=file, target_path=target, size_bytes=len(payload), sha256=sha(payload))

    def copy(self, component="diamond"):
        misc.misc_copy(self.directory, component, self.release, self.stock, self.output)

    def test_preserves_factory_geometry_and_nested_directory(self):
        original = self.stock.read_bytes()
        self.copy()
        updated = self.output.read_bytes()
        self.assertEqual(len(updated), len(original))
        self.assertEqual(updated[:FAT], original[:FAT])
        self.assertEqual(updated[FAT:FAT + FAT_BYTES], updated[FAT + FAT_BYTES:ROOT_DIR])
        self.assertEqual(updated[ROOT_DIR + 32:DATA], original[ROOT_DIR + 32:DATA])
        self.assertEqual(updated[DATA + CLUSTER:DATA + 2 * CLUSTER], original[DATA + CLUSTER:DATA + 2 * CLUSTER])
        self.assertEqual(updated[DATA + 3 * CLUSTER:DATA + 7 * CLUSTER], original[DATA + 3 * CLUSTER:DATA + 7 * CLUSTER])
        self.assertEqual(updated[-808 * 512:], original[-808 * 512:])
        cluster, size = struct.unpack_from("<HI", updated, ROOT_DIR + 26)
        start = DATA + (cluster - 2) * CLUSTER
        self.assertEqual(updated[start:start + size], (self.directory / "boot.img").read_bytes())
        self.assertEqual(self.stock.read_bytes(), original)
        with self.assertRaisesRegex(ValueError, "new output"):
            self.copy()

    def test_splash_changes_only_its_size_and_own_cluster(self):
        original = self.stock.read_bytes()
        self.copy("splash")
        updated = self.output.read_bytes()
        self.assertEqual(updated[:ROOT_DIR + 60], original[:ROOT_DIR + 60])
        self.assertEqual(updated[ROOT_DIR + 64:DATA + CLUSTER], original[ROOT_DIR + 64:DATA + CLUSTER])
        self.assertEqual(updated[DATA + 2 * CLUSTER:], original[DATA + 2 * CLUSTER:])

    def test_rejects_damaged_mirror(self):
        with self.stock.open("r+b") as out:
            out.seek(FAT + FAT_BYTES + 4)
            out.write(b"\0\0")
        with self.assertRaisesRegex(ValueError, "FAT16 copies"):
            self.copy()
        self.assertFalse(self.output.exists())

    def test_rejects_loop_crosslink_and_untracked_tail(self):
        for bad in (2, 3, FAT_BYTES // 2):
            with self.stock.open("r+b") as out:
                for offset in (FAT, FAT + FAT_BYTES):
                    out.seek(offset + 4)
                    out.write(struct.pack("<H", bad))
            with self.subTest(cluster=bad), self.assertRaisesRegex(ValueError, "cluster chain"):
                self.copy()
            self.assertFalse(self.output.exists())

    def test_rejects_replacement_in_unaddressable_space(self):
        with self.stock.open("r+b") as out:
            for offset in (FAT, FAT + FAT_BYTES):
                out.seek(offset + 18)
                out.write(b"\xf7\xff" * (FAT_BYTES // 2 - 9))
        with self.assertRaisesRegex(ValueError, "free space"):
            self.copy()
        self.assertFalse(self.output.exists())

    def test_rejects_unexpected_hash_and_target(self):
        self.release["stock_splash_sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "hash"):
            self.copy()
        self.release["images"]["diamond"]["target_path"] = "/misc/config.xml"
        with self.assertRaisesRegex(ValueError, "replacement path"):
            self.copy()
        self.assertFalse(self.output.exists())


@unittest.skipUnless(FACTORY.is_file() and (PACKAGE / "release.json").is_file() and shutil.which("mcopy"),
                     "requires local J13 backup, release and mtools")
class LocalFactoryTests(unittest.TestCase):
    def test_firmware_copies_read_back_in_mtools(self):
        # Check the local FAT payloads independently of the host transport
        # selected for this release and the optional, separate apps image.
        release = json.loads((PACKAGE / "release.json").read_text())
        for key in ("stock_boot_sha256", "stock_splash_sha256"):
            self.assertEqual(release[key], misc.package.BOARD["boot"][key])
        digest = misc.package.release_package.sha256
        before = digest(FACTORY)
        with tempfile.TemporaryDirectory() as tmp:
            for component in ("diamond", "splash"):
                self.assertEqual(release["images"][component], misc.package.record(PACKAGE, component))
                image = Path(tmp) / (component + ".img")
                misc.misc_copy(PACKAGE, component, release, FACTORY, image)
                expected = {"boot.img": release["stock_boot_sha256"],
                            "boot_pic.bin": release["stock_splash_sha256"]}
                file, path = misc.package.FILES[component]
                expected[Path(path).name] = digest(PACKAGE / file)
                self.assertEqual(mtools_readback(image, expected), expected)
                self.assertEqual(image.stat().st_size, FACTORY.stat().st_size)
                with FACTORY.open("rb") as source, image.open("rb") as output:
                    self.assertEqual(output.read(1024), source.read(1024))
        self.assertEqual(digest(FACTORY), before)
