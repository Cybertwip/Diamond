import contextlib
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("adfu_package", ROOT / "device/joinet-j13/adfu-package.py")
package = importlib.util.module_from_spec(spec)
spec.loader.exec_module(package)


def fixture(entries=None, *, directory_size=192, magic=package.MAGIC):
    if entries is None:
        entries = [(b"SYSTEM", b"EXT4", 192, 4), (b"MISC", b"FAT16", 196, 4)]
    header = bytearray(64)
    header[:len(magic)] = magic
    struct.pack_into("<Q", header, 16, directory_size)
    result = bytes(header)
    for name, fs, offset, size in entries:
        result += struct.pack("<16s8sQQ24x", name, fs, offset, size)
    return result + b"abcdefgh"


class PackageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "sample.fw"

    def inspect(self, data=None, **kw):
        self.path.write_bytes(fixture() if data is None else data)
        return package.inspect_package(self.path, **kw)

    def test_inventory(self):
        report = self.inspect()
        self.assertEqual(report["sha256"], hashlib.sha256(fixture()).hexdigest())
        self.assertEqual(report["members"][0]["sha256"], hashlib.sha256(b"abcd").hexdigest())
        self.assertEqual(report["members"][1]["package_offset_bytes"], 196)
        self.assertEqual(report["offset_kind"], "local-container-file-offsets-only")
        for key in ("board_identity_verified", "firmware_signature_verified", "physical_offsets_verified", "recovery_protocol_verified", "flash_enabled"):
            self.assertFalse(report[key])

    def test_matching_hash(self):
        self.assertTrue(self.inspect(expected_sha256=hashlib.sha256(fixture()).hexdigest().upper())["supplied_digest_matched"])

    def test_wrong_hash(self):
        with self.assertRaisesRegex(package.PackageError, "differs"):
            self.inspect(expected_sha256="0" * 64)

    def test_invalid_hash(self):
        with self.assertRaises(package.PackageError): self.inspect(expected_sha256="zz")

    def test_unknown_format(self):
        with self.assertRaisesRegex(package.PackageError, "unrecognized"):
            self.inspect(fixture(magic=b"NOT-ACTIONS"))

    def test_truncated_header(self):
        with self.assertRaises(package.PackageError): self.inspect(b"short")

    def test_bad_directory(self):
        for size in (0, 64, 193, 256, 2**64-1):
            with self.subTest(size=size), self.assertRaises(package.PackageError):
                self.inspect(fixture(directory_size=size))

    def test_invalid_members(self):
        for entry in ((b"SYSTEM", b"EXT4", 190, 4),
                      (b"SYSTEM", b"EXT4", 192, 0),
                      (b"SYSTEM", b"EXT4", 192, 99),
                      (b"SYSTEM", b"EXT4", 2**64-1, 4),
                      (b"../BAD", b"EXT4", 192, 4),
                      (b"SYS\0TEM", b"EXT4", 192, 4)):
            with self.subTest(entry=entry), self.assertRaises(package.PackageError):
                self.inspect(fixture([entry, (b"MISC", b"FAT16", 196, 4)]))

    def test_overlap(self):
        with self.assertRaisesRegex(package.PackageError, "overlapping"):
            self.inspect(fixture([(b"A", b"", 192, 5), (b"B", b"", 196, 4)]))

    def test_duplicate(self):
        with self.assertRaisesRegex(package.PackageError, "duplicate"):
            self.inspect(fixture([(b"A", b"", 192, 4), (b"a", b"", 196, 4)]))

    def test_not_regular(self):
        with self.assertRaisesRegex(package.PackageError, "regular"):
            package.inspect_package(Path(self.temp.name))
        with self.assertRaisesRegex(package.PackageError, "regular"):
            package.inspect_package(Path("/dev/null"))
        fifo = Path(self.temp.name) / "fifo"
        os.mkfifo(fifo)
        with self.assertRaisesRegex(package.PackageError, "regular"):
            package.inspect_package(fifo)

    def test_failure_no_partial_json(self):
        self.path.write_bytes(b"short")
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(package.main([str(self.path)]), 1)
        self.assertEqual(out.getvalue(), "")
        self.assertIn("stopped", err.getvalue())

    def test_launcher_no_usb(self):
        self.path.write_bytes(fixture())
        result = subprocess.run([str(ROOT / "flash"), "joinet-j13", "adfu", "package-info", str(self.path)],
                                capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(json.loads(result.stdout)["flash_enabled"])


if __name__ == "__main__": unittest.main()
