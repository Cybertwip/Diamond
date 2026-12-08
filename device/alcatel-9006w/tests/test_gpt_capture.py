# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Measured-GPT and read-only command tests; no hardware or downloaded firmware."""
import contextlib
import copy
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid
import xml.etree.ElementTree as ET
import zlib

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import gpt


def load_script(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


capture_script = load_script("capture_gpt", "capture-device.py")
xml_script = load_script("gpt_rawprogram", "generate-gpt-rawprogram.py")
SECTOR = 512
DISK_SECTORS = 4096
ENTRY_COUNT = 256  # Array + header + MBR deliberately needs more than 64 sectors.
ARRAY_SECTORS = ENTRY_COUNT * 128 // SECTOR
BACKUP_START = DISK_SECTORS - ARRAY_SECTORS - 1
DISK_GUID = uuid.UUID("bf90bcae-c19a-4c57-997b-55335e294e80")
BOOT_START, BOOT_COUNT = 128, 64


def boot_image():
    header = bytearray(2048)
    header[:8] = b"ANDROID!"
    struct.pack_into("<10I", header, 8, 64, 0x80008000, 16, 0x81000000,
                     0, 0, 0x80000100, 2048, 0, 0)
    kernel = bytearray(64)
    struct.pack_into("<III", kernel, 36, 0x016f2818, 0x80008000, 0x80008040)
    return bytes(header) + bytes(kernel).ljust(2048, b"\0") + b"test ramdisk".ljust(2048, b"\0")


def partition(name, start, count, identity):
    entry = bytearray(128)
    entry[:16] = uuid.UUID("ebd0a0a2-b9e5-4433-87c0-68b6b72699c7").bytes_le
    entry[16:32] = uuid.UUID(int=identity).bytes_le
    struct.pack_into("<3Q", entry, 32, start, start + count - 1, 0)
    entry[56:128] = name.encode("utf-16-le").ljust(72, b"\0")
    return entry


def default_entries():
    return [partition("boot", BOOT_START, BOOT_COUNT, 1),
            partition("recovery", BOOT_START + BOOT_COUNT, BOOT_COUNT, 2)]


def header(entries, current, alternate, default_array_start, **changes):
    values = {"first": 128, "last": BACKUP_START - 1, "guid": DISK_GUID,
              "count": ENTRY_COUNT, "entry_size": 128, "revision": 0x10000,
              "size": 92, "array_start": default_array_start}
    values.update(changes)
    data = bytearray(SECTOR)
    data[:8] = b"EFI PART"
    struct.pack_into("<4I4Q", data, 8, values["revision"], values["size"], 0, 0,
                     current, alternate, values["first"], values["last"])
    data[56:72] = values["guid"].bytes_le
    struct.pack_into("<Q3I", data, 72, values["array_start"], values["count"],
                     values["entry_size"], zlib.crc32(entries) & 0xffffffff)
    struct.pack_into("<I", data, 16, zlib.crc32(data[:values["size"]]) & 0xffffffff)
    return bytes(data)


def disk_fixture(entries=None, primary_changes=None, backup_changes=None):
    entries = b"".join(default_entries() if entries is None else entries).ljust(ENTRY_COUNT * 128, b"\0")
    disk = bytearray(DISK_SECTORS * SECTOR)
    disk[510:512] = b"\x55\xaa"
    disk[450] = 0xee
    struct.pack_into("<II", disk, 454, 1, DISK_SECTORS - 1)
    disk[SECTOR:2 * SECTOR] = header(entries, 1, DISK_SECTORS - 1, 2, **(primary_changes or {}))
    disk[2 * SECTOR:(2 + ARRAY_SECTORS) * SECTOR] = entries
    disk[BACKUP_START * SECTOR:(DISK_SECTORS - 1) * SECTOR] = entries
    disk[-SECTOR:] = header(entries, DISK_SECTORS - 1, 1, BACKUP_START, **(backup_changes or {}))
    disk[BOOT_START * SECTOR:(BOOT_START + BOOT_COUNT) * SECTOR] = boot_image().ljust(BOOT_COUNT * SECTOR, b"\0")
    return bytes(disk)


def primary_dump(disk):
    return disk[:(2 + ARRAY_SECTORS) * SECTOR]


class GPTParserTests(unittest.TestCase):
    def test_complete_256_entry_gpt_pair(self):
        disk = disk_fixture()
        primary = gpt.parse_table(primary_dump(disk))
        backup = gpt.parse_table(disk[BACKUP_START * SECTOR:], base_lba=BACKUP_START,
                                 header_lba=DISK_SECTORS - 1)
        gpt.validate_pair(primary, backup)
        self.assertEqual(primary.header["array_sectors"], 64)
        self.assertEqual(primary.disk_sectors, DISK_SECTORS)
        self.assertEqual(gpt.boot_partition(primary), {"name": "boot", "start_sector": 128, "num_sectors": 64})
        with self.assertRaisesRegex(ValueError, "complete partition array"):
            gpt.parse_table(disk[:64 * SECTOR])

    def test_crc_and_protective_mbr_checks(self):
        for offset, text in ((SECTOR + 40, "header CRC32"), (2 * SECTOR + 17, "array CRC32"), (510, "protective MBR")):
            disk = bytearray(disk_fixture())
            disk[offset] ^= 1
            with self.subTest(offset=offset), self.assertRaisesRegex(ValueError, text):
                gpt.parse_table(primary_dump(disk))

    def test_header_limits_and_reserved_geometry(self):
        for changes, message in (({"count": 0}, "count/size"), ({"count": 16385}, "count/size"),
                                 ({"entry_size": 129}, "count/size"), ({"first": 10}, "overlaps"),
                                 ({"guid": uuid.UUID(int=0)}, "GUID"), ({"first": 200, "last": 100}, "bounds"),
                                 ({"array_start": (1 << 64) - 2}, "range")):
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, message):
                gpt.parse_table(primary_dump(disk_fixture(primary_changes=changes)))

    def test_partition_semantic_checks_even_with_valid_crcs(self):
        cases = [([partition("boot", 128, 64, 1), partition("recovery", 191, 64, 2)], "overlap"),
                 ([partition("boot", 127, 64, 1)], "outside"),
                 ([partition("boot", 128, 64, 1), partition("boot", 192, 64, 2)], "ambiguous"),
                 ([partition("boot", 128, 64, 1), partition("BOOT", 192, 64, 2)], "ambiguous"),
                 ([partition("boot", 128, 64, 1), partition("recovery", 192, 64, 1)], "GUID"),
                 ([partition("boot", 128, 64, 0)], "GUID"),
                 ([partition("", 128, 64, 1)], "name")]
        for entries, text in cases:
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, text):
                gpt.parse_table(primary_dump(disk_fixture(entries=entries)))

    def test_primary_backup_identity_mismatch(self):
        disk = disk_fixture(backup_changes={"guid": uuid.UUID(int=42)})
        primary = gpt.parse_table(primary_dump(disk))
        backup = gpt.parse_table(disk[BACKUP_START * SECTOR:], base_lba=BACKUP_START, header_lba=DISK_SECTORS - 1)
        with self.assertRaisesRegex(ValueError, "disk_guid"):
            gpt.validate_pair(primary, backup)


