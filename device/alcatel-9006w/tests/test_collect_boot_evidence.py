# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Real GPT validation with a simulated read-only USB transport; no device writes."""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import uuid
import zipfile

from test_gpt_capture import (BACKUP_START, BOOT_COUNT, BOOT_START, DISK_SECTORS,
                              SECTOR, capture_script, disk_fixture, gpt,
                              load_script, partition)

evidence = load_script("collect_boot_evidence_tested", "collect-boot-evidence.py")
ABOOT_START, ABOOT_COUNT = 320, 16


def descriptor(address=9):
    return {"id": f"usb:020:{address:03d}:0", "vendor_id": 0x05c6, "product_id": 0x9008,
            "bus": 20, "address": address, "interface": 0, "alt_setting": 0,
            "configuration": 1, "in_endpoint": 0x81, "out_endpoint": 1,
            "in_max_packet_size": 512, "out_max_packet_size": 512,
            "serial": "", "port_path": "20-1"}


def evidence_disk(*, splash=None, **changes):
    entries = [partition("boot", BOOT_START, BOOT_COUNT, 1),
               partition("recovery", BOOT_START + BOOT_COUNT, BOOT_COUNT, 2),
               partition("aboot", ABOOT_START, ABOOT_COUNT, 3),
               partition("userdata", 1000, 1000, 4)]
    if splash is not None:
        name, start, count = splash
        entries.append(partition(name, start, count, 5))
    data = bytearray(disk_fixture(entries=entries, **changes))
    start, end = ABOOT_START * SECTOR, (ABOOT_START + ABOOT_COUNT) * SECTOR
    data[start:end] = b"OEM aboot fixture".ljust(end - start, b"\0")
    if splash is not None:
        _, start, count = splash
        start, end = start * SECTOR, (start + count) * SECTOR
        data[start:end] = b"OEM splash fixture".ljust(end - start, b"\0")
    return bytes(data)


class BootEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.repo = Path(self.temporary.name).resolve() / "Diamond"
        self.flash = self.repo / "build/package/tools/flash"
        self.flash.parent.mkdir(parents=True)
        self.flash.write_text("#!/bin/false\n")
        self.flash.chmod(0o755)
        self.programmer = self.repo / "device/alcatel-9006w/firehose/prog_firehose.mbn"
        self.programmer.parent.mkdir(parents=True)
        self.programmer.write_bytes(b"test-only-not-a-programmer")
        self.loader_hash = gpt.file_sha256(self.programmer)
        self.baseline = self.repo / "firmware/alcatel-9006w"
        self.disk = evidence_disk()
        self.make_baseline()
        for name, value in (("REPO", self.repo), ("FLASH", self.flash),
                            ("PROGRAMMER", self.programmer), ("PROGRAMMER_SHA256", self.loader_hash)):
            replacement = patch.object(evidence, name, value)
            replacement.start()
            self.addCleanup(replacement.stop)
        self.reads = []
        self.list_calls = 0
        self.devices = [descriptor()]

    def make_baseline(self):
        def read(command, *, check):
            self.assertTrue(check)
            value = lambda flag: command[command.index(flag) + 1]
            start, count = int(value("--start-sector")), int(value("--num-sectors"))
            Path(value("--output")).write_bytes(self.disk[start * SECTOR:(start + count) * SECTOR])
        with contextlib.redirect_stdout(io.StringIO()):
            capture_script.capture_device(self.flash, self.programmer, "usb:020:009:0", self.baseline,
                                          run=read, expected_programmer_sha256=self.loader_hash)

    def fake_flash(self, command, **kwargs):
        self.assertTrue(kwargs["check"])
        self.assertEqual(command[0], str(self.flash))
        if command[1] == "_capture-list":
            self.assertEqual(command, [str(self.flash), "_capture-list", "--json"])
            self.list_calls += 1
            return SimpleNamespace(stdout=json.dumps(self.devices))
        self.assertEqual(command[1], "_capture-read")
        allowed = {"--device", "--start-sector", "--num-sectors", "--output", "--direct", "--resident"}
        self.assertTrue({arg for arg in command[2:] if arg.startswith("-")} <= allowed)
        self.assertNotIn("--programmer", command)
        self.assertNotIn("--reset", command)
        self.assertNotIn("--reboot", command)
        self.assertNotIn("erase", command)
        self.assertNotIn("program", command)
        value = lambda flag: command[command.index(flag) + 1]
        self.reads.append(command)
        start, count = int(value("--start-sector")), int(value("--num-sectors"))
        self.assertGreater(count, 0)
        self.assertLessEqual(start + count, DISK_SECTORS)
        with Path(value("--output")).open("xb") as output:
            output.write(self.disk[start * SECTOR:(start + count) * SECTOR])
        return SimpleNamespace(returncode=0)

    def collect(self, **options):
        with contextlib.redirect_stdout(io.StringIO()):
            return evidence.collect_boot_evidence(self.baseline, run=options.pop("run", self.fake_flash), **options)

    def use_splash_fixture(self, *, name="splash", start=537, count=32):
        self.disk = evidence_disk(splash=(name, start, count))
        self.baseline = self.repo / "firmware" / f"splash-capture-{name}-{start}"
        self.make_baseline()

    @property
    def diagnostics(self):
        return self.repo / "build/stage/diagnostics/alcatel-pixi7"

    def assert_failed_before_partitions(self):
        self.assertEqual(len(self.reads), 2)
        output, = self.diagnostics.iterdir()
        self.assertTrue((output / "incomplete.json").is_file())
        for name in ("aboot.bin", "boot-current.img", "splash.bin", "stock-boot.img", "evidence.json", "evidence.zip"):
            self.assertFalse((output / name).exists(), name)

    def test_complete_collection_uses_only_named_reads_and_preserves_baseline(self):
        protected = [*self.baseline.iterdir(), self.programmer, self.flash]
        before = {path: gpt.file_sha256(path) for path in protected}
        archive = self.collect()
        summary = json.loads((archive.parent / "evidence.json").read_text())
        self.assertEqual(summary["status"], "complete")
        self.assertEqual(summary["device_write_operations"], [])
        self.assertFalse(summary["device_reset_requested"])
        self.assertTrue(summary["boot_current_has_android_magic"])
        self.assertTrue(summary["live_gpt_matches_validated_baseline"])
        self.assertEqual(summary["programmer_sha256"], self.loader_hash)
        self.assertEqual(summary["sector_size"], 512)
        self.assertEqual(summary["physical_partition"], 0)
        ranges = [(int(c[c.index("--start-sector") + 1]), int(c[c.index("--num-sectors") + 1])) for c in self.reads]
        self.assertEqual(ranges, [(0, 66), (BACKUP_START, 65), (ABOOT_START, ABOOT_COUNT), (BOOT_START, BOOT_COUNT)])
        self.assertNotIn("--resident", self.reads[0])
        self.assertTrue(all("--resident" in c and "--direct" in c for c in self.reads[1:]))
        self.assertTrue(all(c[c.index("--device") + 1] == "usb:020:009:0" for c in self.reads))
        self.assertEqual(self.list_calls, 5)
        self.assertEqual(before, {path: gpt.file_sha256(path) for path in protected})
        with zipfile.ZipFile(archive) as bundle:
            self.assertEqual(set(bundle.namelist()), {*evidence.EVIDENCE_FILES, "evidence.json", "emmc-bootlog.json"})
            self.assertEqual(summary["emmc_bootlog"]["additional_device_reads"], 0)
            self.assertIsNone(bundle.testzip())
            self.assertEqual(bundle.read("boot-current.img"), self.disk[BOOT_START * SECTOR:(BOOT_START + BOOT_COUNT) * SECTOR])
        self.assertFalse((archive.parent / "stock-boot.img").exists())

    def test_repeated_collections_have_unique_directories_and_preserve_prior_archive(self):
        first = self.collect()
        digest = gpt.file_sha256(first)
        second = self.collect()
        self.assertNotEqual(first.parent, second.parent)
        self.assertEqual(gpt.file_sha256(first), digest)

    def test_include_splash_uses_measured_extent_and_archives_verified_bytes(self):
        self.use_splash_fixture(start=537, count=32)
        before = {path: gpt.file_sha256(path) for path in self.baseline.iterdir()}
        archive = self.collect(include_splash=True)
        summary = json.loads((archive.parent / "evidence.json").read_text())
        self.assertEqual(len(self.reads), 5)
        command = self.reads[-1]
        self.assertEqual(command[command.index("--start-sector") + 1], "537")
        self.assertEqual(command[command.index("--num-sectors") + 1], "32")
        self.assertIn("--resident", command)
        self.assertIn("--direct", command)
        self.assertEqual(self.list_calls, 6)
        self.assertEqual(summary["device_write_operations"], [])
        self.assertFalse(summary["device_reset_requested"])
        self.assertEqual(summary["splash"], {
            "partition_name": "splash", "filename": "splash.bin", "read_only": True})
        record = summary["files"]["splash.bin"]
        self.assertEqual(record["start_sector"], 537)
        self.assertEqual(record["num_sectors"], 32)
        self.assertEqual(record["size_bytes"], 32 * SECTOR)
        self.assertEqual(record["sha256"], gpt.file_sha256(archive.parent / "splash.bin"))
        with zipfile.ZipFile(archive) as bundle:
            self.assertEqual(set(bundle.namelist()), {*evidence.EVIDENCE_FILES,
                                                     "splash.bin", "evidence.json", "emmc-bootlog.json"})
            self.assertEqual(bundle.read("splash.bin"), self.disk[537 * SECTOR:569 * SECTOR])
            self.assertIsNone(bundle.testzip())
        self.assertEqual(before, {path: gpt.file_sha256(path) for path in before})

    def test_default_skips_present_splash_partition_without_changing_manifest(self):
        self.use_splash_fixture(start=712)
        archive = self.collect()
        summary = json.loads((archive.parent / "evidence.json").read_text())
        self.assertEqual(len(self.reads), 4)
        self.assertEqual(self.list_calls, 5)
        self.assertNotIn("splash", summary)
        self.assertNotIn("splash.bin", summary["files"])
        self.assertFalse((archive.parent / "splash.bin").exists())
        with zipfile.ZipFile(archive) as bundle:
            self.assertNotIn("splash.bin", bundle.namelist())

    def test_splash_and_optional_kernel_log_share_one_archive(self):
        self.use_splash_fixture()
        archive = self.collect(include_splash=True, kernel_log=True)
        summary = json.loads((archive.parent / "evidence.json").read_text())
        self.assertIn("kernel_log", summary)
        self.assertIn("splash.bin", summary["files"])
        self.assertEqual(len(self.reads), 5)
        with zipfile.ZipFile(archive) as bundle:
            self.assertTrue({"splash.bin", "kernel-log-result.json", "emmc-bootlog.json"}
                            <= set(bundle.namelist()))
            self.assertIsNone(bundle.testzip())

    def test_missing_splash_stops_before_partition_reads(self):
        with self.assertRaisesRegex(ValueError, "exactly one partition named splash"):
            self.collect(include_splash=True)
        self.assert_failed_before_partitions()

    def test_splash_requires_exact_partition_name(self):
        self.use_splash_fixture(name="SPLASH")
        with self.assertRaisesRegex(ValueError, "exactly one partition named splash"):
            self.collect(include_splash=True)
        self.assert_failed_before_partitions()

    def test_splash_size_cap_is_checked_before_partition_reads(self):
        self.use_splash_fixture()
        with patch.object(evidence, "MAX_SPLASH_BYTES", 4096), \
                self.assertRaisesRegex(ValueError, "splash partition exceeds"):
            self.collect(include_splash=True)
        self.assert_failed_before_partitions()

    def test_splash_read_failure_retains_evidence_without_publishing_archive(self):
        self.use_splash_fixture()
        def fail(command, **kwargs):
            if command[1] == "_capture-read" and len(self.reads) == 4:
                output = Path(command[command.index("--output") + 1])
                Path(str(output) + ".partial").write_bytes(b"partial splash")
                raise subprocess.CalledProcessError(1, command)
            return self.fake_flash(command, **kwargs)
        with self.assertRaisesRegex(ValueError, "incomplete evidence retained"):
            self.collect(include_splash=True, run=fail)
        output, = self.diagnostics.iterdir()
        self.assertEqual((output / "splash.bin.partial").read_bytes(), b"partial splash")
        self.assertTrue((output / "boot-current.img").is_file())
        self.assertFalse((output / "evidence.zip").exists())
        self.assertEqual(json.loads((output / "incomplete.json").read_text())["stage"], "splash read")

    def test_identity_is_rechecked_before_optional_splash_read(self):
        self.use_splash_fixture()
        def changed(command, **kwargs):
            if command[1] == "_capture-list" and len(self.reads) == 4:
                self.devices[0]["serial"] = "different-device"
            return self.fake_flash(command, **kwargs)
        with self.assertRaisesRegex(ValueError, "identity changed"):
            self.collect(include_splash=True, run=changed)
        self.assertEqual(len(self.reads), 4)
        self.assertFalse(any(self.diagnostics.rglob("splash.bin")))
        self.assertFalse(any(self.diagnostics.rglob("evidence.zip")))

    def test_short_splash_read_is_not_published(self):
        self.use_splash_fixture()
        def short(command, **kwargs):
            result = self.fake_flash(command, **kwargs)
            if command[1] == "_capture-read" and len(self.reads) == 5:
                output = Path(command[command.index("--output") + 1])
                output.write_bytes(output.read_bytes()[:-SECTOR])
            return result
        with self.assertRaisesRegex(ValueError, "incomplete diagnostic read"):
            self.collect(include_splash=True, run=short)
        self.assertFalse(any(self.diagnostics.rglob("evidence.zip")))

    def test_splash_bytes_are_rehashed_before_archive_publication(self):
        self.use_splash_fixture()
        archive_builder = evidence.make_archive
        def changed(output, records, extra_files=()):
            path = output / "splash.bin"
            data = bytearray(path.read_bytes())
            data[0] ^= 1
            path.write_bytes(data)
            return archive_builder(output, records, extra_files)
        with patch.object(evidence, "make_archive", side_effect=changed), \
                self.assertRaisesRegex(ValueError, "evidence changed before archive creation: splash.bin"):
            self.collect(include_splash=True)
        self.assertFalse(any(self.diagnostics.rglob("evidence.zip")))

    def test_corrupt_live_gpt_crc_stops_before_partition_reads(self):
        data = bytearray(self.disk)
        data[2 * SECTOR + 17] ^= 1
        self.disk = bytes(data)
        with self.assertRaisesRegex(ValueError, "CRC32"):
            self.collect()
        self.assert_failed_before_partitions()

    def test_valid_but_different_live_gpt_identity_stops_before_partition_reads(self):
        self.disk = evidence_disk(primary_changes={"guid": uuid.UUID(int=99)},
                                  backup_changes={"guid": uuid.UUID(int=99)})
        with self.assertRaisesRegex(ValueError, "differs from the validated baseline"):
            self.collect()
        self.assert_failed_before_partitions()

    def test_full_copy_hash_is_checked_even_when_gpt_crcs_and_geometry_match(self):
        data = bytearray(self.disk)
        data[400] ^= 1  # Protective MBR boot-code bytes, outside GPT CRC coverage.
        self.disk = bytes(data)
        with self.assertRaisesRegex(ValueError, "SHA-256 differs"):
            self.collect()
        self.assert_failed_before_partitions()

    def test_mismatched_backup_pair_is_rejected(self):
        self.disk = evidence_disk(backup_changes={"guid": uuid.UUID(int=77)})
        with self.assertRaisesRegex(ValueError, "disagree on disk_guid"):
            self.collect()
        self.assert_failed_before_partitions()

    def test_ambiguous_or_absent_device_never_opens_storage(self):
        for devices, message in (([], "no matching"), ([descriptor(), descriptor(10)], "multiple")):
            self.devices = devices
            with self.subTest(devices=devices), self.assertRaisesRegex(ValueError, message):
                self.collect()
        self.assertEqual(self.reads, [])
        self.assertFalse(self.diagnostics.exists())

    def test_explicit_device_is_pinned_even_with_another_device_connected(self):
        self.devices = [descriptor(), descriptor(10)]
        self.collect(device="usb:020:010:0")
        self.assertTrue(all(c[c.index("--device") + 1] == "usb:020:010:0" for c in self.reads))

    def test_device_identity_change_or_reenumeration_does_not_retarget(self):
        def changed(command, **kwargs):
            if self.reads and command[1] == "_capture-list":
                self.devices[0]["serial"] = "different"
            return self.fake_flash(command, **kwargs)
        with self.assertRaisesRegex(ValueError, "identity changed"):
            self.collect(run=changed)
        self.assertEqual(len(self.reads), 1)
        self.assertFalse(any(self.diagnostics.rglob("evidence.zip")))

    def test_removed_device_does_not_select_another(self):
        def changed(command, **kwargs):
            if self.reads and command[1] == "_capture-list":
                self.devices = [descriptor(10)]
            return self.fake_flash(command, **kwargs)
        with self.assertRaisesRegex(ValueError, "no matching"):
            self.collect(run=changed)
        self.assertEqual(len(self.reads), 1)

    def test_access_error_is_reported_without_programmer_upload(self):
        self.devices[0]["access_error"] = "permission denied"
        with self.assertRaisesRegex(ValueError, "inaccessible"):
            self.collect()
        self.assertEqual(self.reads, [])

    def test_partial_transport_failure_preserves_files_without_publishing_archive(self):
        def fail(command, **kwargs):
            if command[1] == "_capture-read" and len(self.reads) == 2:
                output = Path(command[command.index("--output") + 1])
                Path(str(output) + ".partial").write_bytes(b"partial aboot")
                raise subprocess.CalledProcessError(1, command)
            return self.fake_flash(command, **kwargs)
        with self.assertRaisesRegex(ValueError, "incomplete evidence retained"):
            self.collect(run=fail)
        output, = self.diagnostics.iterdir()
        self.assertEqual((output / "aboot.bin.partial").read_bytes(), b"partial aboot")
        self.assertTrue((output / "gpt_main0.bin").is_file())
        self.assertFalse((output / "boot-current.img").exists())
        self.assertFalse((output / "evidence.json").exists())
        self.assertFalse((output / "evidence.zip").exists())
        self.assertEqual(json.loads((output / "incomplete.json").read_text())["stage"], "aboot read")

    def test_short_successful_transport_read_is_not_complete_evidence(self):
        def short(command, **kwargs):
            result = self.fake_flash(command, **kwargs)
            if command[1] == "_capture-read" and len(self.reads) == 4:
                output = Path(command[command.index("--output") + 1])
                output.write_bytes(output.read_bytes()[:-SECTOR])
            return result
        with self.assertRaisesRegex(ValueError, "incomplete diagnostic read"):
            self.collect(run=short)
        self.assertFalse(any(self.diagnostics.rglob("evidence.zip")))

    def test_invalid_current_boot_is_retained_as_evidence_not_relabelled_stock(self):
        data = bytearray(self.disk)
        data[BOOT_START * SECTOR:BOOT_START * SECTOR + 8] = b"BROKEN!!"
        self.disk = bytes(data)
        archive = self.collect()
        summary = json.loads((archive.parent / "evidence.json").read_text())
        self.assertFalse(summary["boot_current_has_android_magic"])
        self.assertEqual((self.baseline / "stock-boot.img").read_bytes()[:8], b"ANDROID!")

    def test_aboot_bound_is_checked_before_any_partition_read(self):
        with patch.object(evidence, "MAX_ABOOT_BYTES", 4096), self.assertRaisesRegex(ValueError, "aboot partition"):
            self.collect()
        self.assert_failed_before_partitions()

    def test_invalid_baseline_or_programmer_fails_before_usb_listing(self):
        with patch.object(evidence, "PROGRAMMER_SHA256", "00" * 32), self.assertRaisesRegex(ValueError, "programmer does not match"):
            self.collect()
        stock = self.baseline / "stock-boot.img"
        stock.write_bytes(stock.read_bytes()[:-1] + b"x")
        with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
            self.collect()
        self.assertEqual(self.list_calls, 0)
        self.assertEqual(self.reads, [])

    def test_output_directory_cannot_overlap_baseline_programmer_or_flash(self):
        with patch.object(evidence, "REPO", self.baseline), self.assertRaisesRegex(ValueError, "overlaps the baseline"):
            self.collect()
        for name in ("PROGRAMMER", "FLASH"):
            original = getattr(evidence, name)
            self.diagnostics.mkdir(parents=True, exist_ok=True)
            protected = self.diagnostics / original.name
            protected.write_bytes(original.read_bytes())
            protected.chmod(0o755)
            with self.subTest(name=name), patch.object(evidence, name, protected), self.assertRaisesRegex(ValueError, "overlaps an input"):
                self.collect()
        self.assertEqual(self.list_calls, 0)

    def test_transport_output_link_cannot_be_archived_as_evidence(self):
        original = gpt.file_sha256(self.baseline / "stock-boot.img")
        def link(command, **kwargs):
            if command[1] == "_capture-read":
                output = Path(command[command.index("--output") + 1])
                os.link(self.baseline / "stock-boot.img", output)
                return SimpleNamespace(returncode=0)
            return self.fake_flash(command, **kwargs)
        with self.assertRaisesRegex(ValueError, "aliases a protected input"):
            self.collect(run=link)
        self.assertEqual(gpt.file_sha256(self.baseline / "stock-boot.img"), original)
        self.assertFalse(any(self.diagnostics.rglob("evidence.zip")))

    def test_cli_defaults_to_environment_and_exposes_no_raw_flash_options(self):
        with patch.dict(os.environ, {"ALCATEL_INPUT_DIR": str(self.baseline)}), \
                patch("sys.argv", ["collect-boot-evidence.py"]), \
                patch.object(evidence, "collect_boot_evidence") as collect:
            self.assertEqual(evidence.main(), 0)
            collect.assert_called_once_with(self.baseline, None)
        for flag in ("--programmer", "--flash", "--resident", "--reboot", "--start-sector", "--output"):
            with self.subTest(flag=flag), patch("sys.argv", ["collect-boot-evidence.py", flag]), \
                    contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
                evidence.main()
            self.assertEqual(error.exception.code, 2)

    def test_cli_forwards_splash_option_with_existing_optional_log(self):
        with patch("sys.argv", ["collect-boot-evidence.py", "--input-dir", str(self.baseline),
                                "--include-splash", "--kernel-log", "--device", "usb:020:009:0"]), \
                patch.object(evidence, "collect_boot_evidence") as collect:
            self.assertEqual(evidence.main(), 0)
            collect.assert_called_once_with(self.baseline, "usb:020:009:0",
                                            kernel_log=True, include_splash=True)


if __name__ == "__main__":
    unittest.main()
