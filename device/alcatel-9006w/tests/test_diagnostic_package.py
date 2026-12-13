# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Recovery package and protected BOOT-tail boundaries, without USB access."""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
from boot_image import build_image, parse_stock
from emmc_bootlog import PROFILE
from test_build import arm_stock, busybox


def load_module(name, filename):
    spec = importlib.util.spec_from_file_location(name, HERE / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


builder = load_module("alcatel_diagnostic_builder", "build-diagnostic.py")
ramdisk = load_module("alcatel_diagnostic_ramdisk", "build-initramfs.py")


class DiagnosticPackageTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.path = Path(self.temporary.name)
        self.stock = arm_stock()
        self.meta = parse_stock(self.stock)
        self.capacity = 32 * 1024 * 1024
        kernel = self.stock[self.meta["page_size"]:self.meta["page_size"] + self.meta["kernel_size"]]
        dt = self.stock[self.meta["dt_offset"]:self.meta["dt_offset"] + self.meta["dt_size"]]
        image, _ = build_image(self.stock, kernel, b"synthetic diagnostic RAM runtime", dt, self.capacity)
        (self.path / "boot.img").write_bytes(image)
        programmer = (HERE / "firehose/prog_firehose.mbn").read_bytes()
        (self.path / "prog_firehose.mbn").write_bytes(programmer)
        self.capture = {"boot": {"partition_size_bytes": self.capacity, "start_sector": 2048, "num_sectors": self.capacity // 512},
                        "device": {"programmer_sha256": builder.PROGRAMMER_SHA256},
                        "disk_guid": "12345678-1234-5678-1234-567812345678", "disk_sectors": 100000,
                        "gpt": {"primary": {"start_sector": 0, "num_sectors": 34, "sha256": "a" * 64},
                                "backup": {"start_sector": 99967, "num_sectors": 33, "sha256": "b" * 64}}}

    def release(self):
        return builder.diagnostic_release(self.path, self.capture, self.stock, self.meta)

    def test_separate_role_has_only_boot_image_and_explicit_provenance(self):
        release = self.release()
        self.assertEqual(release["role"], "diagnostic")
        self.assertEqual(set(release["images"]), {"diagnostic"})
        self.assertEqual(release["images"]["diagnostic"]["partition"], "boot")
        self.assertEqual(release["reserved_boot_tail_bytes"], 2 * 1024 * 1024)
        self.assertEqual(release["kernel"]["origin"], "captured-stock")
        self.assertNotIn("commit", release["kernel"])

    def test_partition_padded_dump_is_never_a_diagnostic_image(self):
        p = self.path / "boot.img"
        p.write_bytes(p.read_bytes().ljust(self.capacity, b"\0"))
        with self.assertRaisesRegex(ValueError, "image prefix"):
            self.release()

    def test_tail_boundary_is_inclusive_and_one_sector_overlap_fails(self):
        size = (self.path / "boot.img").stat().st_size
        self.capture["boot"]["partition_size_bytes"] = size + builder.RESERVED_TAIL_BYTES
        self.capture["boot"]["num_sectors"] = self.capture["boot"]["partition_size_bytes"] // 512
        self.release()
        self.capture["boot"]["partition_size_bytes"] -= 512
        with self.assertRaisesRegex(ValueError, "final 2 MiB"):
            self.release()

    def test_changed_kernel_or_qcdt_is_rejected(self):
        p = self.path / "boot.img"
        original = p.read_bytes()
        meta = parse_stock(original)
        for offset in (meta["page_size"] + 64, meta["dt_offset"] + meta["dt_size"] - 1):
            changed = bytearray(original)
            changed[offset] ^= 1
            p.write_bytes(changed)
            with self.assertRaises(ValueError):
                self.release()

    def test_command_line_vendor_bytes_after_nul_must_be_preserved(self):
        stock = bytearray(self.stock)
        for start, end in ((560, 576), (1616, 1632)):
            stock[start:end] = b"OEM_FIELD_SUFFIX"
        self.stock = bytes(stock)
        self.meta = parse_stock(self.stock)
        kernel = self.stock[self.meta["page_size"]:self.meta["page_size"] + self.meta["kernel_size"]]
        dt = self.stock[self.meta["dt_offset"]:self.meta["dt_offset"] + self.meta["dt_size"]]
        image, _ = build_image(self.stock, kernel, b"synthetic diagnostic RAM runtime", dt, self.capacity)
        p = self.path / "boot.img"
        p.write_bytes(image)
        self.release()
        for start, end in ((560, 576), (1616, 1632)):
            with self.subTest(field=(start, end)):
                normalized = bytearray(image)
                normalized[start:end] = bytes(end - start)
                self.assertEqual(parse_stock(bytes(normalized))["cmdline"], self.meta["cmdline"])
                p.write_bytes(normalized)
                with self.assertRaisesRegex(ValueError, "complete original command line fields"):
                    self.release()

    def test_original_backup_hash_is_required_before_any_build(self):
        (self.path / "stock-boot.img").write_bytes(self.stock)
        capture = {**self.capture, "boot": {**self.capture["boot"], "filename": "stock-boot.img"}}
        with mock.patch.object(builder, "load_capture", return_value=capture):
            with self.assertRaisesRegex(ValueError, "original validated stock"):
                builder.validate_original_capture(self.path / "capture.json")

    def test_arm64_rejected_before_input_or_host_side_effects(self):
        with mock.patch.object(builder, "build") as build, contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as result:
                builder.main(["--architecture", "64"])
        self.assertEqual(result.exception.code, 2)
        build.assert_not_called()

    def test_status_alias_and_recovery_profile_are_packaged(self):
        runtime = self.path / "busybox"
        helper = self.path / "diamond-target"
        runtime.write_bytes(busybox("arm"))
        helper.write_bytes(busybox("arm", b"target-helper test fixture"))
        profile = {**PROFILE, "partition_number": 14, "partition_start_sector": 400480,
                   "partition_uuid": "12345678-1234-5678-1234-567812345678",
                   "disk_guid": "abcdefab-abcd-abcd-abcd-abcdefabcdef", "disk_num_sectors": 15269888,
                   "gpt_prefix_bytes": 5632, "gpt_prefix_sha256": "a" * 64, "image_role": "recovery"}
        config = self.path / "bootlog.json"
        config.write_text(json.dumps(profile))
        entries = {name: (data, mode) for name, data, mode in ramdisk.archive_entries(
            runtime, None, None, helper, bootlog_config=config)}
        self.assertEqual(entries["sbin/diamond-status"], (b"diamond-target", stat.S_IFLNK | 0o777))
        self.assertEqual(json.loads(entries["etc/diamond-bootlog.json"][0]), profile)
        self.assertNotIn("etc/diamond-usb-stack", entries)
        self.assertNotIn("opt/diamond/bin/dashboard", entries)
        with self.assertRaisesRegex(ValueError, "target helper"):
            ramdisk.archive_entries(runtime, None, None, bootlog_config=config)


if __name__ == "__main__":
    unittest.main()
