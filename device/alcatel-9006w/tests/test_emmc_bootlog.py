# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Synthetic fixed console/GPT fixtures only; no hardware or device writes."""
import hashlib
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
import uuid
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import emmc_bootlog as log

ID = "0123456789abcdef0123456789abcdef"
OTHER = "fedcba9876543210fedcba9876543210"
CAPACITY = log.PROFILE["tail_size_bytes"] - 12


def boot_header(command=None):
    data = bytearray(2048)
    data[:8] = b"ANDROID!"
    struct.pack_into("<10I", data, 8, 64, 0x80008000, 64, 0x81000000,
                     0, 0, 0x80000100, 2048, 0, 0)
    command = "console=tty0 diamond.bootlog_id=" + ID if command is None else command
    encoded = command.encode()
    data[64:64 + len(encoded)] = encoded
    return bytes(data)


def zone(payload=b"", *, start=None, length=None, signature=None):
    length = len(payload) if length is None else length
    start = length if start is None else start
    signature = log.PROFILE["zone_signature"] if signature is None else signature
    return struct.pack("<Iii", signature, length, start) + payload.ljust(CAPACITY, b"\0")


def marker(identity=ID):
    return f"[    2.125000] diamond_bootlog: DIAMOND_BOOTLOG_ACTIVE id={identity}\n".encode()


