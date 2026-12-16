# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
from io import BytesIO
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from apk_starter import diamond_portable as portable


def stub():
    image = bytearray(512)
    image[:2] = b"MZ"
    struct.pack_into("<I", image, 60, 64)
    image[64:68] = b"PE\0\0"
    struct.pack_into("<H", image, 70, 1)
    struct.pack_into("<II", image, 88 + 16, 256, 256)
    return bytes(image)


class PortablePackages(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.package = self.root / "Two-Words.exe"
        self.app = Path("Bundle [portable]/twoWords.exe")
        self.profile = self.root / "private"

    def test_public_exe_without_overlay_is_unchanged(self):
        self.package.write_bytes(stub() + b"not an archive" + portable.MAGIC)
        with patch.object(portable, "_run") as run:
            self.assertEqual(portable.prepare(self.package, self.profile, self.fail), self.package)
            run.assert_not_called()
        self.assertFalse(self.profile.exists())

    def test_never_guess_between_programs_or_unpack_invalid_paths(self):
        def records(*names):
            return "\n\n".join(f"Path = {name}\nSize = 1\nCRC = 12345678" for name in names).encode()
        for entries in [("setup.exe",), (self.app, "other/TWO-WORDS.EXE")]:
            self.assertIsNone(portable.contents(records(*entries), self.package))
        for bad in ("/Root", "../test", "a/../../outside", "dir:s", "a\\b", "x\nName",
                    "dir/./file", str(self.app).upper(), "test/../a"):
            with self.subTest(path=bad), self.assertRaises(ValueError):
                portable.contents(records(self.app, bad), self.package)

    def test_syncs_complete_batches_and_each_files_tail(self):
        data = b"a" * 281
        files = [(Path(name), len(payload), portable.zlib.crc32(payload))
                 for name, payload in (("one", data), ("two", data[:128]))]
        offsets = []
        with patch.object(portable, "WRITE_BATCH", 128), patch.object(
                portable, "_sync_batch", side_effect=lambda target: offsets.append(target.tell())):
            portable._read(BytesIO(data + data[:128]), files, self.root, lambda _: None)
        self.assertEqual(offsets, [128, 256, 281, 128])

    def test_failed_sync_never_publishes_partial_result(self):
        self.package.write_bytes(stub() + portable.MAGIC)
        def run(program, args, consume):
            listing = f"Path = {self.app}\nSize = 1\nCRC = E8B7BE43".encode()
            return consume(BytesIO(listing if args[0] == "l" else b"a"))
        with patch.object(portable, "_run", run), patch.object(
                portable.os, "fsync", side_effect=BrokenPipeError), self.assertRaises(BrokenPipeError):
            portable.prepare(self.package, self.profile, lambda _: None)
        self.assertEqual(list(self.profile.iterdir()), [])

    def test_failed_unpack_never_publishes_partial_result(self):
        self.package.write_bytes(stub() + portable.MAGIC)
        for payload in (b"", b"a", b"aa"):
            def run(program, args, consume):
                if args[0] == "l":
                    return consume(BytesIO(f"Path = {self.app}\nSize = 1\nCRC = 00000000".encode()))
                return consume(BytesIO(payload))
            with patch.object(portable, "_run", run), self.assertRaises(ValueError):
                portable.prepare(self.package, self.profile, lambda _: None)
            self.assertEqual(list(self.profile.iterdir()), [])

    @unittest.skipUnless(shutil.which("7zz"), "7zz required for archive integration")
    def test_real_archive_preserves_companions_and_profile(self):
        content = self.root / self.app.parent
        content.mkdir()
        (self.root / self.app).write_bytes(stub())
        (content / "more.exe").write_bytes(b"another program")
        (content / "lib.dll").write_bytes(b"library")
        (content / "empty").touch()
        subprocess.run(["7zz", "a", "-bd", "package.7z", content.name], cwd=self.root,
                       stdout=subprocess.DEVNULL, check=True)
        self.package.write_bytes(stub() + (self.root / "package.7z").read_bytes())
        progress = []
        with patch.object(portable, "TOOL", shutil.which("7zz")):
            selected = portable.prepare(self.package, self.profile, progress.append)
            self.assertTrue(selected.is_relative_to(self.profile))
            self.assertEqual(selected.read_bytes(), stub())
            self.assertEqual((selected.parent / "lib.dll").read_bytes(), b"library")
            self.assertTrue(progress[-1].endswith("100%"))
            (selected.parent / "my save").write_bytes(b"saved")
            self.assertEqual(selected, portable.prepare(self.package, self.profile, self.fail))
            self.assertEqual((selected.parent / "my save").read_bytes(), b"saved")
