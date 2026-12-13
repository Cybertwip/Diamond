# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
import gzip
import hashlib
from pathlib import Path
import runpy
import struct
import unittest

boot = runpy.run_path(str(Path(__file__).resolve().parents[1] / "device/joinet-j13/build-boot.py"))


class BootImageTests(unittest.TestCase):
    def setUp(self):
        self.kernel = b"ARM32 Image" * 201
        old = b"070701stockTRAILER!!!\0"
        page = bytearray(2048)
        struct.pack_into("<8s10I", page, 0, b"ANDROID!", len(self.kernel), 0x8000,
                         len(old), 0x1000000, 0, 0xf00000, 0x100, 2048, 0, 0)
        page[64:69] = b"board"
        page[576:608] = boot["android_id"](self.kernel, old)
        self.stock = bytes(page) + self.kernel.ljust(4096, b"\0") + old.ljust(2048, b"\0")
        self.new = b"070701" + b"Diamond" * 600 + b"TRAILER!!!\0"
        self.packed = gzip.compress(self.new)
        self.profile = dict(stock_boot_sha256=boot["digest"](self.stock),
                            stock_kernel_sha256=boot["digest"](self.kernel),
                            stock_ramdisk_limit_bytes=16384)
        self.receipt = dict(schema="diamond.j13-initramfs.v1", board="joinet-j13",
                            architecture="arm", stock_boot_sha256=self.profile["stock_boot_sha256"],
                            sha256=boot["digest"](self.packed))

    def repack(self):
        return boot["repack"](self.stock, self.packed, self.receipt, self.profile)

    def test_header_and_kernel_preserved(self):
        result, report = self.repack()
        self.assertEqual(len(result) % 2048, 0)
        self.assertEqual(result[:16], self.stock[:16])
        self.assertEqual(result[20:576], self.stock[20:576])
        self.assertEqual(result[608:6144], self.stock[608:6144])
        self.assertEqual(struct.unpack_from("<I", result, 16)[0], len(self.new))
        self.assertEqual(result[6144:].rstrip(b"\0"), self.new.rstrip(b"\0"))
        expected = hashlib.sha1(self.kernel + struct.pack("<I", len(self.kernel)) +
                                self.new + struct.pack("<II", len(self.new), 0)).digest()
        self.assertEqual(result[576:608], expected + bytes(12))
        self.assertFalse(report["flash_enabled"])
        self.assertFalse(report["bootloader_verified"])
        self.assertEqual(report["sha256"], hashlib.sha256(result).hexdigest())

    def test_reject_mismatched_payloads(self):
        for key in ("architecture", "stock_boot_sha256", "sha256", "board"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                boot["repack"](self.stock, self.packed, {**self.receipt, key: "other"}, self.profile)
        self.stock = self.stock[:-1] + b"X"
        with self.assertRaisesRegex(ValueError, "boot.img differs"):
            self.repack()

    def test_payload_bounds(self):
        self.profile["stock_ramdisk_limit_bytes"] = len(self.new) - 1
        with self.assertRaisesRegex(ValueError, "exceeds"):
            self.repack()
        for data in (self.stock[:-2048], self.stock + b"extra", self.stock[:40], bytes(2048)):
            with self.assertRaises(ValueError):
                boot["unpack"](data)

    def test_transfer_error_with_intact_header(self):
        damaged = bytearray(self.stock)
        damaged[2048 + 99] ^= 1
        with self.assertRaisesRegex(ValueError, "mkbootimg ID"):
            boot["unpack"](damaged)
