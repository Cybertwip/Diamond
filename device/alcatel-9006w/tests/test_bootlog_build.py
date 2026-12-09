# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bootlog_build as binding
import emmc_bootlog


class BootlogBuildTests(unittest.TestCase):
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
        self.args = SimpleNamespace(capture=self.root / "capture.json", bootlog_config=None,
                                    runtime="diamond", kernel_build_report={"emmc_bootlog": {
                                        **self.profile, "enabled": True, "compiled": True,
                                        "backend": "diamond_bootlog"}})

    def test_auto_flags_use_new_image_id_before_init_argument_boundary(self):
        old = "1" * 32
        source = f'console=tty0 label=example diamond.bootlog_id={old} log_buf_len=64K -- initcall_debug=0'
        first, image_id = binding.command_line(source, automatic=True, compiled_logger=True)
        second, next_id = binding.command_line(source, automatic=True, compiled_logger=True)
        self.assertNotEqual(image_id, next_id)
        self.assertNotEqual(first, second)
        self.assertNotIn(old, first)
        self.assertNotIn("log_buf_len=64K", first)
        self.assertIn("label=example", first)
        self.assertIn("printk.time=1", first)
        self.assertIn("log_buf_len=1M", first)
        self.assertTrue(first.endswith(f"diamond.bootlog_id={image_id} -- initcall_debug=0"))
        with self.assertRaisesRegex(ValueError, "unquoted"):
            binding.command_line('label="two words"', automatic=True, compiled_logger=True)

    def test_explicit_and_recovery_command_lines_are_preserved(self):
        for value in ("", "console=tty0", "quiet -- diamond.bootlog_id=" + "2" * 32):
            with self.subTest(value=value):
                self.assertEqual(binding.command_line(value, automatic=False, compiled_logger=True), (value, None))
                self.assertEqual(binding.command_line(value, automatic=True, compiled_logger=False), (value, None))
        value = "quiet diamond.bootlog_id=" + "2" * 32
        self.assertEqual(binding.command_line(value, automatic=False, compiled_logger=True), (value, "2" * 32))

    def test_explicit_ambiguous_or_invalid_id_fails(self):
        for value in ("0" * 32, "AB" * 16, "short", "2" * 32 + " diamond.bootlog_id=" + "3" * 32):
            with self.subTest(value=value), self.assertRaises(ValueError):
                binding.command_line("diamond.bootlog_id=" + value, automatic=False, compiled_logger=True)
        for value in ('diamond.bootlog_id="' + "2" * 32,
                      "diamond.bootlog_id", "diamond.bootlog_id diamond.bootlog_id=" + "2" * 32,
                      "diamond.bootlog-id=" + "2" * 32 + " diamond.bootlog_id=" + "2" * 32):
            with self.subTest(value=value), self.assertRaises(ValueError):
                binding.command_line(value, automatic=False, compiled_logger=True)
        for value in ('diamond.bootlog-id="' + "2" * 32 + '" -- diamond.bootlog_id=bad',
                      'diamond.bootlog_id="' + "2" * 32 + '"',
                      'diamond.bootlog-id=' + "2" * 32,
                      '"diamond.bootlog_id=' + "2" * 32 + '"'):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "unquoted"):
                binding.command_line(value, automatic=False, compiled_logger=True)

    def test_compiled_profile_must_match_validated_capture(self):
        with patch.object(emmc_bootlog, "profile_for_capture", return_value=self.profile):
            result = binding.prepare_config(self.args, self.root, [])
            self.assertEqual(json.loads(self.args.bootlog_config.read_text()), self.profile)
            self.assertTrue(result["compiled_logger"])
            self.args.kernel_build_report["emmc_bootlog"]["partition_start_sector"] += 1
            with self.assertRaisesRegex(ValueError, "does not match"):
                binding.prepare_config(self.args, self.root, [])

    def test_recovery_profile_is_allowed_only_for_captured_diagnostic(self):
        config = self.root / "reader.json"
        config.write_text(json.dumps({**self.profile, "image_role": "recovery"}))
        self.args.bootlog_config = config
        self.args.kernel_build_report = {}
        self.args.runtime = "diagnostic"
        with patch.object(emmc_bootlog, "profile_for_capture", return_value=self.profile):
            result = binding.prepare_config(self.args, self.root, [])
            self.assertFalse(result["compiled_logger"])
            self.assertEqual(result["profile"]["image_role"], "recovery")
            self.args.runtime = "diamond"
            with self.assertRaisesRegex(ValueError, "differs"):
                binding.prepare_config(self.args, self.root, [])

    def test_tail_overlap_is_rejected_and_explicit_no_id_reports_disabled(self):
        bound = {"profile": self.profile, "compiled_logger": True,
                 "reserved_boot_tail_bytes": 2097152, "image_limit_bytes": 31457280}
        report = binding.image_report(bound, 31457280, "4" * 32)
        self.assertTrue(report["kernel_logger_enabled"])
        self.assertFalse(binding.image_report(bound, 4096, None)["kernel_logger_enabled"])
        with self.assertRaisesRegex(ValueError, "overlaps"):
            binding.image_report(bound, 31457281, "4" * 32)


if __name__ == "__main__":
    unittest.main()