class CaptureFixture(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.path = Path(self.temporary.name)
        self.flash = self.path / "flash"
        self.flash.write_text("#!/bin/false\n")
        self.flash.chmod(0o755)
        self.programmer = self.path / "programmer.mbn"
        self.programmer.write_bytes(b"unit-test-loader-not-a-real-programmer")
        self.programmer_sha256 = gpt.file_sha256(self.programmer)
        self.output = self.path / "capture"
        self.disk = disk_fixture()
        self.calls = []

    def tearDown(self):
        self.temporary.cleanup()

    def fake_flash(self, command, *, check):
        self.assertTrue(check)
        self.assertEqual(command[:2], [str(self.flash), "_capture-read"])
        self.assertNotIn("flash", command)
        self.assertNotIn("erase", command)
        self.assertNotIn("-reset", command)
        self.calls.append(command)
        value = lambda flag: command[command.index(flag) + 1]
        self.assertEqual(value("--device"), "usb:020:009:0")
        allowed = {"--device", "--start-sector", "--num-sectors", "--output", "--resident", "--direct"}
        self.assertTrue({word for word in command[2:] if word.startswith("-")} <= allowed)
        start, count = int(value("--start-sector")), int(value("--num-sectors"))
        self.assertLessEqual(start + count, DISK_SECTORS)
        with Path(value("--output")).open("xb") as out:
            out.write(self.disk[start * SECTOR:(start + count) * SECTOR])

    def capture(self, **overrides):
        args = {"flash": self.flash, "programmer": self.programmer,
                "device": "usb:020:009:0", "output": self.output, "run": self.fake_flash,
                "expected_programmer_sha256": self.programmer_sha256}
        args.update(overrides)
        with contextlib.redirect_stdout(io.StringIO()):
            return capture_script.capture_device(**args)


class CaptureTests(CaptureFixture):
    def test_read_only_capture_and_manifest_revalidation(self):
        captured = self.capture()
        self.assertEqual(gpt.load_capture(self.output / "capture.json"), captured)
        self.assertEqual(gpt.validate_capture(self.output / "capture.json"), captured)
        self.assertEqual(captured["device_write_operations"], [])
        self.assertEqual(captured["boot"]["partition_size_bytes"], 32768)
        self.assertEqual(captured["boot"]["sha256"], hashlib.sha256(boot_image().ljust(32768, b"\0")).hexdigest())
        self.assertEqual([int(call[call.index("--num-sectors") + 1]) for call in self.calls], [2, 66, 1, 65, 64])
        self.assertNotIn("--resident", self.calls[0])
        for command in self.calls:
            self.assertIn("--direct", command)
            self.assertNotIn("--programmer", command)
        for command in self.calls[1:]:
            self.assertIn("--resident", command)
        self.assertEqual(captured["device"]["read_mode"], "direct")

    def test_explicit_standard_read_framing_is_recorded(self):
        captured = self.capture(read_mode="standard")
        self.assertEqual(captured["device"]["read_mode"], "standard")
        self.assertTrue(all("--direct" not in command for command in self.calls))

    def test_resident_firehose_skips_all_sahara_uploads(self):
        self.capture(already_firehose=True)
        self.assertEqual(len(self.calls), 5)
        for command in self.calls:
            self.assertIn("--resident", command)
            self.assertNotIn("--programmer", command)
            self.assertNotIn("--debug", command)

    def test_direct_read_mode_propagates_through_cli_to_all_five_reads(self):
        original_capture = capture_script.capture_device

        def simulated_capture(*args, **kwargs):
            return original_capture(*args, **kwargs, run=self.fake_flash,
                                    expected_programmer_sha256=self.programmer_sha256)

        argv = ["capture-device.py", "--flash", str(self.flash),
                "--programmer", str(self.programmer), "--device", "usb:020:009:0",
                "--output", str(self.output), "--firehose", "--read-mode", "direct"]
        with patch.object(sys, "argv", argv), patch.object(capture_script, "capture_device", side_effect=simulated_capture), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(capture_script.main(), 0)
        self.assertEqual(len(self.calls), 5)
        for command in self.calls:
            self.assertIn("--direct", command)
            self.assertIn("--resident", command)
            self.assertNotIn("--programmer", command)
            self.assertNotIn("--debug", command)
        captured = gpt.load_capture(self.output / "capture.json")
        self.assertEqual(captured["device_write_operations"], [])
        self.assertEqual(captured["boot"]["partition_size_bytes"], 32768)

    def test_invalid_read_mode_fails_before_reads_or_output_creation(self):
        with self.assertRaisesRegex(ValueError, "read mode must be"):
            self.capture(read_mode="unknown")
        self.assertEqual(self.calls, [])
        self.assertFalse(self.output.exists())

    def test_explicit_device_and_loader_checks_precede_reads(self):
        for device in ("", " ", "auto"):
            with self.subTest(device=device), self.assertRaisesRegex(ValueError, "explicit USB ID"):
                self.capture(device=device)
        with self.assertRaisesRegex(ValueError, "programmer does not match"):
            self.capture(expected_programmer_sha256="00" * 32)
        self.assertEqual(self.calls, [])

    def test_existing_backups_are_never_overwritten(self):
        self.capture()
        original = (self.output / "stock-boot.img").read_bytes()
        with self.assertRaisesRegex(ValueError, "already exists"):
            self.capture()
        self.assertEqual(len(self.calls), 5)
        self.assertEqual((self.output / "stock-boot.img").read_bytes(), original)

    def test_corrupt_backup_fails_before_boot_read(self):
        disk = bytearray(self.disk)
        disk[BACKUP_START * SECTOR + 17] ^= 1
        self.disk = bytes(disk)
        with self.assertRaisesRegex(ValueError, "array CRC32"):
            self.capture()
        self.assertEqual(len(self.calls), 4)
        self.assertFalse((self.output / "stock-boot.img").exists())
        self.assertFalse((self.output / "capture.json").exists())

    def test_mismatched_backup_header_fails_before_array_or_boot_read(self):
        self.disk = disk_fixture(backup_changes={"guid": uuid.UUID(int=99)})
        with self.assertRaisesRegex(ValueError, "disagree on disk_guid"):
            self.capture()
        self.assertEqual(len(self.calls), 3)
        self.assertFalse((self.output / "stock-boot.img").exists())
        self.assertFalse((self.output / "capture.json").exists())

    def test_incomplete_read_never_publishes_capture_manifest(self):
        def incomplete(command, *, check):
            self.fake_flash(command, check=check)
            if len(self.calls) == 2:
                target = Path(command[command.index("--output") + 1])
                target.write_bytes(target.read_bytes()[:-SECTOR])
        with self.assertRaisesRegex(ValueError, "complete read"):
            self.capture(run=incomplete)
        self.assertEqual(len(self.calls), 2)
        self.assertFalse((self.output / "capture.json").exists())
        self.assertTrue((self.output / "gpt_header.bin").exists())

    def test_mutated_capture_metadata_is_rejected(self):
        captured = self.capture()
        for change in (lambda obj: obj.update(disk_guid=str(uuid.UUID(int=88))),
                       lambda obj: obj.update(disk_sectors=4097),
                       lambda obj: obj["partitions"][0].update(start_sector=129),
                       lambda obj: obj["gpt"].update(partition_array_crc32=0),
                       lambda obj: obj["boot"].update(start_sector=129),
                       lambda obj: obj["boot"].update(start_sector=128.0),
                       lambda obj: obj["boot"].update(filename="../stock-boot.img")):
            altered = copy.deepcopy(captured)
            change(altered)
            (self.output / "capture.json").write_text(json.dumps(altered))
            with self.subTest(capture=altered), self.assertRaises(ValueError):
                gpt.load_capture(self.output / "capture.json")

    def test_modified_stock_bytes_are_rejected(self):
        self.capture()
        boot = self.output / "stock-boot.img"
        data = bytearray(boot.read_bytes())
        data[-1] ^= 1
        boot.write_bytes(data)
        with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
            gpt.load_capture(self.output / "capture.json")


class RawprogramTests(CaptureFixture):
    def setUp(self):
        super().setUp()
        self.captured = self.capture()
        self.image = self.path / "boot.img"
        self.image.write_bytes(boot_image())
        self.xml = self.path / "rawprogram0.xml"
        self.capture_path = self.output / "capture.json"

    def make(self, **options):
        return xml_script.make_rawprogram(self.capture_path, self.image, self.xml, **options)

    def write_build_report(self, **changes):
        report = {"sha256": gpt.file_sha256(self.image), "partition_size": 32768,
                  "inputs": {"stock_boot_sha256": self.captured["boot"]["sha256"]}}
        report.update(changes)
        path = self.image.with_suffix(".img.json")
        path.write_text(json.dumps(report))
        return path

    def test_xml_writes_only_selected_boot_extent_from_measured_gpt(self):
        xml, report = self.make()
        children = list(ET.fromstring(xml))
        self.assertEqual(len(children), 1)
        self.assertEqual(children[0].tag, "program")
        self.assertEqual(children[0].attrib, {"SECTOR_SIZE_IN_BYTES": "512", "file_sector_offset": "0",
                         "filename": "boot.img", "label": "boot", "num_partition_sectors": "12",
                         "physical_partition_number": "0", "start_sector": "128", "sparse": "false"})
        self.assertFalse(report["patch_required"])
        self.assertEqual(report["entries"][0]["partition_size_bytes"], 32768)
        self.assertEqual(report["capture_sha256"], gpt.file_sha256(self.capture_path))

    def test_build_provenance_required_for_automatic_path(self):
        with self.assertRaisesRegex(ValueError, "matching boot.img.json"):
            self.make(require_build_provenance=True)
        report = self.write_build_report()
        _, provenance = self.make(require_build_provenance=True)
        self.assertEqual(provenance["build_report_sha256"], gpt.file_sha256(report))

    def test_both_architecture_package_paths_require_build_provenance(self):
        default = self.path / "build/package/arm/alcatel-pixi7/boot.img"
        with patch.object(xml_script, "REPO", self.path), patch.object(xml_script, "DEFAULT_IMAGE", default):
            for arch in ("arm", "arm64"):
                image = self.path / "build/package" / arch / "alcatel-pixi7/boot.img"
                image.parent.mkdir(parents=True)
                image.write_bytes(boot_image())
                with self.subTest(arch=arch), self.assertRaisesRegex(ValueError, "matching boot.img.json"):
                    xml_script.make_rawprogram(self.capture_path, image, image.parent / "rawprogram0.xml")

    def test_build_report_rejects_wrong_device_or_modified_image(self):
        for changes in ({"sha256": "00" * 32}, {"inputs": {"stock_boot_sha256": "00" * 32}},
                        {"partition_size": 16384}, {"inputs": {}}):
            self.write_build_report(**changes)
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.make()

    def test_incompatible_image_or_oversize_is_rejected(self):
        for image, text in ((boot_image().ljust(32769, b"\0"), "exceeds"),
                            (boot_image()[:12] + struct.pack("<I", 0x90008000) + boot_image()[16:], "kernel_address")):
            self.image.write_bytes(image)
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, text):
                self.make()

    def test_output_and_metadata_aliases_preserve_inputs(self):
        original = self.capture_path.read_bytes()
        for alias in (self.capture_path, self.image, self.output / "stock-boot.img"):
            with self.subTest(alias=alias), self.assertRaisesRegex(ValueError, "aliases an input"):
                xml_script.make_rawprogram(self.capture_path, self.image, alias)
        # A metadata symlink must be rejected before writing its sibling XML.
        self.xml.with_suffix(".xml.json").symlink_to(self.capture_path)
        with self.assertRaisesRegex(ValueError, "aliases an input"):
            self.make()
        self.assertEqual(self.capture_path.read_bytes(), original)
        self.assertFalse(self.xml.exists())

    def test_cli_writes_xml_and_hash_report_without_hardware(self):
        result = subprocess.run([sys.executable, str(ROOT / "generate-gpt-rawprogram.py"),
                                 "--capture", str(self.capture_path), "--image", str(self.image),
                                 "--output", str(self.xml)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(ET.parse(self.xml).getroot()[0].get("start_sector"), "128")
        self.assertFalse(json.loads(self.xml.with_suffix(".xml.json").read_text())["patch_required"])
        self.assertEqual(len(self.calls), 5)

    def test_cli_defaults_xml_to_selected_image_directory(self):
        result = subprocess.run([sys.executable, str(ROOT / "generate-gpt-rawprogram.py"),
                                 "--capture", str(self.capture_path), "--image", str(self.image)],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(ET.parse(self.xml).getroot()[0].get("filename"), self.image.name)
        self.assertTrue(self.xml.with_suffix(".xml.json").is_file())
        self.assertEqual(len(self.calls), 5)


if __name__ == "__main__":
    unittest.main()