def captured_fixture(directory):
    disk_sectors, boot_start, count = 70000, 128, 65536
    disk_id, part_id = uuid.UUID(int=2), uuid.UUID(int=3)
    array = bytearray(512)
    array[:16] = uuid.UUID("ebd0a0a2-b9e5-4433-87c0-68b6b72699c7").bytes_le
    array[16:32] = part_id.bytes_le
    struct.pack_into("<QQ", array, 32, boot_start, boot_start + count - 1)
    array[56:64] = "boot".encode("utf-16-le")

    def header(current, alternate, array_lba):
        data = bytearray(512)
        data[:8] = b"EFI PART"
        struct.pack_into("<4I4Q", data, 8, 0x10000, 92, 0, 0,
                         current, alternate, boot_start, disk_sectors - 3)
        data[56:72] = disk_id.bytes_le
        struct.pack_into("<Q3I", data, 72, array_lba, 4, 128, zlib.crc32(array))
        struct.pack_into("<I", data, 16, zlib.crc32(data[:92]))
        return bytes(data)

    mbr = bytearray(512)
    mbr[510:512], mbr[450] = b"\x55\xaa", 0xee
    main = bytes(mbr) + header(1, disk_sectors - 1, 2) + array
    backup = bytes(array) + header(disk_sectors - 1, 1, disk_sectors - 2)
    boot = boot_header("") + bytes(log.PROFILE["partition_size_bytes"] - 2048)
    for name, data in (("gpt_main0.bin", main), ("gpt_backup0.bin", backup), ("stock-boot.img", boot)):
        (directory / name).write_bytes(data)
    sha = lambda data: hashlib.sha256(data).hexdigest()
    record = lambda name, data, start: {"filename": name, "sha256": sha(data), "start_sector": start, "num_sectors": len(data) // 512}
    capture = {"schema": "diamond.qualcomm.capture.v1", "source": "qdl-gpt",
               "sector_size": 512, "physical_partition": 0, "device_id": "usb:020:001:0",
               "disk_sectors": disk_sectors, "disk_guid": str(disk_id),
               "gpt": {"primary": record("gpt_main0.bin", main, 0),
                       "backup": record("gpt_backup0.bin", backup, disk_sectors - 2),
                       "primary_header_crc32": struct.unpack_from("<I", main, 512 + 16)[0],
                       "backup_header_crc32": struct.unpack_from("<I", backup, 512 + 16)[0],
                       "partition_array_crc32": zlib.crc32(array)},
               "partitions": [{"name": "boot", "start_sector": boot_start, "num_sectors": count}],
               "boot": {**record("stock-boot.img", boot, boot_start), "partition_size_bytes": len(boot)}}
    path = directory / "capture.json"
    path.write_text(json.dumps(capture))
    return path


class PersistentConsoleTests(unittest.TestCase):
    def test_saved_console_matches_image_but_not_boot_attempt(self):
        payload = marker() + b"drivers initialized\n"
        text, report = log.decode_parts(boot_header(), zone(payload))
        self.assertEqual(text, payload.decode())
        self.assertEqual(report["status"], "decoded")
        self.assertEqual(report["freshness"], "matching-image-unknown-boot-attempt")
        self.assertEqual(report["activation_id"], ID)
        self.assertEqual(report["integrity"], "structure-only-no-checksum")
        self.assertIn("torn", report["integrity_limit"])

    def test_stale_marker_cannot_claim_current_image(self):
        text, report = log.decode_parts(boot_header(), zone(marker(OTHER)))
        self.assertIn(OTHER, text)
        self.assertFalse(report["same_image_id"])
        self.assertEqual(report["freshness"], "different-image-stale-for-installed-image")

    def test_recovery_header_without_id_preserves_prior_marker(self):
        _, report = log.decode_parts(boot_header("console=tty0"), zone(marker(OTHER)))
        self.assertIsNone(report["installed_image_id"])
        self.assertEqual(report["activation_id"], OTHER)
        self.assertEqual(report["freshness"], "saved-image-unbound")

    def test_only_explicit_activation_marker_counts(self):
        for payload in (f"Kernel command line: diamond.bootlog_id={ID}\n".encode(),
                        b"Linux started\n"):
            _, report = log.decode_parts(boot_header(), zone(payload))
            self.assertEqual(report["freshness"], "unknown-no-activation-marker")

    def test_duplicate_or_malformed_markers_are_ambiguous_and_bounded(self):
        for payload in (marker() + marker(), marker() + marker(OTHER),
                        marker() + b"echo DIAMOND_BOOTLOG_ACTIVE id=" + ID.encode() + b"\n"):
            _, report = log.decode_parts(boot_header(), zone(payload))
            self.assertEqual(report["freshness"], "ambiguous-activation-markers")
            self.assertIsNone(report["activation_id"])
        _, report = log.decode_parts(boot_header(), zone(marker() * 50))
        self.assertEqual(report["activation_marker_count"], 50)
        self.assertEqual(len(report["activation_ids"]), 16)
        self.assertTrue(report["activation_ids_truncated"])

    def test_ring_wrap_preserves_chronological_order_and_boundary_cursor(self):
        chronological = marker() + b"x" * (CAPACITY - len(marker()) - 1) + b"\n"
        for start in (0, 123, CAPACITY):
            with self.subTest(start=start):
                stored = chronological[-start:] + chronological[:-start] if 0 < start < CAPACITY else chronological
                text, report = log.decode_parts(boot_header(), zone(stored, start=start))
                self.assertEqual(text, chronological.decode())
                self.assertTrue(report["wrapped"])
                self.assertEqual(report["freshness"], "matching-image-unknown-boot-attempt")

    def test_negative_overflow_and_inconsistent_cursors_never_decode(self):
        for length, start in ((-1, 0), (0, -1), (CAPACITY + 1, 0),
                              (CAPACITY, CAPACITY + 1), (10, 9), (0, 1)):
            with self.subTest(length=length, start=start):
                text, report = log.decode_parts(boot_header(), zone(length=length, start=start))
                self.assertEqual(text, "")
                self.assertEqual(report["status"], "invalid")
                self.assertEqual(report["integrity"], "invalid-or-torn")

    def test_empty_absent_and_truncated_are_distinct(self):
        for data, status in ((zone(), "empty"), (bytes(log.PROFILE["tail_size_bytes"]), "unavailable"),
                             (zone()[:-1], "invalid"), (zone() + b"x", "invalid")):
            text, report = log.decode_parts(boot_header(), data)
            self.assertEqual(text, "")
            self.assertEqual(report["status"], status)
            self.assertFalse(report["same_image_id"])

    def test_unsafe_console_bytes_are_visible_not_terminal_controls(self):
        raw = b"hello\x1b[31m\r\t\x00\x7f\x9b\xff\\\n"
        text, _ = log.decode_parts(boot_header(), zone(raw))
        self.assertEqual(text, "hello\\x1b[31m\\x0d\\x09\\x00\\x7f\\x9b\\xff\\\\\n")
        self.assertTrue(all(char == "\n" or 32 <= ord(char) <= 126 for char in text))

    def test_bad_or_duplicate_image_id_cannot_establish_match(self):
        for command in (f"diamond.bootlog_id={ID} diamond.bootlog_id={ID}",
                        f"diamond.bootlog_id={ID} diamond.bootlog-id={ID}",
                        "diamond.bootlog_id=" + "0" * 32,
                        "diamond.bootlog_id=" + ID.upper(), "diamond.bootlog_id",
                        "diamond.bootlog_id=" + ID[:-1], 'diamond.bootlog_id="' + ID):
            _, report = log.decode_parts(boot_header(command), zone(marker()))
            self.assertEqual(report["header_identity"], "invalid")
            self.assertFalse(report["same_image_id"])

    def test_kernel_double_quotes_and_end_of_parameters(self):
        cases = [(f'diamond.bootlog_id="{ID}"', ID), (f'"diamond.bootlog_id={ID}"', ID),
                 (f'diamond.bootlog-id={ID}', ID),
                 (f'-- diamond.bootlog_id={ID}', None),
                 (f'diamond.bootlog_id={ID} -- diamond.bootlog_id={OTHER}', ID),
                 (f'other="diamond.bootlog_id={ID}"', None),
                 (f'"--" diamond.bootlog_id={ID}', None)]
        for command, expected in cases:
            with self.subTest(command=command):
                actual, _ = log._header_identity(boot_header(command))
                self.assertEqual(actual, expected)

    def test_payload_tail_overlap_invalidates_image_binding(self):
        header = bytearray(boot_header())
        struct.pack_into("<I", header, 8, log.PROFILE["tail_offset_bytes"])
        _, report = log.decode_parts(bytes(header), zone(marker()))
        self.assertEqual(report["header_identity"], "invalid")
        self.assertFalse(report["same_image_id"])

    def test_regular_complete_capture_read_is_immutable_and_links_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "boot-current.img"
            data = boot_header() + bytes(log.PROFILE["tail_offset_bytes"] - 2048) + zone(marker())
            path.write_bytes(data)
            _, report = log.decode_boot_partition(path)
            self.assertEqual(report["status"], "decoded")
            self.assertEqual(path.read_bytes(), data)
            link = path.with_name("link")
            link.symlink_to(path)
            with self.assertRaisesRegex(ValueError, "regular capture"):
                log.decode_boot_partition(link)
            path.write_bytes(data[:-1])
            _, report = log.decode_boot_partition(path)
            self.assertEqual(report["status"], "invalid")

    def test_profile_derives_uuid_from_revalidated_gpt_and_bounds(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            capture = captured_fixture(root)
            original = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in root.iterdir()}
            profile = log.profile_for_capture(capture)
            self.assertEqual(profile["partition_uuid"], str(uuid.UUID(int=3)))
            self.assertEqual(profile["partition_number"], 1)
            self.assertEqual(profile["partition_start_sector"], 128)
            self.assertEqual(profile["gpt_prefix_bytes"], 1536)
            self.assertEqual(profile, log.validate_profile(profile))
            for changes in ({"tail_offset_bytes": 0}, {"partition_start_sector": True},
                            {"partition_uuid": str(uuid.UUID(int=0))}, {"gpt_prefix_bytes": 66048},
                            {"image_role": "other"}, {"raw_path": "/dev/mmcblk0"}):
                with self.subTest(changes=changes), self.assertRaises(ValueError):
                    log.validate_profile({**profile, **changes})
            self.assertEqual(original, {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in root.iterdir()})
            damaged = bytearray((root / "gpt_main0.bin").read_bytes())
            damaged[1024 + 16] ^= 1
            (root / "gpt_main0.bin").write_bytes(damaged)
            with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
                log.profile_for_capture(capture)


if __name__ == "__main__":
    unittest.main()
