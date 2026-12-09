# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Optional fixed printk collection with real archive/GPT validation and no USB."""
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

import test_collect_boot_evidence as storage_tests
from test_gpt_capture import BOOT_START, SECTOR
from test_printk_log import FINGERPRINT, Snapshot
from boot_image import parse_stock
import kernel_log_capture as capture
import printk_log

evidence = storage_tests.evidence
gpt = storage_tests.gpt


class KernelLogCaptureTests(unittest.TestCase):
    def setUp(self):
        # Reuse the established GPT/disk transport fixture without inheriting
        # and rerunning its unrelated storage test methods.
        self.storage = storage_tests.BootEvidenceTests()
        self.storage.setUp()
        self.addCleanup(self.storage.doCleanups)
        self.snapshot = Snapshot()
        self.snapshot.add(0, b"synthetic Linux boot log")
        self.native_calls = []
        self.native = self.successful_native
        current = self.storage.disk[BOOT_START * SECTOR:]
        header = parse_stock(current)
        start = header["page_size"]
        self.synthetic_zimage_sha256 = hashlib.sha256(
            current[start:start + header["kernel_size"]]).hexdigest()
        # Only identity digests are substituted to make the synthetic kernel
        # and code fixture eligible. The production profile's fixed ranges,
        # sizes, pointers, record layout and actual decoder remain unchanged.
        for module, name, value in (
                (capture, "EXPECTED_ZIMAGE_SHA256", self.synthetic_zimage_sha256),
                (printk_log, "EXPECTED_ZIMAGE_SHA256", self.synthetic_zimage_sha256),
                (printk_log, "_FINGERPRINT_SHA256", hashlib.sha256(FINGERPRINT).hexdigest())):
            replacement = patch.object(module, name, value)
            replacement.start()
            self.addCleanup(replacement.stop)

    def write_snapshot(self, directory, files=None):
        directory.mkdir()
        for name, data in (self.snapshot.files() if files is None else files).items():
            with (directory / name).open("xb") as output:
                output.write(data)

    def successful_native(self, command, directory):
        self.write_snapshot(directory)
        return SimpleNamespace(stdout="fixed diagnostic snapshot complete\n", returncode=0)

    def runner(self, command, **kwargs):
        if command[1] != "_capture-pixi7-log":
            return self.storage.fake_flash(command, **kwargs)
        self.assertEqual(command[:4], [str(self.storage.flash), "_capture-pixi7-log",
                                       "--device", "usb:020:009:0"])
        self.assertEqual(command[4], "--output")
        self.assertEqual(len(command), 6)
        self.assertEqual(kwargs, {"check": True, "capture_output": True,
                                  "text": True, "timeout": 300})
        directory = Path(command[5])
        self.assertEqual(directory.name, "kernel-log")
        self.assertEqual(directory.parent.parent, self.storage.diagnostics)
        self.assertFalse(directory.exists())
        self.assertFalse(directory.is_symlink())
        self.native_calls.append(command)
        return self.native(command, directory)

    def collect(self, *, enabled=True, runner=None):
        return self.storage.collect(kernel_log=enabled, run=runner or self.runner)

    def manifest(self, archive):
        with zipfile.ZipFile(archive) as bundle:
            self.assertIsNone(bundle.testzip())
            report = json.loads(bundle.read("evidence.json"))
            self.assertEqual(report["status"], "complete")
            self.assertEqual(report["device_write_operations"], [])
            self.assertFalse(report["device_reset_requested"])
            self.assertTrue(set(evidence.EVIDENCE_FILES) <= set(bundle.namelist()))
            for name, record in report["files"].items():
                data = bundle.read(name)
                self.assertEqual(len(data), record["size_bytes"], name)
                self.assertEqual(hashlib.sha256(data).hexdigest(), record["sha256"], name)
            return report, set(bundle.namelist())

    def test_normal_collection_does_not_invoke_optional_reader(self):
        with patch.object(capture, "add_kernel_log", side_effect=AssertionError("unexpected optional reader")):
            archive = self.collect(enabled=False)
        report, names = self.manifest(archive)
        self.assertEqual(report["schema"], "diamond.alcatel.boot-evidence.v3")
        self.assertNotIn("kernel_log", report)
        self.assertEqual(names, {*evidence.EVIDENCE_FILES, "evidence.json", "emmc-bootlog.json"})
        self.assertEqual(self.native_calls, [])
        self.assertEqual(self.storage.list_calls, 5)

    def test_exact_installed_kernel_hash_gate_precedes_any_native_read(self):
        known_hash = printk_log.PROFILE["image"]["zimage_sha256"]
        self.assertNotEqual(known_hash, self.synthetic_zimage_sha256)
        with patch.object(capture, "EXPECTED_ZIMAGE_SHA256", known_hash):
            archive = self.collect()
        report, names = self.manifest(archive)
        log = report["kernel_log"]
        self.assertEqual(log["status"], "unsupported-kernel")
        self.assertEqual(log["expected_zimage_sha256"], known_hash)
        self.assertEqual(log["installed_zimage_sha256"], self.synthetic_zimage_sha256)
        self.assertEqual(names, {*evidence.EVIDENCE_FILES, "evidence.json", "emmc-bootlog.json", "kernel-log-result.json"})
        self.assertEqual(self.native_calls, [])
        self.assertEqual(self.storage.list_calls, 5)

    def test_invalid_installed_boot_still_produces_storage_archive_without_ram_read(self):
        disk = bytearray(self.storage.disk)
        disk[BOOT_START * SECTOR:BOOT_START * SECTOR + 8] = b"BROKEN!!"
        self.storage.disk = bytes(disk)
        archive = self.collect()
        report, _ = self.manifest(archive)
        self.assertFalse(report["boot_current_has_android_magic"])
        self.assertEqual(report["kernel_log"]["status"], "unavailable")
        self.assertEqual(report["kernel_log"]["stage"], "installed kernel identity")
        self.assertEqual(self.native_calls, [])

    def test_device_identity_is_checked_again_before_optional_read(self):
        def changed(command, **kwargs):
            if command[1] == "_capture-list" and len(self.storage.reads) == 4:
                self.storage.devices[0]["serial"] = "different-device"
            return self.runner(command, **kwargs)
        archive = self.collect(runner=changed)
        report, _ = self.manifest(archive)
        self.assertEqual(report["kernel_log"]["status"], "unavailable")
        self.assertEqual(report["kernel_log"]["stage"], "device identity")
        self.assertIn("identity changed", report["kernel_log"]["reason"])
        self.assertEqual(self.native_calls, [])
        self.assertEqual(len(self.storage.reads), 4)

    def test_preexisting_snapshot_is_preserved_without_reuse_or_native_read(self):
        existing = []
        def collision(command, **kwargs):
            if command[1] == "_capture-list" and len(self.storage.reads) == 4:
                last_read = self.storage.reads[-1]
                output = Path(last_read[last_read.index("--output") + 1]).parent
                directory = output / "kernel-log"
                self.write_snapshot(directory)
                existing.append(directory)
            return self.runner(command, **kwargs)
        archive = self.collect(runner=collision)
        report, names = self.manifest(archive)
        self.assertEqual(report["kernel_log"]["status"], "unavailable")
        self.assertIn("existing kernel-log output was preserved", report["kernel_log"]["reason"])
        self.assertEqual(self.native_calls, [])
        self.assertFalse(any(name.startswith("kernel-log/") for name in names))
        self.assertNotIn("kernel-log.txt", names)
        for name, raw in self.snapshot.files().items():
            self.assertEqual((existing[0] / name).read_bytes(), raw)

    def test_fixed_profile_snapshot_and_decoded_log_share_one_validated_archive(self):
        protected = [*self.storage.baseline.iterdir(), self.storage.flash, self.storage.programmer]
        hashes = {path: gpt.file_sha256(path) for path in protected}
        archive = self.collect()
        report, names = self.manifest(archive)
        self.assertEqual(report["schema"], "diamond.alcatel.boot-evidence.v3")
        self.assertEqual(report["kernel_log"]["status"], "decoded")
        self.assertEqual(report["kernel_log"]["decoded"]["finalized_records"], 1)
        self.assertEqual(sum(capture.SNAPSHOT_FILES.values()), 541276)
        self.assertEqual(names, {*evidence.EVIDENCE_FILES, "evidence.json", "emmc-bootlog.json", *capture.ARCHIVE_NAMES})
        self.assertEqual(len(self.native_calls), 1)
        self.assertEqual(self.storage.list_calls, 6)
        self.assertEqual(hashes, {path: gpt.file_sha256(path) for path in protected})
        with zipfile.ZipFile(archive) as bundle:
            self.assertIn("synthetic Linux boot log", bundle.read("kernel-log.txt").decode())
            for name, raw in self.snapshot.files().items():
                self.assertEqual(bundle.read("kernel-log/" + name), raw)
            self.assertEqual(json.loads(bundle.read("kernel-log-result.json")), report["kernel_log"])
        self.assertEqual(list(archive.parent.glob("*.zip")), [archive])

    def test_valid_empty_ring_is_not_reported_as_a_recovered_boot_log(self):
        self.snapshot = Snapshot()
        archive = self.collect()
        report, _ = self.manifest(archive)
        self.assertEqual(report["kernel_log"]["status"], "no-finalized-records")
        self.assertEqual(report["kernel_log"]["decoded"]["finalized_records"], 0)
        self.assertIn("does not prove", report["kernel_log"]["limit"])
        with zipfile.ZipFile(archive) as bundle:
            self.assertEqual(bundle.read("kernel-log.txt"), b"")

    def test_optional_transport_failure_preserves_completed_and_partial_gate_files(self):
        files = {"fingerprint.bin": FINGERPRINT, "prb.bin": b"\x01\x02"}
        def failed(command, directory):
            self.write_snapshot(directory, files)
            raise subprocess.CalledProcessError(1, command, output="reader stopped",
                                                stderr="x" * 9000)
        self.native = failed
        archive = self.collect()
        report, names = self.manifest(archive)
        self.assertEqual(report["kernel_log"]["status"], "unavailable")
        self.assertEqual(report["kernel_log"]["stage"], "fixed native diagnostic reads")
        self.assertEqual(len(report["kernel_log"]["transport_stderr"]), 8192)
        self.assertNotIn("kernel-log.txt", names)
        self.assertTrue(report["files"]["kernel-log/fingerprint.bin"]["complete_length"])
        self.assertFalse(report["files"]["kernel-log/prb.bin"]["complete_length"])
        with zipfile.ZipFile(archive) as bundle:
            for name, raw in files.items():
                self.assertEqual(bundle.read("kernel-log/" + name), raw)

    def test_optional_reader_timeout_without_output_keeps_storage_archive(self):
        def timeout(command, directory):
            raise subprocess.TimeoutExpired(command, 300, stderr=b"no response\xff")
        self.native = timeout
        archive = self.collect()
        report, names = self.manifest(archive)
        self.assertEqual(report["kernel_log"]["status"], "unavailable")
        self.assertIn("no response", report["kernel_log"]["transport_stderr"])
        self.assertEqual(names, {*evidence.EVIDENCE_FILES, "evidence.json", "emmc-bootlog.json", "kernel-log-result.json"})

    def test_decoder_failure_keeps_bounded_raw_files_and_normal_storage(self):
        files = self.snapshot.files()
        files["ring-after.bin"] = b"\0" * capture.SNAPSHOT_FILES["ring-after.bin"]
        def unstable(command, directory):
            self.write_snapshot(directory, files)
            return SimpleNamespace(stdout="", returncode=0)
        self.native = unstable
        archive = self.collect()
        report, names = self.manifest(archive)
        self.assertEqual(report["kernel_log"]["status"], "unavailable")
        self.assertIn("unstable printk metadata", report["kernel_log"]["reason"])
        self.assertNotIn("kernel-log.txt", names)
        self.assertTrue({"kernel-log/" + name for name in capture.SNAPSHOT_FILES} <= names)

    def test_unsafe_optional_members_are_excluded_without_discarding_storage(self):
        original = gpt.file_sha256(self.storage.programmer)
        for kind in ("extra", "oversize", "member-symlink", "member-directory", "directory-symlink"):
            with self.subTest(kind=kind):
                def malformed(command, directory):
                    if kind == "directory-symlink":
                        directory.symlink_to(self.storage.baseline, target_is_directory=True)
                    else:
                        directory.mkdir()
                        (directory / "fingerprint.bin").write_bytes(FINGERPRINT)
                        if kind == "extra":
                            (directory / "unrequested.bin").write_bytes(b"not a profiled range")
                        elif kind == "oversize":
                            (directory / "prb.bin").write_bytes(b"\0" * 5)
                        elif kind == "member-symlink":
                            (directory / "prb.bin").symlink_to(self.storage.programmer)
                        else:
                            (directory / "prb.bin").mkdir()
                    return SimpleNamespace(stdout="", returncode=0)
                self.native = malformed
                archive = self.collect()
                report, names = self.manifest(archive)
                self.assertEqual(report["kernel_log"]["status"], "unavailable")
                self.assertTrue(report["kernel_log"]["raw_outputs_excluded"])
                self.assertFalse(any(name.startswith("kernel-log/") for name in names))
                self.assertNotIn("kernel-log.txt", names)
                self.assertTrue((archive.parent / "kernel-log").exists())
                self.assertEqual(gpt.file_sha256(self.storage.programmer), original)

    def test_analysis_output_conflicts_are_preserved_and_not_archived_as_new_analysis(self):
        def conflicting(command, directory):
            self.write_snapshot(directory)
            (directory.parent / "kernel-log.txt").symlink_to(self.storage.programmer)
            return SimpleNamespace(stdout="", returncode=0)
        self.native = conflicting
        original = gpt.file_sha256(self.storage.programmer)
        archive = self.collect()
        report, names = self.manifest(archive)
        self.assertEqual(report["kernel_log"]["status"], "unavailable")
        self.assertNotIn("kernel-log.txt", names)
        self.assertTrue((archive.parent / "kernel-log.txt").is_symlink())
        self.assertEqual(gpt.file_sha256(self.storage.programmer), original)

    def test_result_publication_conflict_is_recorded_in_main_manifest(self):
        previous = b"existing result must remain unchanged\n"
        def conflicting(command, directory):
            self.write_snapshot(directory)
            (directory.parent / "kernel-log-result.json").write_bytes(previous)
            return SimpleNamespace(stdout="", returncode=0)
        self.native = conflicting
        archive = self.collect()
        report, names = self.manifest(archive)
        self.assertEqual(report["kernel_log"]["status"], "decoded")
        self.assertIn("result_file_error", report["kernel_log"])
        self.assertNotIn("kernel-log-result.json", names)
        self.assertEqual((archive.parent / "kernel-log-result.json").read_bytes(), previous)
        self.assertIn("kernel-log.txt", names)

    def test_formatted_text_limit_cannot_suppress_normal_storage_archive(self):
        with patch.object(capture, "decode_snapshot", return_value=("x" * (2 * 1024 * 1024 + 1),
                                                                   {"status": "decoded"})):
            archive = self.collect()
        report, names = self.manifest(archive)
        self.assertEqual(report["kernel_log"]["status"], "unavailable")
        self.assertIn("formatted diagnostic log exceeds", report["kernel_log"]["reason"])
        self.assertNotIn("kernel-log.txt", names)

    def test_protected_input_change_during_optional_read_remains_fatal(self):
        def mutated(command, directory):
            self.write_snapshot(directory)
            path = self.storage.baseline / "stock-boot.img"
            data = path.read_bytes()
            path.write_bytes(data[:-1] + b"x")
            return SimpleNamespace(stdout="", returncode=0)
        self.native = mutated
        with self.assertRaisesRegex(ValueError, "protected input changed"):
            self.collect()
        self.assertFalse(any(self.storage.diagnostics.rglob("evidence.zip")))
        self.assertTrue(any(self.storage.diagnostics.rglob("incomplete.json")))

    def test_optional_file_hash_is_revalidated_before_archiving(self):
        make_archive = evidence.make_archive
        def changed(output, records, extra_files=()):
            path = output / "kernel-log.txt"
            path.write_bytes(path.read_bytes() + b"changed")
            return make_archive(output, records, extra_files)
        with patch.object(evidence, "make_archive", side_effect=changed), \
                self.assertRaisesRegex(ValueError, "evidence changed before archive creation: kernel-log.txt"):
            self.collect()
        self.assertFalse(any(self.storage.diagnostics.rglob("evidence.zip")))

    def test_repeated_optional_collection_uses_new_directories_and_preserves_previous_zip(self):
        first = self.collect()
        original = gpt.file_sha256(first)
        second = self.collect()
        self.assertNotEqual(first.parent, second.parent)
        self.assertEqual(gpt.file_sha256(first), original)
        self.manifest(first)
        self.manifest(second)

    def test_cli_exposes_only_the_optional_evidence_request_not_arbitrary_memory(self):
        with patch.dict(os.environ, {"ALCATEL_INPUT_DIR": str(self.storage.baseline)}), \
                patch("sys.argv", ["collect-boot-evidence.py", "--kernel-log"]), \
                patch.object(evidence, "collect_boot_evidence") as collect:
            self.assertEqual(evidence.main(), 0)
            collect.assert_called_once_with(self.storage.baseline, None, kernel_log=True)
        for flag in ("--address", "--length", "--profile", "--memory", "--output", "--reboot"):
            with self.subTest(flag=flag), patch("sys.argv", ["collect-boot-evidence.py", flag]), \
                    contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
                evidence.main()
            self.assertEqual(error.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
