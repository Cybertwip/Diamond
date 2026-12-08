"""Compact J36 ext4 integration checks; never mount or write a block device."""
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "device/j36-ultra/build-apps-image.py"
spec = importlib.util.spec_from_file_location("diamond_apps_image", SCRIPT)
apps = importlib.util.module_from_spec(spec)
spec.loader.exec_module(apps)
HAVE_E2FS = all(shutil.which(name) for name in ("mke2fs", "e2fsck", "resize2fs", "debugfs"))


def snapshot(source):
    entries = {}
    for path in sorted(source.rglob("*")):
        info = path.lstat()
        payload = (os.readlink(path) if path.is_symlink() else
                   hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None)
        entries[str(path.relative_to(source))] = (info.st_mode, info.st_mtime_ns, payload)
    return entries


class AppsImageGuards(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.source = self.root / "source"
        self.source.mkdir()
        (self.source / "keep").write_bytes(b"source data\n")
        self.output = self.root / "mixos-apps.img"

    def test_destinations_inside_the_source_are_rejected_without_changes(self):
        before = snapshot(self.source)
        with self.assertRaisesRegex(ValueError, "overlaps"):
            apps.build(self.source, self.source / "image")
        with self.assertRaisesRegex(ValueError, "overlaps"):
            apps.build(self.source, self.output, report=self.source / "report")
        self.assertEqual(snapshot(self.source), before)
        self.assertFalse(self.output.exists())

    def test_output_and_report_cannot_alias_source_files(self):
        for kind in ("symlink", "hardlink"):
            with self.subTest(kind=kind):
                path = self.root / kind
                if kind == "symlink":
                    path.symlink_to(self.source / "keep")
                else:
                    os.link(self.source / "keep", path)
                with self.assertRaises(ValueError):
                    apps.build(self.source, path)
                with self.assertRaises(ValueError):
                    apps.build(self.source, self.output, report=path)
                self.assertEqual((self.source / "keep").read_bytes(), b"source data\n")

    def test_image_and_receipt_cannot_be_the_same_file_or_inode(self):
        with self.assertRaisesRegex(ValueError, "different files"):
            apps.build(self.source, self.output, report=self.output)
        self.output.write_bytes(b"prior image")
        report = self.root / "same-inode"
        os.link(self.output, report)
        with self.assertRaisesRegex(ValueError, "different files"):
            apps.build(self.source, self.output, report=report)
        self.assertEqual(self.output.read_bytes(), b"prior image")

    def test_nonregular_destination_and_special_source_are_refused(self):
        self.output.mkdir()
        with self.assertRaisesRegex(ValueError, "not a regular file"):
            apps.build(self.source, self.output)
        self.output.rmdir()
        os.mkfifo(self.source / "fifo")
        with self.assertRaisesRegex(ValueError, "Unsupported object"):
            apps.build(self.source, self.output)
        self.assertFalse(self.output.exists())

    def test_invalid_mode_or_headroom_fails_before_any_output(self):
        for kwargs in ({"mode": "unknown"}, {"headroom_mib": -1},
                       {"headroom_mib": 257}, {"headroom_mib": True},
                       {"headroom_mib": 0.5}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                apps.build(self.source, self.output, **kwargs)
        self.assertFalse(self.output.exists())

    def test_missing_e2fs_tools_has_an_actionable_error(self):
        with patch.object(apps.shutil, "which", return_value=None):
            with self.assertRaisesRegex(ValueError, "install the e2fsprogs"):
                apps.build(self.source, self.output)
        self.assertFalse(self.output.exists())

    def test_inventory_counts_hardlinks_once_without_following_symlinks(self):
        os.link(self.source / "keep", self.source / "same")
        (self.source / "outside").symlink_to(self.root)
        counts, _ = apps.inventory(self.source)
        self.assertEqual(counts["regular_files"], 2)
        self.assertEqual(counts["regular_file_bytes"], 24)
        self.assertEqual(counts["unique_regular_file_bytes"], 12)
        self.assertEqual(counts["directories"], 1)
        self.assertEqual(counts["symlinks"], 1)

    def test_cli_mode_defaults_to_environment_and_explicit_flag_wins(self):
        for env_mode, flag, expected in (("legacy", [], "legacy"),
                                          ("legacy", ["--mode", "compact"], "compact")):
            with self.subTest(mode=expected), patch.dict(os.environ, {"J36_APPS_IMAGE_MODE": env_mode}):
                receipt = {"mode": expected, "image_bytes": 64 * apps.MIB,
                           "filesystem": {"free_bytes": 32 * apps.MIB}}
                with patch.object(apps, "build", return_value=receipt) as build, patch("sys.stdout", new_callable=io.StringIO):
                    apps.main(["--source", str(self.source), "--output", str(self.output), *flag])
                self.assertEqual(build.call_args.kwargs["mode"], expected)


@unittest.skipUnless(HAVE_E2FS, "e2fsprogs (including debugfs) is needed for real ext4 integration tests")
class AppsImageFilesystemTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temporary.name)
        cls.source = cls.root / "source files"
        (cls.source / "browser").mkdir(parents=True)
        (cls.source / "etc").mkdir()
        (cls.source / "browser/resource.bin").write_bytes(bytes(range(256)) * 16384)
        (cls.source / "etc/app.conf").write_bytes(b"fixture=true\n")
        (cls.source / "browser/run").write_bytes(b"#!/bin/sh\nexit 0\n")
        (cls.source / "browser/run").chmod(0o755)
        (cls.source / "empty").touch()
        os.link(cls.source / "browser/resource.bin", cls.source / "browser/resource-alias")
        (cls.source / "browser/config-link").symlink_to("../etc/app.conf")
        cls.before = snapshot(cls.source)
        cls.compact = cls.root / "compact/mixos-apps.img"
        cls.legacy = cls.root / "legacy/mixos-apps.img"
        cls.compact_receipt = apps.build(cls.source, cls.compact)
        cls.legacy_receipt = apps.build(cls.source, cls.legacy, mode="legacy")

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def debugfs(self, image, request):
        result = subprocess.run(["debugfs", "-R", request, str(image)],
                                text=True, capture_output=True, check=True)
        return result.stdout

    def test_compact_superblock_file_bounds_and_receipt_match(self):
        r = self.compact_receipt
        self.assertLess(r["image_bytes"], apps.PARTITION_BYTES)
        self.assertEqual(r["image_bytes"], self.compact.stat().st_size)
        self.assertEqual(r["image_bytes"] % apps.MIB, 0)
        self.assertEqual(r["filesystem"], apps.filesystem_info(self.compact))
        self.assertEqual(r["bytes_saved_against_full_slot"], apps.PARTITION_BYTES - r["image_bytes"])
        self.assertGreaterEqual(r["added_after_minimum_bytes"], 32 * apps.MIB)
        self.assertLess(r["added_after_minimum_bytes"], 33 * apps.MIB)
        self.assertFalse(r["headroom_limited_by_partition_capacity"])
        self.assertEqual(r, json.loads((self.compact.parent / "apps-image.json").read_text()))
        with self.compact.open("rb") as stream:
            self.assertEqual(r["image_sha256"], hashlib.file_digest(stream, "sha256").hexdigest())

    def test_legacy_retains_exact_original_geometry_and_source_payload(self):
        r = self.legacy_receipt
        self.assertEqual(self.legacy.stat().st_size, 1200 * apps.MIB)
        self.assertEqual(r["image_bytes"], apps.PARTITION_BYTES)
        self.assertEqual(r["bytes_saved_against_full_slot"], 0)
        self.assertIsNone(r["resize2fs_minimum_bytes"])
        self.assertEqual(r["added_after_minimum_bytes"], 0)
        self.assertEqual(r["source_inventory"], self.compact_receipt["source_inventory"])

    def test_all_regular_file_bytes_survive_compaction_and_legacy_packaging(self):
        for image in (self.compact, self.legacy):
            for relative in ("browser/resource.bin", "browser/resource-alias",
                             "browser/run", "etc/app.conf", "empty"):
                with self.subTest(image=image.parent.name, path=relative):
                    extracted = self.root / "dumped-file"
                    extracted.unlink(missing_ok=True)
                    self.debugfs(image, f'dump "/{relative}" "{extracted}"')
                    self.assertEqual(extracted.read_bytes(), (self.source / relative).read_bytes())

    def test_hardlinks_symlinks_and_executable_modes_survive(self):
        for image in (self.compact, self.legacy):
            with self.subTest(image=image.parent.name):
                first = self.debugfs(image, "stat /browser/resource.bin")
                second = self.debugfs(image, "stat /browser/resource-alias")
                self.assertEqual(first.splitlines()[0].split()[1], second.splitlines()[0].split()[1])
                self.assertIn('Fast link dest: "../etc/app.conf"', self.debugfs(image, "stat /browser/config-link"))
                self.assertIn("0755", self.debugfs(image, "stat /browser/run"))

    def test_source_is_unchanged_and_both_images_pass_readonly_fsck(self):
        self.assertEqual(snapshot(self.source), self.before)
        for image in (self.compact, self.legacy):
            subprocess.run(["e2fsck", "-fn", str(image)], check=True, capture_output=True)
        self.assertFalse(list(self.root.rglob(".apps-image-*")))

    def test_extra_headroom_is_bounded_by_the_partition_capacity(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "mixos-apps.img"
            with patch.object(apps, "PARTITION_BYTES", 64 * apps.MIB):
                receipt = apps.build(self.source, output, headroom_mib=256)
                self.assertEqual(receipt["image_bytes"], 64 * apps.MIB)
                self.assertTrue(receipt["headroom_limited_by_partition_capacity"])
                self.assertLess(receipt["added_after_minimum_bytes"], 256 * apps.MIB)
                self.assertEqual(apps.filesystem_info(output), receipt["filesystem"])

    def test_real_out_of_space_failure_preserves_prior_outputs_and_cleans_temp(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source"
            source.mkdir()
            with (source / "oversize").open("wb") as stream:
                for _ in range(70):
                    stream.write(b"X" * apps.MIB)
            output, report = root / "mixos-apps.img", root / "apps-image.json"
            output.write_bytes(b"previous image")
            report.write_bytes(b"previous report")
            # A reduced test-only slot exercises the actual mke2fs ENOSPC path
            # without writing a multi-gigabyte test payload. Production capacity
            # is fixed in the script and has no environment/CLI override.
            with patch.object(apps, "PARTITION_BYTES", 64 * apps.MIB):
                with self.assertRaisesRegex(RuntimeError, "mke2fs failed"):
                    apps.build(source, output)
            self.assertEqual(output.read_bytes(), b"previous image")
            self.assertEqual(report.read_bytes(), b"previous report")
            self.assertFalse(list(root.glob(".apps-image-*")))
            self.assertEqual((source / "oversize").stat().st_size, 70 * apps.MIB)

    def test_concurrent_source_change_refuses_publication(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source"
            source.mkdir()
            (source / "data").write_bytes(b"original")
            output, report = root / "mixos-apps.img", root / "apps-image.json"
            output.write_bytes(b"previous image")
            report.write_bytes(b"previous report")
            original_run = apps.run
            def changing_run(command):
                result = original_run(command)
                if Path(command[0]).name == "mke2fs" and "-d" in command:
                    (source / "data").write_bytes(b"changed while packaging")
                return result
            with patch.object(apps, "run", side_effect=changing_run):
                with self.assertRaisesRegex(ValueError, "source changed"):
                    apps.build(source, output)
            self.assertEqual(output.read_bytes(), b"previous image")
            self.assertEqual(report.read_bytes(), b"previous report")
            self.assertFalse(list(root.glob(".apps-image-*")))


if __name__ == "__main__":
    unittest.main()
