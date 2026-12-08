# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Regression coverage for the plain make target's actual input/build pipeline."""
import argparse
import contextlib
import gzip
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
import uuid
import zlib
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from boot_image import parse_stock
from test_adaptation import kernel, qcdt, stock

spec = importlib.util.spec_from_file_location("alcatel_builder", ROOT / "build.py")
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)


def busybox(arch="arm64", marker=b"first runtime"):
    data = bytearray(120 if arch == "arm64" else 84)
    data[:6] = b"\x7fELF" + (b"\x02" if arch == "arm64" else b"\x01") + b"\x01"
    struct.pack_into("<HH", data, 16, 2, 183 if arch == "arm64" else 40)
    if arch == "arm64":
        struct.pack_into("<Q", data, 32, 64)
        struct.pack_into("<HHI", data, 54, 56, 1, 0)
        struct.pack_into("<I", data, 64, 1)
    else:
        struct.pack_into("<I", data, 28, 52)
        struct.pack_into("<HH", data, 42, 32, 1)
        struct.pack_into("<I", data, 52, 1)
    return bytes(data) + marker


def arm_stock():
    data = bytearray(stock())
    arm = bytearray(128)
    struct.pack_into("<III", arm, 36, 0x016F2818, 0, 128)
    data[2048:2176] = arm
    return bytes(data)


def capture_inputs(directory, arch="arm64"):
    """A complete, CRC-valid synthetic disk capture; no real hardware offsets."""
    entries = bytearray(128 * 128)
    entries[:16] = uuid.UUID("ebd0a0a2-b9e5-4433-87c0-68b6b72699c7").bytes_le
    entries[16:32] = uuid.UUID("335e2fa3-167f-4ab2-8824-fafcd952c5a9").bytes_le
    struct.pack_into("<3Q", entries, 32, 2048, 2111, 0)
    entries[56:64] = "boot".encode("utf-16-le")
    array_crc = zlib.crc32(entries) & 0xffffffff

    def header(current, alternate, array_lba):
        data = bytearray(512)
        struct.pack_into("<8s4I4Q16sQ3I", data, 0, b"EFI PART", 0x10000, 92, 0, 0,
                         current, alternate, 34, 4062,
                         uuid.UUID("91bdb01e-156a-4296-9f7b-0f30d09846c3").bytes_le,
                         array_lba, 128, 128, array_crc)
        struct.pack_into("<I", data, 16, zlib.crc32(data[:92]) & 0xffffffff)
        return data

    primary = bytearray(512) + header(1, 4095, 2) + entries
    primary[450] = 0xee
    primary[510:512] = b"\x55\xaa"
    backup = entries + header(4095, 1, 4063)
    boot = (arm_stock() if arch == "arm" else stock()).ljust(32768, b"\0")
    records = {}
    for name, data, start, count in (("gpt_main0.bin", primary, 0, 34),
                                     ("gpt_backup0.bin", backup, 4063, 33),
                                     ("stock-boot.img", boot, 2048, 64)):
        (directory / name).write_bytes(data)
        records[name] = {"filename": name, "start_sector": start, "num_sectors": count,
                         "sha256": hashlib.sha256(data).hexdigest()}
    boot_record = records["stock-boot.img"]
    boot_record["partition_size_bytes"] = 32768
    capture = {"schema": "diamond.qualcomm.capture.v1", "source": "qdl-gpt", "sector_size": 512,
               "physical_partition": 0, "disk_sectors": 4096, "device_id": "usb:001:002:0",
               "disk_guid": "91bdb01e-156a-4296-9f7b-0f30d09846c3",
               "partitions": [{"name": "boot", "start_sector": 2048, "num_sectors": 64}],
               "gpt": {"primary": records["gpt_main0.bin"], "backup": records["gpt_backup0.bin"],
                       "primary_header_crc32": struct.unpack_from("<I", primary, 512 + 16)[0],
                       "backup_header_crc32": struct.unpack_from("<I", backup, len(entries) + 16)[0],
                       "partition_array_crc32": array_crc},
               "boot": boot_record}
    (directory / "capture.json").write_text(json.dumps(capture))
    (directory / "busybox").write_bytes(busybox(arch))
    return capture


class BuildDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name)
        self.inputs = self.path / "inputs"
        self.inputs.mkdir()
        self.stage = self.path / "stage"
        self.output = self.path / "package/boot.img"
        self.env = {key: value for key, value in os.environ.items() if not key.startswith("ALCATEL_")}

    def tearDown(self):
        self.temp.cleanup()

    def run_build(self, *args):
        return subprocess.run([sys.executable, str(ROOT / "build.py"), "--input-dir", str(self.inputs),
                               "--stage", str(self.stage), "--output", str(self.output), *args],
                              capture_output=True, text=True, env=self.env)

    def supply_inputs(self):
        (self.inputs / "stock-boot.img").write_bytes(stock())
        (self.inputs / "busybox").write_bytes(busybox())

    def test_empty_invocation_reports_real_prerequisites_without_argparse_failure(self):
        result = self.run_build()
        self.assertEqual(result.returncode, 1)
        self.assertIn("build inputs are incomplete", result.stderr)
        self.assertIn("make alcatel-prepare", result.stderr)
        self.assertIn("BusyBox", result.stderr)
        self.assertNotIn("usage:", result.stderr)
        self.assertFalse(self.output.exists())
        self.assertFalse(self.stage.exists())

    def test_stock_kernel_qcdt_and_busybox_build_without_kernel_arguments(self):
        self.supply_inputs()
        result = self.run_build("--partition-size", "32768")
        self.assertEqual(result.returncode, 0, result.stderr)
        output = self.output.read_bytes()
        metadata = parse_stock(output)
        self.assertEqual(output[2048:2176], kernel())
        self.assertEqual(output[metadata["dt_offset"]:metadata["dt_offset"] + 104], qcdt())
        self.assertEqual(metadata["kernel_arch"], "arm64")
        runtime = gzip.decompress((self.stage / "initramfs.cpio.gz").read_bytes())
        self.assertIn(b"Diamond / MixOS - Alcatel Qualcomm bring-up", runtime)
        self.assertIn(b"first runtime", runtime)
        report = json.loads(self.output.with_suffix(".img.json").read_text())
        self.assertEqual(report["inputs"]["kernel_origin"], "captured-stock")
        self.assertEqual(report["partition_size"], 32768)

    def test_rebuild_uses_changed_busybox_instead_of_staged_ramdisk(self):
        self.supply_inputs()
        first = self.run_build("--partition-size", "32768")
        self.assertEqual(first.returncode, 0, first.stderr)
        (self.inputs / "busybox").write_bytes(busybox(marker=b"second runtime"))
        second = self.run_build("--partition-size", "32768")
        self.assertEqual(second.returncode, 0, second.stderr)
        runtime = gzip.decompress((self.stage / "initramfs.cpio.gz").read_bytes())
        self.assertIn(b"second runtime", runtime)
        self.assertNotIn(b"first runtime", runtime)

    def test_changed_stock_architecture_rejects_stale_runtime_and_preserves_output(self):
        self.supply_inputs()
        first = self.run_build("--partition-size", "32768")
        self.assertEqual(first.returncode, 0, first.stderr)
        original = self.output.read_bytes()
        (self.inputs / "stock-boot.img").write_bytes(arm_stock())
        second = self.run_build("--partition-size", "32768")
        self.assertNotEqual(second.returncode, 0)
        self.assertIn("BusyBox architecture arm64 differs from requested arm", second.stderr)
        self.assertEqual(self.output.read_bytes(), original)
        (self.inputs / "busybox").write_bytes(busybox("arm"))
        third = self.run_build("--partition-size", "32768")
        self.assertEqual(third.returncode, 0, third.stderr)
        self.assertEqual(parse_stock(self.output.read_bytes())["kernel_arch"], "arm")

    def test_staged_ramdisk_requires_explicit_selection_without_busybox(self):
        self.supply_inputs()
        first = self.run_build("--partition-size", "32768")
        self.assertEqual(first.returncode, 0, first.stderr)
        (self.inputs / "busybox").unlink()
        second = self.run_build("--partition-size", "32768")
        self.assertNotEqual(second.returncode, 0)
        self.assertIn("Staged ramdisks are not auto-reused", second.stderr)
        third = self.run_build("--partition-size", "32768", "--ramdisk", str(self.stage / "initramfs.cpio.gz"))
        self.assertEqual(third.returncode, 0, third.stderr)

    def test_ambiguous_boot_images_are_not_selected_by_filename_order(self):
        self.supply_inputs()
        (self.inputs / "boot.img").write_bytes(arm_stock())
        result = self.run_build("--partition-size", "32768")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("multiple stock boot image candidates", result.stderr)
        self.assertFalse(self.output.exists())

    def test_stock_file_length_is_not_assumed_to_be_partition_capacity(self):
        self.supply_inputs()
        result = self.run_build()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("measured boot capacity", result.stderr)
        self.assertFalse(self.output.exists())

    def test_explicit_ramdisk_overrides_automatic_busybox(self):
        self.supply_inputs()
        # This intentionally invalid auto candidate must not override the user's
        # explicit prebuilt runtime selection.
        (self.inputs / "busybox").write_bytes(b"wrong ELF")
        runtime = self.path / "explicit-ramdisk"
        runtime.write_bytes(b"caller-supplied runtime")
        result = self.run_build("--partition-size", "32768", "--ramdisk", str(runtime))
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_plain_invocation_builds_from_default_capture_and_busybox(self):
        for arch in ("arm", "arm64"):
            with self.subTest(arch=arch):
                root = self.path / arch
                directory = root / "firmware/alcatel-9006w"
                directory.mkdir(parents=True)
                capture_inputs(directory, arch)
                with mock.patch.object(builder, "REPO", root), mock.patch.object(sys, "argv", ["build.py"]), \
                        mock.patch.dict(os.environ, self.env, clear=True), contextlib.redirect_stdout(io.StringIO()):
                    result = builder.main()
                self.assertEqual(result, 0)
                output = root / "build/package" / arch / "alcatel-pixi7/boot.img"
                report = json.loads(output.with_suffix(".img.json").read_text())
                self.assertEqual(report["inputs"]["partition_capacity_source"], "validated-gpt-capture")
                self.assertEqual(report["partition_size"], 32768)
                self.assertEqual(parse_stock(output.read_bytes())["kernel_arch"], arch)
                self.assertEqual(sorted((root / "build/package").iterdir()), [output.parents[1]])

    def test_changed_captured_boot_is_rejected_before_build_output(self):
        capture_inputs(self.inputs)
        path = self.inputs / "stock-boot.img"
        data = bytearray(path.read_bytes())
        data[-1] = 1
        path.write_bytes(data)
        result = self.run_build()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("capture SHA-256 mismatch", result.stderr)
        self.assertFalse(self.output.exists())
        self.assertFalse(self.stage.exists())

    def test_explicit_capacity_cannot_override_measured_capture(self):
        capture_inputs(self.inputs)
        result = self.run_build("--partition-size", "65536")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("differs from the verified capture", result.stderr)
        self.assertFalse(self.output.exists())

    def test_driver_report_cannot_overwrite_stock_backup_named_as_report(self):
        self.stage.mkdir()
        original = self.stage / "driver-config-report.json"
        original.write_bytes(stock())
        (self.inputs / "busybox").write_bytes(busybox())
        result = self.run_build("--stock-boot", str(original), "--partition-size", "32768")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("aliases an input backup", result.stderr)
        self.assertEqual(original.read_bytes(), stock())
        self.assertFalse(self.output.exists())

    def test_new_staged_outputs_are_preflighted_before_stock_kernel_staging(self):
        for name, flags in (("observed-kernel.config", []),
                            ("mixos-target", ["--with-target-tools"]),
                            ("initramfs.cpio.gz", [])):
            with self.subTest(name=name):
                self.stage.mkdir(exist_ok=True)
                original = self.stage / name
                original.write_bytes(stock())
                (self.inputs / "busybox").write_bytes(busybox())
                result = self.run_build("--stock-boot", str(original), "--partition-size", "32768", *flags)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("aliases an input backup", result.stderr)
                self.assertEqual(original.read_bytes(), stock())
                self.assertFalse((self.stage / "stock").exists())
                self.assertFalse(self.output.exists())
                original.unlink()


