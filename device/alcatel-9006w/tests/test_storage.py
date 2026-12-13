# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Existing-userdata preservation, using GPT/filesystem fixtures only."""
import copy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

BOARD = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BOARD))
sys.path.insert(0, str(BOARD / "tests"))
import storage_profile
from test_gpt_capture import CaptureFixture, default_entries, disk_fixture, partition


class StorageProfileTests(CaptureFixture):
    def setUp(self):
        super().setUp()
        self.disk = disk_fixture(entries=default_entries() + [partition("userdata", 512, 2048, 3)])

    def profile(self):
        self.capture()
        return storage_profile.profile_for_capture(self.output / "capture.json")

    def test_profile_revalidates_real_measured_capture_and_only_emits_fixed_geometry(self):
        profile = self.profile()
        self.assertFalse(profile["format"])
        self.assertEqual((profile["start_sector"], profile["num_sectors"]), (512, 2048))
        rendered = storage_profile.render_profile(profile)
        self.assertIn("DISK_SECTORS=4096\nSTART=512\nSECTORS=2048\nGPT_SECTORS=66\n", rendered)
        self.assertEqual(len(rendered.splitlines()), 5)
        gpt_path = self.output / "gpt_main0.bin"
        data = bytearray(gpt_path.read_bytes()); data[2000] ^= 1; gpt_path.write_bytes(data)
        with self.assertRaises(ValueError):
            storage_profile.profile_for_capture(self.output / "capture.json")

    def test_renderer_refuses_wrong_policy_types_and_out_of_disk_ranges(self):
        profile = self.profile()
        for key, value in (("format", True), ("board", "j36-ultra"), ("directory", "../Android"),
                           ("fallback", "format"), ("disk_sectors", True), ("start_sector", 0),
                           ("start_sector", 65), ("num_sectors", 4096), ("gpt_prefix_sectors", 1),
                           ("gpt_prefix_sectors", 131073), ("gpt_prefix_sha256", None),
                           ("gpt_prefix_sha256", "g" * 64)):
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                storage_profile.render_profile({**profile, key: value})

    def test_missing_userdata_does_not_generate_an_inferred_partition(self):
        self.disk = disk_fixture()
        self.capture()
        with self.assertRaisesRegex(ValueError, "one measured userdata"):
            storage_profile.profile_for_capture(self.output / "capture.json")


class StorageRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="diamond-storage-")
        # Match the fixture's canonical root when macOS aliases /var to
        # /private/var. Leave symlinks created below it untouched.
        self.root = Path(self.temporary.name).resolve()
        for name in ("sys/class/block/mmcblk0", "sys/class/block/mmcblk0p27", "dev", "proc/self",
                     "proc/device-tree", "run", "userdata/Android/data", "backups", "outside"):
            (self.root / name).mkdir(parents=True, exist_ok=True)
        self.original = self.root / "userdata/Android/data/keep.txt"
        self.original.write_text("Original Android user data must stay intact.")
        (self.root / "outside/keep.txt").write_text("Outside data must stay intact.")
        self.gpt = b"captured-GPT-prefix".ljust(66 * 512, b"\0")
        (self.root / "dev/mmcblk0").write_bytes(self.gpt)
        (self.root / "dev/mmcblk0p27").write_bytes(b"ordinary fixture file; never a real device")
        self.write("sys/class/block/mmcblk0/removable", "0\n")
        self.write("sys/class/block/mmcblk0/size", "4096\n")
        self.write("sys/class/block/mmcblk0p27/uevent", "PARTNAME=userdata\n")
        self.write("sys/class/block/mmcblk0p27/start", "512\n")
        self.write("sys/class/block/mmcblk0p27/size", "2048\n")
        self.write("sys/class/block/mmcblk0p27/dev", "179:27\n")
        (self.root / "proc/device-tree/compatible").write_bytes(b"alcatel,9006w\0qcom,msm8916\0")
        self.write("proc/self/mountinfo", "")
        self.write("config.json", "{}")
        self.profile = self.root / "storage-profile.conf"
        self.profile.write_text(f"DISK_SECTORS=4096\nSTART=512\nSECTORS=2048\nGPT_SECTORS=66\nGPT_SHA256={hashlib.sha256(self.gpt).hexdigest()}\n")
        self.busybox = self.root / "fake-busybox"
        self.busybox.write_text(f"#!{sys.executable}\n" + (BOARD / "tests/storage_busybox_fixture.py").read_text().split("\n", 1)[1])
        self.busybox.chmod(0o755)
        self.env = {**os.environ, "STORAGE_FIXTURE": str(self.root), "DIAMOND_BUSYBOX": str(self.busybox),
                    "DIAMOND_SYS_ROOT": str(self.root / "sys"), "DIAMOND_DEV_ROOT": str(self.root / "dev"),
                    "DIAMOND_PROC_ROOT": str(self.root / "proc"), "DIAMOND_RUN_ROOT": str(self.root / "run"),
                    "DIAMOND_STORAGE_PROFILE": str(self.profile)}

    def tearDown(self):
        self.temporary.cleanup()

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def configure(self, **values):
        (self.root / "config.json").write_text(json.dumps(values))

    def run_storage(self, command="start"):
        return subprocess.run(["sh", str(BOARD / "runtime/diamond-storage.sh"), command], env=self.env,
                              capture_output=True, text=True, timeout=15)

    def calls(self):
        path = self.root / "calls.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def status(self):
        return json.loads((self.root / "run/diamond-data/status.json").read_text())

    def marker(self):
        return (self.root / "run/diamond-storage-kind").read_text().strip()

    def make_owned_diamond(self):
        base = self.root / "userdata/Diamond"
        for name in ("native", "apps", "media", "system"):
            (base / name).mkdir(parents=True, exist_ok=True)
            (base / name / "keep.txt").write_text(f"Existing {name} state")
        (base / ".diamond-data-v1").write_text("diamond.pixi7.data.v1\n")
        return base

    def assert_ram(self, result):
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.marker(), "ram")
        self.assertFalse(self.status()["persistent"])
        self.assertEqual((self.root / "proc/self/mountinfo").read_text(), "")
        self.assertEqual(self.original.read_text(), "Original Android user data must stay intact.")

    def test_failing_gpt_read_or_hash_never_mounts_userdata(self):
        for failure in ("read", "hash"):
            with self.subTest(failure=failure):
                self.configure(dd_failure=failure == "read")
                (self.root / "run/diamond-data/status.json").unlink(missing_ok=True)
                if failure == "hash":
                    (self.root / "dev/mmcblk0").write_bytes(b"different GPT".ljust(len(self.gpt), b"\0"))
                result = self.run_storage()
                self.assert_ram(result)
        self.assertFalse(any(call[0] == "mount" for call in self.calls()))

    def test_encrypted_or_unknown_userdata_is_ram_without_mount_or_format(self):
        for filesystem in ("crypto_LUKS", "", "f2fs"):
            with self.subTest(filesystem=filesystem):
                self.configure(filesystem=filesystem)
                (self.root / "run/diamond-data/status.json").unlink(missing_ok=True)
                self.assert_ram(self.run_storage())
        self.assertIn("unencrypted ext4", self.status()["reason"])
        self.assertFalse(any(call[0] in ("mount", "mkfs", "fsck", "mke2fs") for call in self.calls()))
        for call in self.calls():
            if call[0] == "dd":
                self.assertFalse(any(value.startswith("of=") for value in call))

    def test_unknown_existing_diamond_path_is_preserved_without_writable_mount(self):
        existing = self.root / "userdata/Diamond"
        existing.mkdir()
        (existing / "family.txt").write_text("Not owned by Diamond OS")
        self.assert_ram(self.run_storage())
        self.assertEqual((existing / "family.txt").read_text(), "Not owned by Diamond OS")
        self.assertFalse((existing / ".diamond-data-v1").exists())
        self.assertFalse(any(call[0] == "mount" and "rw,nodev,nosuid,noexec" in call for call in self.calls()))

    def test_journal_replay_cannot_replace_the_checked_directory_before_mutation(self):
        self.configure(journal_replay="symlink")
        self.assert_ram(self.run_storage())
        self.assertIn("journal replay", self.status()["reason"])
        self.assertTrue((self.root / "userdata/Diamond").is_symlink())
        self.assertEqual((self.root / "outside/keep.txt").read_text(), "Outside data must stay intact.")
        self.assertFalse(any(call[0] in ("chmod", "chown", "mkdir") and any("/diamond-data-volume/Diamond" in value for value in call[1:]) for call in self.calls()))

    def test_existing_owned_state_is_bound_persistently_without_overwriting_files(self):
        self.make_owned_diamond()
        result = self.run_storage()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.marker(), "emmc")
        self.assertTrue(self.status()["persistent"])
        for name in ("native", "apps", "media", "system"):
            self.assertEqual((self.root / f"run/diamond-data/{name}/keep.txt").read_text(), f"Existing {name} state")
        original_calls = self.calls()
        result = self.run_storage()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(any(call[0] in ("mount", "umount", "chown") for call in self.calls()[len(original_calls):]))
        result = self.run_storage("stop")
        self.assert_ram(result)
        for name in ("native", "apps", "media", "system"):
            self.assertEqual((self.root / f"userdata/Diamond/{name}/keep.txt").read_text(), f"Existing {name} state")

    def test_shutdown_can_retry_after_partial_unmount(self):
        self.make_owned_diamond()
        self.assertEqual(self.run_storage().returncode, 0)
        self.configure(fail_unmount="media")
        result = self.run_storage("stop")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.marker(), "unavailable")
        self.configure(fail_unmount="")
        self.assert_ram(self.run_storage("stop"))
        self.assertEqual((self.root / "userdata/Diamond/media/keep.txt").read_text(), "Existing media state")

    def test_partial_bind_failure_rolls_back_before_committing_ram(self):
        self.make_owned_diamond()
        self.configure(fail_bind="media")
        self.assert_ram(self.run_storage())
        self.assertIn("bind failed", self.status()["reason"])
        unmounts = [Path(call[1]).name for call in self.calls() if call[0] == "umount"]
        self.assertEqual(unmounts, ["diamond-data-volume", "apps", "native", "diamond-data-volume"])
        self.assertEqual((self.root / "userdata/Diamond/apps/keep.txt").read_text(), "Existing apps state")

    def test_failed_rollback_is_unavailable_not_a_false_ram_success(self):
        self.configure(fail_bind="apps", fail_unmount="native")
        result = self.run_storage()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.marker(), "unavailable")
        self.assertEqual(self.status()["kind"], "unavailable")
        self.assertIn("native", (self.root / "proc/self/mountinfo").read_text())

    def test_foreign_mount_and_mismatched_idempotence_marker_are_never_detached(self):
        self.write("proc/self/mountinfo", f"11 1 8:1 / {self.root}/run/diamond-data/apps rw - ext4 /dev/foreign rw\n")
        result = self.run_storage()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.marker(), "unavailable")
        self.assertFalse(any(call[0] in ("mount", "umount") for call in self.calls()))

    def test_persistent_marker_mismatch_does_not_chmod_userdata_root_or_detach_it(self):
        self.make_owned_diamond()
        self.assertEqual(self.run_storage().returncode, 0)
        before = len(self.calls())
        self.write("run/diamond-storage-kind", "ram\n")
        result = self.run_storage()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.marker(), "unavailable")
        new_calls = self.calls()[before:]
        self.assertFalse(any(call[0] in ("mount", "umount") for call in new_calls))
        self.assertFalse(any(call[0] in ("chmod", "chown") and call[-1] == str(self.root / "run/diamond-data-volume") for call in new_calls))

    def test_marked_diamond_with_symlink_child_is_preserved_without_chown_or_rw_mount(self):
        diamond = self.make_owned_diamond()
        import shutil
        shutil.rmtree(diamond / "apps")
        (diamond / "apps").symlink_to(self.root / "outside")
        self.assert_ram(self.run_storage())
        self.assertTrue((diamond / "apps").is_symlink())
        self.assertFalse(any(call[0] == "mount" and "rw,nodev,nosuid,noexec" in call for call in self.calls()))
        self.assertFalse(any(call[0] == "chown" and any("diamond-data-volume/Diamond" in value for value in call[1:]) for call in self.calls()))

    def test_userdata_already_mounted_elsewhere_is_not_mounted_again(self):
        elsewhere = self.root / "manual-mount"
        self.write("proc/self/mountinfo", f"11 1 179:27 / {elsewhere} rw - ext4 /dev/another-alias rw\n")
        result = self.run_storage()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.marker(), "ram")
        self.assertIn("already mounted", self.status()["reason"])
        self.assertFalse(any(call[0] in ("mount", "umount") for call in self.calls()))

    def test_bad_geometry_and_duplicate_profile_fields_are_rejected_before_gpt_read(self):
        self.profile.write_text(self.profile.read_text().replace("SECTORS=2048", "SECTORS=4096"))
        self.assert_ram(self.run_storage())
        self.assertFalse(any(call[0] in ("dd", "mount") for call in self.calls()))
        (self.root / "run/diamond-data/status.json").unlink()
        self.profile.write_text(self.profile.read_text() + "START=512\n")
        self.assert_ram(self.run_storage())
        self.assertIn("duplicate", self.status()["reason"])


if __name__ == "__main__":
    unittest.main()
