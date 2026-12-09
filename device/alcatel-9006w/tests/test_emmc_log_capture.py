# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
import hashlib
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import emmc_bootlog
import emmc_log_capture as capture


class PersistentLogCaptureTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.profile = {**emmc_bootlog.PROFILE, "image_role": "diamond",
                        "partition_number": 23, "partition_start_sector": 400480,
                        "partition_uuid": "12345678-1234-1234-1234-123456789abc",
                        "disk_guid": "22345678-1234-1234-1234-123456789abc",
                        "disk_num_sectors": 15269888, "gpt_prefix_bytes": 5632,
                        "gpt_prefix_sha256": "a" * 64}
        token = "5" * 32
        header = bytearray(2048)
        header[:8] = b"ANDROID!"
        struct.pack_into("<10I", header, 8, 4096, 0x80008000, 4096, 0x82000000, 0, 0, 0x81e00000, 2048, 0, 0)
        cmd = ("console=tty0 diamond.bootlog_id=" + token).encode()
        header[64:64 + len(cmd)] = cmd
        payload = ("[    0.123456] diamond_bootlog: DIAMOND_BOOTLOG_ACTIVE id=" + token + "\ninitcall later\n").encode()
        zone = bytearray(2097152)
        struct.pack_into("<Iii", zone, 0, 0x43474246, len(payload), len(payload))
        zone[12:12 + len(payload)] = payload
        self.boot = self.root / "boot-current.img"
        with self.boot.open("wb") as f:
            f.write(header)
            f.seek(31457280)
            f.write(zone)
        self.original = hashlib.sha256(self.boot.read_bytes()).hexdigest()

    def collect(self):
        with patch.object(capture, "profile_for_capture", return_value=self.profile):
            return capture.add_emmc_log(self.root, self.root / "capture.json")

    def test_complete_local_boot_decode_yields_text_report_and_preserves_input(self):
        report, additions = self.collect()
        self.assertEqual(report["status"], "decoded")
        self.assertEqual(report["freshness"], "matching-image-unknown-boot-attempt")
        self.assertEqual(report["additional_device_reads"], 0)
        self.assertEqual(report["device_write_operations"], [])
        self.assertEqual(set(additions), set(capture.ARCHIVE_NAMES))
        self.assertEqual(json.loads((self.root / "emmc-bootlog.json").read_text()), report)
        self.assertIn("initcall later", (self.root / "emmc-bootlog.txt").read_text())
        self.assertEqual(hashlib.sha256(self.boot.read_bytes()).hexdigest(), self.original)

    def test_conflicting_output_is_preserved_and_failure_stays_in_manifest_summary(self):
        previous = self.root / "emmc-bootlog.json"
        previous.write_text("preserve me")
        report, additions = self.collect()
        self.assertIn("result_publication_error", report)
        self.assertNotIn(previous.name, additions)
        self.assertEqual(previous.read_text(), "preserve me")
        self.assertEqual(hashlib.sha256(self.boot.read_bytes()).hexdigest(), self.original)

    def test_unavailable_profile_keeps_the_storage_evidence(self):
        with patch.object(capture, "profile_for_capture", side_effect=ValueError("unsupported geometry")):
            report, additions = capture.add_emmc_log(self.root, self.root / "capture.json")
        self.assertEqual(report["status"], "unavailable")
        self.assertEqual(set(additions), {"emmc-bootlog.json"})
        self.assertEqual(hashlib.sha256(self.boot.read_bytes()).hexdigest(), self.original)


if __name__ == "__main__":
    unittest.main()
