# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Source-build and VM publication boundaries; never launches a real VM."""
import argparse
import contextlib
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest import mock

BOARD = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BOARD))
spec = importlib.util.spec_from_file_location("diamond_full_builder", BOARD / "build-diamond.py")
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)


def make_package(directory, stock_hash):
    directory.mkdir(parents=True, exist_ok=True)
    for name in builder.PACKAGE_FILES:
        (directory / name).write_text("synthetic test record: " + name + "\n")
    boot = b"SYNTHETIC BOOT PACKAGE - NOT FLASHABLE\n"
    (directory / "boot.img").write_bytes(boot)
    metadata = {"inputs": {"stock_boot_sha256": stock_hash, "kernel_origin": "source-built"},
                "runtime": {"kind": "diamond"}, "sha256": hashlib.sha256(boot).hexdigest()}
    (directory / "boot.img.json").write_text(json.dumps(metadata))
    refresh_sums(directory)


def refresh_sums(directory):
    names = builder.PACKAGE_FILES | {"boot.img", "boot.img.json"}
    (directory / "SHA256SUMS").write_text("".join(f"{builder.sha256(directory / name)}  {name}\n" for name in sorted(names)))


class BuildBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.repo = self.root / "Diamond"
        self.here = self.repo / "device/alcatel-9006w"
        self.here.mkdir(parents=True)
        (self.here / "build-diamond.py").write_text("# synthetic source\n")
        (self.repo / "build-alcatel-diamond.sh").write_text("#!/bin/sh\n")
        self.inputs = self.root / "captured"
        self.inputs.mkdir()
        self.stock = self.inputs / "stock-boot.img"
        self.stock.write_bytes(b"measured stock backup fixture")
        (self.inputs / "busybox").write_bytes(b"static BusyBox fixture")
        self.capture = {"boot": {"filename": self.stock.name, "sha256": builder.sha256(self.stock)}, "gpt": {}}
        (self.inputs / "capture.json").write_text(json.dumps(self.capture))
        for name, value in (("REPO", self.repo), ("HERE", self.here)):
            patch = mock.patch.object(builder, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        patch = mock.patch.object(builder, "load_capture", return_value=self.capture)
        patch.start()
        self.addCleanup(patch.stop)

    def arguments(self):
        return argparse.Namespace(input_dir=self.inputs, capture=self.inputs / "capture.json", device=None, busybox=None,
            stage=self.root / "stage", output=self.root / "package/boot.img", kernel_only=False,
            kernel_source=None, cross_compile=None, kernel_work=None, cargo=None, rustc=None,
            go="go", jobs=4, vm="diamond-test")

    def test_generated_product_names_cannot_replace_boot_output(self):
        for name in builder.PACKAGE_FILES | {"SHA256SUMS"}:
            with self.subTest(name=name):
                args = self.arguments()
                args.output = args.output.with_name(name)
                with self.assertRaisesRegex(ValueError, "conflicts"):
                    builder.checked_inputs(args)
                self.assertFalse(args.stage.exists())

    def test_stage_cannot_be_sources_captures_or_their_root(self):
        for stage in (self.repo, self.root, self.inputs / "cache", self.here / "cache"):
            with self.subTest(stage=stage):
                args = self.arguments()
                args.stage = stage
                with self.assertRaises(ValueError):
                    builder.checked_inputs(args)

    def test_new_outputs_cannot_be_created_inside_capture_or_source_trees(self):
        for output in (self.inputs / "new-boot.img", self.here / "new-boot.img"):
            with self.subTest(output=output):
                args = self.arguments()
                args.output = output
                with self.assertRaises(ValueError):
                    builder.checked_inputs(args)
                self.assertFalse(output.exists())

    def test_boot_and_receipt_hardlinks_to_backups_are_preserved(self):
        args = self.arguments()
        args.output.parent.mkdir()
        for metadata in (False, True):
            destination = Path(str(args.output) + ".json") if metadata else args.output
            with self.subTest(metadata=metadata):
                os.link(self.stock, destination)
                with self.assertRaises(ValueError):
                    builder.checked_inputs(args)
                self.assertEqual(self.stock.read_bytes(), b"measured stock backup fixture")
                destination.unlink()

    def test_missing_busybox_fails_before_build_but_kernel_only_is_explicit(self):
        (self.inputs / "busybox").unlink()
        args = self.arguments()
        with self.assertRaisesRegex(ValueError, "BusyBox"):
            builder.checked_inputs(args)
        args.kernel_only = True
        capture, stock = builder.checked_inputs(args)
        self.assertEqual(capture, self.capture)
        self.assertEqual(stock, self.stock)

    def test_mac_entry_delegates_to_shared_runner_with_separate_arguments(self):
        args = self.arguments()
        capture, stock = builder.checked_inputs(args)
        args.vm = "shared-test"
        with mock.patch.object(builder, "run") as run:
            builder.mac_build(args, capture, stock)
        command = list(map(str, run.call_args.args[0]))
        self.assertEqual(command[:3], [sys.executable, str(self.repo / "device/common/build.py"), "alcatel-pixi7"])
        self.assertEqual(command[command.index("--architecture") + 1], "32")
        self.assertIn(str(args.capture), command)
        self.assertIn(str(args.output), command)
        self.assertIn("shared-test", command)
        self.assertFalse(any(token in {"qdl", "flash", "fastboot", "adb"} for token in command))
        self.assertFalse(args.output.exists())
        self.assertEqual(builder.sha256(self.stock), capture["boot"]["sha256"])

    def test_mac_custom_host_checkout_is_rejected_before_launch(self):
        args = self.arguments()
        capture, stock = builder.checked_inputs(args)
        args.kernel_source = self.root / "kernel"
        with mock.patch.object(builder, "run") as run:
            with self.assertRaisesRegex(ValueError, "Linux-only"):
                builder.mac_build(args, capture, stock)
        run.assert_not_called()

    def test_arm64_uses_isolated_profile_without_starting_a_build(self):
        for arguments, environment in ((["--architecture", "64"], {}),
                                       ([], {"DIAMOND_ARCHITECTURE": "64", "ARCHITECTURE": "32"}),
                                       ([], {"ARCHITECTURE": "64"})):
            with self.subTest(arguments=arguments, environment=environment), \
                    mock.patch.dict(os.environ, environment, clear=True), \
                    mock.patch.object(builder.platform, "system", return_value="Linux"), \
                    mock.patch.object(builder, "linux_build") as build:
                self.assertEqual(builder.main(["--input-dir", str(self.inputs), "--capture", str(self.inputs / "capture.json"), *arguments]), 0)
                args, stock = build.call_args.args
                self.assertEqual((args.architecture, args.kernel_arch), (64, "arm64"))
                self.assertEqual(args.output, self.repo / "build/package/arm64/alcatel-pixi7/boot.img")
                self.assertTrue(args.stage.name.endswith("-arm64"))
                self.assertEqual(stock, self.stock)
        self.assertFalse((self.repo / "build").exists())

    def test_default_and_explicit_arm32_use_arm_package_namespace(self):
        cases = (([], {}),
                 (["--architecture", "32"], {"DIAMOND_ARCHITECTURE": "64", "ARCHITECTURE": "64"}),
                 ([], {"DIAMOND_ARCHITECTURE": "32", "ARCHITECTURE": "64"}))
        for arguments, environment in cases:
            with self.subTest(arguments=arguments, environment=environment), \
                    mock.patch.dict(os.environ, environment, clear=True), \
                    mock.patch.object(builder.platform, "system", return_value="Linux"), \
                    mock.patch.object(builder, "linux_build") as build:
                self.assertEqual(builder.main(["--input-dir", str(self.inputs), "--capture", str(self.inputs / "capture.json"), *arguments]), 0)
                args, stock = build.call_args.args
                self.assertEqual(args.architecture, 32)
                self.assertEqual(args.kernel_arch, "arm")
                self.assertEqual(args.output, self.repo / "build/package/arm/alcatel-pixi7/boot.img")
                self.assertEqual(stock, self.stock)
        self.assertFalse((self.repo / "build").exists())


class AssemblyTests(unittest.TestCase):
    def test_board_only_writes_and_checksums_kernel_version_without_apps(self):
        for arch, prefix in (("arm", ""), ("arm64", "arm64 ")):
            with self.subTest(arch=arch), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                stage, package = root / "stage", root / "package"
                (stage / "image").mkdir(parents=True)
                package.mkdir()
                args = argparse.Namespace(board_only=True, device=builder.DEFAULT, input_dir=root,
                                          busybox=root / "busybox", stage=stage, output=package / "boot.img")
                report = {"arch": arch, "kernel_release": "6.12-test+", "source": {}}
                manifest = stage / "manifest.json"
                manifest.write_text(json.dumps(report))
                products = {name: stage / name for name in ("config", "config_report", "dt_report")}
                for path in (*products.values(), stage / "dashboard", stage / "dashboard.json",
                             stage / "diamond-target", stage / "image/driver-config-report.json"):
                    path.write_text("fixture")

                def pack(command):
                    output = command[command.index("--output") + 1]
                    output.write_bytes(b"fixture")
                    output.with_name(output.name + ".json").write_text("{}")

                with mock.patch.object(builder, "run", side_effect=pack), contextlib.redirect_stdout(io.StringIO()):
                    builder.assemble_release(args, None, manifest, products, report, stage / "dashboard", {},
                                             stage / "diamond-target", None, None, None, stage / "drivers")
                version = package / "firmware-version.txt"
                self.assertEqual(version.read_text(), f"Diamond alcatel-pixi7 {prefix}6.12-test+\n")
                self.assertIn(f"{builder.sha256(version)}  {version.name}", (package / "SHA256SUMS").read_text().splitlines())
                self.assertFalse(any("apps" in path.name for path in package.iterdir()))


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.directory = self.root / "package"
        self.capture = {"boot": {"sha256": "b" * 64}}
        make_package(self.directory, self.capture["boot"]["sha256"])

    def test_exact_complete_inventory_is_accepted(self):
        builder.validate_export(self.directory, self.capture)

    def test_extra_files_missing_hashes_duplicates_and_modified_bytes_fail(self):
        cases = ("extra", "missing-hash", "duplicate", "changed", "malformed-hash")
        for case in cases:
            with self.subTest(case=case):
                make_package(self.directory, self.capture["boot"]["sha256"])
                sums = self.directory / "SHA256SUMS"
                lines = sums.read_text().splitlines(True)
                if case == "extra":
                    (self.directory / "unhashed.txt").write_text("extra")
                elif case == "missing-hash":
                    sums.write_text("".join(lines[1:]))
                elif case == "duplicate":
                    sums.write_text("".join(lines + [lines[0]]))
                elif case == "changed":
                    (self.directory / "dashboard").write_text("tampered")
                else:
                    sums.write_text("z" * 64 + lines[0][64:] + "".join(lines[1:]))
                with self.assertRaises(ValueError):
                    builder.validate_export(self.directory, self.capture)
                (self.directory / "unhashed.txt").unlink(missing_ok=True)

    def test_stock_reuse_and_diagnostic_fallback_are_not_accepted(self):
        for key, value in (("stock_boot_sha256", "0" * 64), ("kernel_origin", "stock")):
            with self.subTest(key=key):
                make_package(self.directory, self.capture["boot"]["sha256"])
                metadata_file = self.directory / "boot.img.json"
                metadata = json.loads(metadata_file.read_text())
                metadata["inputs"][key] = value
                metadata_file.write_text(json.dumps(metadata))
                refresh_sums(self.directory)
                with self.assertRaises(ValueError):
                    builder.validate_export(self.directory, self.capture)
        make_package(self.directory, self.capture["boot"]["sha256"])
        metadata_file = self.directory / "boot.img.json"
        metadata = json.loads(metadata_file.read_text())
        metadata["runtime"]["kind"] = "busybox"
        metadata_file.write_text(json.dumps(metadata))
        refresh_sums(self.directory)
        with self.assertRaises(ValueError):
            builder.validate_export(self.directory, self.capture)

    def test_tar_rejects_traversal_symlinks_and_duplicate_paths_before_extract(self):
        for case in ("traversal", "symlink", "duplicate"):
            with self.subTest(case=case):
                archive_file = self.root / f"{case}.tar.gz"
                with tarfile.open(archive_file, "w:gz") as archive:
                    if case == "traversal":
                        item = tarfile.TarInfo("../escape")
                        item.size = 1
                        archive.addfile(item, io.BytesIO(b"x"))
                    elif case == "symlink":
                        item = tarfile.TarInfo("boot.img")
                        item.type = tarfile.SYMTYPE
                        item.linkname = "../escape"
                        archive.addfile(item)
                    else:
                        for name in ("boot.img", "./boot.img"):
                            item = tarfile.TarInfo(name)
                            item.size = 1
                            archive.addfile(item, io.BytesIO(b"x"))
                destination = self.root / case
                with self.assertRaises(ValueError):
                    builder.safe_extract_export(archive_file, destination)
                self.assertFalse(destination.exists())
                self.assertFalse((self.root / "escape").exists())


if __name__ == "__main__":
    unittest.main()
