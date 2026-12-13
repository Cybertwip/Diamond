# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import struct
import tarfile
import tempfile
import unittest
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("diamond_prepare_sevenzip", REPO / "device/common/prepare-sevenzip.py")
sevenzip = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(sevenzip)


def elf(flags=0x05000400, machine=40, extra=()):
    data = bytearray(128)
    data[:7] = b"\x7fELF\x01\x01\x01"
    struct.pack_into("<HHIIIIIHHHHHH", data, 16, 2, machine, 1, 0x10001, 52, 0, flags, 52, 32,
                     1 + len(extra), 40, 0, 0)
    struct.pack_into("<IIIIIIII", data, 52, 1, 0, 0x10000, 0, len(data), len(data), 5, 4096)
    for i, kind in enumerate(extra):
        struct.pack_into("<IIIIIIII", data, 84 + i * 32, kind, 0, 0, 0, 0, 0, 0, 0)
    return bytes(data)


def add(tar, name, contents):
    member = tarfile.TarInfo(name)
    member.size = len(contents)
    tar.addfile(member, io.BytesIO(contents))


class NativeSevenZipTests(unittest.TestCase):
    def test_requires_hard_float_eabi_exec_and_rejects_dynamic(self):
        sevenzip.validate_static_armhf(elf())
        for data in (elf(extra=(3,)), elf(extra=(2,)), elf(flags=0x05000200),
                     elf(machine=183), elf()[:64], b"script"):
            with self.subTest(data=data[:10]):
                with self.assertRaises(ValueError):
                    sevenzip.validate_static_armhf(data)

    def test_cache_is_shared_and_only_static_member_reaches_both_apps_roots(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            install_cache = root / "cache"
            cache = install_cache / sevenzip.VERSION
            cache.mkdir(parents=True)
            static, license_text = elf(), b"License fixture."
            binary_archive = cache / "fixture-arm.tar.xz"
            source_archive = cache / "fixture-src.tar.xz"
            with tarfile.open(binary_archive, "w:xz") as tar:
                add(tar, "7zz", elf(extra=(3,)))  # unrelated dynamic upstream member
                add(tar, "7zzs", static)
                add(tar, "License.txt", license_text)
            with tarfile.open(source_archive, "w:xz") as tar:
                add(tar, "source.c", b"/* Source fixture. */")
            assets = [(a.name, a.stat().st_size, sevenzip.sha(a)) for a in (binary_archive, source_archive)]
            with mock.patch.multiple(sevenzip, BINARY_ARCHIVE=assets[0], SOURCE_ARCHIVE=assets[1], ASSETS=assets,
                                     BINARY_BYTES=len(static), BINARY_SHA256=hashlib.sha256(static).hexdigest(),
                                     LICENSE_SHA256=hashlib.sha256(license_text).hexdigest()):
                with mock.patch.object(sevenzip.urllib.request, "urlopen", side_effect=AssertionError("cache must not fetch")):
                    destinations = ((root / "j36/system/bin", root / "j36/system/licenses/7zip"),
                                    (root / "pixi/opt/diamond/runtime/usr/bin", root / "pixi/opt/diamond/runtime/opt/diamond/licenses/7zip"))
                    for commands, notices in destinations:
                        receipt = sevenzip.prepare(install_cache, commands, notices)
                        self.assertEqual((commands / "7zz").read_bytes(), static)
                        self.assertEqual((commands / "7zz").stat().st_mode & 0o777, 0o755)
                        self.assertEqual((commands / "7z").readlink(), Path("7zz"))
                        self.assertEqual((notices / "License.txt").read_bytes(), license_text)
                        self.assertEqual((notices / source_archive.name).read_bytes(), source_archive.read_bytes())
                        self.assertEqual(json.loads((notices / "UPSTREAM.json").read_text()), receipt)
                    commands, notices = destinations[0]
                    (commands / "7z").unlink()
                    (commands / "7z").write_text("operator's existing file")
                    with self.assertRaisesRegex(ValueError, "different archive command"):
                        sevenzip.prepare(install_cache, commands, notices)
                    self.assertEqual((commands / "7z").read_text(), "operator's existing file")

    def test_invalid_download_does_not_replace_existing_cache(self):
        with tempfile.TemporaryDirectory() as temp:
            cache = Path(temp)
            target = cache / "artifact.tar.xz"
            target.write_bytes(b"old")
            expected = ("artifact.tar.xz", 4, hashlib.sha256(b"abcd").hexdigest())
            for payload in (b"too many bytes", b"a", b"wxyz"):
                with mock.patch.object(sevenzip.urllib.request, "urlopen", return_value=io.BytesIO(payload)):
                    with self.assertRaises(ValueError):
                        sevenzip.download(cache, expected)
                self.assertEqual(target.read_bytes(), b"old")
                self.assertEqual(list(cache.iterdir()), [target])
            with mock.patch.object(sevenzip.urllib.request, "urlopen", return_value=io.BytesIO(b"abcd")):
                self.assertEqual(sevenzip.download(cache, expected).read_bytes(), b"abcd")

    def test_rejects_cache_symlink_without_downloading(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            protected = cache / "protected"
            protected.write_bytes(b"untouched")
            (cache / "archive").symlink_to(protected)
            with self.assertRaisesRegex(ValueError, "linked"):
                sevenzip.download(cache, ("archive", 1, "0" * 64))
            self.assertEqual(protected.read_bytes(), b"untouched")


if __name__ == "__main__":
    unittest.main()
