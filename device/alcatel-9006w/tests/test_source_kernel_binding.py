# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Bind source-built kernel products to the entire selected stock backup."""
import argparse
import hashlib
import importlib.util
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from test_adaptation import qcdt, stock

spec = importlib.util.spec_from_file_location("source_kernel_binding_builder", ROOT / "build.py")
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)


class SourceKernelBindingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.inputs = self.root / "inputs"
        self.inputs.mkdir()
        self.stage = self.root / "uncreated" / "stage"
        self.backup = self.inputs / "stock-boot.img"
        image = bytearray(stock())
        kernel = bytearray(128)
        struct.pack_into("<III", kernel, 36, 0x016F2818, 0, len(kernel))
        image[2048:2176] = kernel
        self.stock = bytes(image)
        self.backup.write_bytes(self.stock)
        self.backup_before = self.backup.stat()
        self.hash = hashlib.sha256(self.stock).hexdigest()

        self.products_dir = self.root / "products"
        self.products_dir.mkdir()
        self.manifest = self.products_dir / "kernel-build-manifest.json"
        self.manifest.write_text("{}\n")
        self.products = {"kernel": self.products_dir / "zImage",
                         "dt_image": self.products_dir / "dt.img",
                         "config": self.products_dir / "kernel.config",
                         "modules": None}
        self.products["kernel"].write_bytes(kernel)
        self.products["dt_image"].write_bytes(qcdt())
        self.products["config"].write_text("CONFIG_ARM=y\n")
        self.ramdisk = self.inputs / "explicit-initramfs.cpio.gz"
        self.ramdisk.write_bytes(b"synthetic explicit ramdisk")

    def arguments(self, discovered=False):
        return argparse.Namespace(
            input_dir=self.inputs, stage=self.stage,
            kernel_build_manifest=self.manifest, kernel_source=None,
            kernel_image=None, dt_image=None, arch=None,
            ramdisk=self.ramdisk, busybox=None, capture=None,
            stock_boot=None if discovered else self.backup,
            partition_size=32768, kernel_only=False,
            runtime="diagnostic", dashboard=None,
            target_helper=None, with_target_tools=False,
        )

    def assert_no_writes(self):
        self.assertFalse(self.stage.parent.exists())
        self.assertEqual(self.backup.read_bytes(), self.stock)
        after = self.backup.stat()
        self.assertEqual(after.st_ino, self.backup_before.st_ino)
        self.assertEqual(after.st_size, self.backup_before.st_size)
        self.assertEqual(after.st_mtime_ns, self.backup_before.st_mtime_ns)
        self.assertEqual(self.manifest.read_text(), "{}\n")

    def test_matching_stock_binding_accepts_explicit_and_discovered_backup(self):
        for discovered in (False, True):
            with self.subTest(discovered=discovered):
                args = self.arguments(discovered)
                report = {"stock_boot_sha256": self.hash}
                with mock.patch.object(builder, "load_products", return_value=(self.products, report)) as load:
                    content, metadata, capture = builder.prepare_inputs(args)
                load.assert_called_once_with(self.manifest)
                self.assertEqual(content, self.stock)
                self.assertEqual(metadata["kernel_arch"], "arm")
                self.assertIsNone(capture)
                self.assertFalse(args.reuse_stock_kernel)
                self.assertEqual(args.kernel_image, self.products["kernel"])
                self.assertEqual(args.source_config, self.products["config"])
                self.assertEqual(args.stock_boot, self.backup)
                self.assert_no_writes()

    def test_other_backup_with_identical_kernel_and_tree_is_rejected(self):
        # The binding covers the complete stock image, including its ramdisk;
        # matching only its kernel or DT would miss this different backup.
        other = bytearray(self.stock)
        other[4096] ^= 1
        report = {"stock_boot_sha256": hashlib.sha256(other).hexdigest()}
        for discovered in (False, True):
            with self.subTest(discovered=discovered):
                with mock.patch.object(builder, "load_products", return_value=(self.products, report)):
                    with self.assertRaisesRegex(ValueError, "different stock boot"):
                        builder.prepare_inputs(self.arguments(discovered))
                self.assert_no_writes()

    def test_missing_or_empty_stock_binding_is_rejected_before_staging(self):
        for report in ({}, {"stock_boot_sha256": None}, {"stock_boot_sha256": ""}):
            with self.subTest(report=report):
                with mock.patch.object(builder, "load_products", return_value=(self.products, report)):
                    with self.assertRaisesRegex(ValueError, "different stock boot"):
                        builder.prepare_inputs(self.arguments())
                self.assert_no_writes()


if __name__ == "__main__":
    unittest.main()