class SourceSelectionTests(unittest.TestCase):
    def test_runtime_source_output_is_rejected_before_staging(self):
        for runtime_name in ("init", "usb-console.sh"):
            with self.subTest(runtime_name=runtime_name), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                board = root / "board"
                runtime = board / "runtime" / runtime_name
                runtime.parent.mkdir(parents=True)
                runtime.write_bytes(b"original runtime source\n")
                stock_path = root / "stock.img"
                stock_path.write_bytes(stock())
                ramdisk = root / "explicit-ramdisk"
                ramdisk.write_bytes(b"ramdisk")
                args = ["build.py", "--stock-boot", str(stock_path), "--ramdisk", str(ramdisk),
                        "--input-dir", str(root / "inputs"), "--stage", str(root / "stage"),
                        "--output", str(runtime), "--partition-size", "32768"]
                env = {key: value for key, value in os.environ.items() if not key.startswith("ALCATEL_")}
                with mock.patch.object(builder, "HERE", board), mock.patch.object(sys, "argv", args), \
                        mock.patch.dict(os.environ, env, clear=True), contextlib.redirect_stderr(io.StringIO()):
                    with self.assertRaises(SystemExit) as failure:
                        builder.main()
                self.assertEqual(failure.exception.code, 1)
                self.assertEqual(runtime.read_bytes(), b"original runtime source\n")
                self.assertFalse((root / "stage").exists())

    def test_relative_go_path_is_resolved_before_cross_build_changes_directory(self):
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as directory:
            root = Path(directory)
            stage = root / "stage"
            stage.mkdir()
            compiler = root / "go-test"
            compiler.write_text("#!/bin/sh\nexit 0\n")
            compiler.chmod(0o755)
            relative = str(compiler.relative_to(Path.cwd()))
            args = argparse.Namespace(stage=stage, go=relative, arch="arm")

            def fake_run(command, *, cwd, env):
                self.assertEqual(command[0], str(compiler.resolve()))
                self.assertEqual(cwd, ROOT / "target-tools")
                self.assertEqual(env["GOOS"], "linux")
                self.assertEqual(env["GOARCH"], "arm")
                self.assertEqual(env["GOARM"], "7")
                self.assertEqual(env["CGO_ENABLED"], "0")
                self.assertEqual(env["GOTOOLCHAIN"], "local")
                self.assertEqual(env["GOPROXY"], "off")
                Path(command[command.index("-o") + 1]).write_bytes(busybox("arm"))

            with mock.patch.object(builder, "run", side_effect=fake_run):
                result = builder.build_target_helper(args, [])
            self.assertEqual(result.read_bytes(), busybox("arm"))

    def test_source_output_aliases_are_rejected_before_build_kernel_is_called(self):
        for location in ("kernel.config", "driver-config-report.json", "kernel/.config", "kernel/stock-backup.img",
                         "source-is-output", "output-inside-source"):
            with self.subTest(location=location), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                stage = root / "stage"
                source = stage / "kernel" if location == "source-is-output" else root / "source"
                if location == "output-inside-source":
                    stage = source / "build-stage"
                source.mkdir(parents=True)
                (source / "Makefile").write_text("# synthetic source fixture\n")
                defconfig = source / "arch/arm64/configs/cyanogenmod_9006W_defconfig"
                defconfig.parent.mkdir(parents=True)
                defconfig.write_text("CONFIG_ARM64=y\n")
                original = root / "stock.img" if "source" in location else stage / location
                original.parent.mkdir(parents=True, exist_ok=True)
                original.write_bytes(stock())
                args = ["build.py", "--kernel-source", str(source), "--stock-boot", str(original),
                        "--input-dir", str(root / "inputs"), "--stage", str(stage), "--kernel-only"]
                env = {key: value for key, value in os.environ.items() if not key.startswith("ALCATEL_")}
                with mock.patch.object(sys, "argv", args), mock.patch.object(builder, "build_kernel") as compile_kernel, \
                        mock.patch.dict(os.environ, env, clear=True), contextlib.redirect_stderr(io.StringIO()):
                    with self.assertRaises(SystemExit) as failure:
                        builder.main()
                self.assertEqual(failure.exception.code, 1)
                compile_kernel.assert_not_called()
                self.assertEqual(original.read_bytes(), stock())

    def test_actual_arm_defconfig_wins_over_unrelated_arm64_donor(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory)
            (source / "Makefile").write_text("# test vendor source\n")
            for arch, name in (("arm", "lineage_9006w_defconfig"), ("arm64", "cyanogenmod_idol3_defconfig")):
                target = source / "arch" / arch / "configs" / name
                target.parent.mkdir(parents=True)
                target.write_text("# fixture\n")
            args = argparse.Namespace(kernel_source=source, arch=None, defconfig=None)
            builder.select_defconfig(args)
            self.assertEqual((args.arch, args.defconfig), ("arm", "lineage_9006w_defconfig"))

    def test_parent_make_parallelism_is_honored(self):
        for flags in ("w -j16 --jobserver-auth=3,4", "--jobs=16", "-j 16"):
            with mock.patch.dict(os.environ, {"MAKEFLAGS": flags}):
                self.assertEqual(builder.default_jobs(), 16)


if __name__ == "__main__":
    unittest.main()
