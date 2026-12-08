# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Exercise board dispatch, VM argv and package publication without compiling."""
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
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[1]
COMMON = REPO / "device/common"
sys.path.insert(0, str(COMMON))
spec = importlib.util.spec_from_file_location("diamond_common_build", COMMON / "build.py")
build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build)
sys.path.pop(0)


class CommonBuildTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="diamond common build ")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.repo = self.root / "Diamond checkout"
        self.repo.mkdir()
        self.repo_patch = patch.object(build, "REPO", self.repo)
        self.repo_patch.start()
        self.addCleanup(self.repo_patch.stop)
        self.env_patch = patch.dict(os.environ, {"PATH": os.environ["PATH"], "HOME": str(self.root)}, clear=True)
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)

    def args(self, board, *options):
        return build.parse_args([board, "--host", "linux", "--jobs", "3", *options])

    def report(self, args):
        return {"schema": "diamond.kernel-source.v1", "source_directory": str(args.stage / "source checkout"),
                "commit": "a" * 40, "url": args.kernel_url, "branch": args.kernel_branch,
                "version": "6.12.121", "source_snapshot_bundled": False}

    def capture(self, args):
        args.capture.parent.mkdir(parents=True, exist_ok=True)
        args.capture.write_text(json.dumps({"boot": {"sha256": "b" * 64}}))

    def alcatel_products(self, args, directory, report):
        directory.mkdir(parents=True, exist_ok=True)
        manifest = {"schema": "diamond.alcatel9006w.kernel-build.v1", "profile": "msm8916-mainline",
                    "arch": "arm", "source": {"commit": report["commit"], "url": report["url"]},
                    "stock_boot_sha256": "b" * 64}
        path = directory / "kernel-build-manifest.json"
        path.write_text(json.dumps(manifest))
        if args.kernel_only:
            (directory / "zImage").write_bytes(b"compiled ARM kernel")
        else:
            image = directory / args.output_name
            image.write_bytes(b"compiled Diamond boot image")
            image.with_suffix(image.suffix + ".json").write_text(json.dumps({
                "sha256": build.sha256(image), "runtime": {"kind": "diamond"},
                "inputs": {"stock_boot_sha256": "b" * 64, "kernel_origin": "source-built",
                           "kernel_build_manifest_sha256": build.sha256(path)}}))
        build.write_checksums(directory)

    def test_defaults_use_shared_source_and_vm_with_separate_board_paths(self):
        j36, alcatel = self.args("j36-ultra"), self.args("alcatel-pixi7")
        self.assertEqual(j36.kernel_url, alcatel.kernel_url)
        self.assertEqual(j36.kernel_branch, "linux-6.12.y")
        self.assertEqual(j36.kernel_branch, alcatel.kernel_branch)
        self.assertEqual(j36.cache, alcatel.cache)
        self.assertEqual(j36.vm, "darkos-r36")
        self.assertEqual(j36.vm, alcatel.vm)
        self.assertNotEqual(j36.stage, alcatel.stage)
        self.assertEqual(j36.stage, self.repo / "build/stage/j36-ultra")
        self.assertEqual(j36.package_dir, self.repo / "build/package/j36-ultra")
        self.assertEqual(alcatel.package_dir, self.repo / "build/package/alcatel-pixi7")

    def test_shared_settings_override_legacy_and_keep_explicit_zero(self):
        with patch.dict(os.environ, {"J36_KERNEL_BRANCH": "legacy", "J36_UPDATE_KERNEL": "1",
                                     "ALCATEL_VM": "old-alcatel", "DIAMOND_VM": "shared-builder",
                                     "DIAMOND_KERNEL_BRANCH": "moving/test", "DIAMOND_UPDATE_KERNEL": "0"}):
            j36, alcatel = self.args("j36-ultra"), self.args("alcatel-pixi7")
        self.assertEqual(j36.kernel_branch, "moving/test")
        self.assertFalse(j36.update_kernel)
        self.assertEqual(j36.vm, alcatel.vm)
        self.assertEqual(alcatel.vm, "shared-builder")

    def test_make_parallel_forms_reach_every_shared_build_target(self):
        for target in (*build.BOARDS, "kernel-refresh"):
            for flags in ("-j16 --jobserver-auth=3,4", "--jobs=16", "-j 16", "--jobs 16"):
                with self.subTest(target=target, flags=flags), patch.dict(os.environ, {"MAKEFLAGS": flags}):
                    args = build.parse_args([target, "--host", "linux"])
                    self.assertEqual(args.jobs, 16)
                    command = build.vm_worker_command(args, "/remote-run")
                    self.assertEqual(command[command.index("--jobs") + 1], "16")

    def test_job_precedence_is_cli_shared_legacy_make_then_bounded_cpu(self):
        for target, legacy in (("j36-ultra", "J36_JOBS"), ("alcatel-pixi7", "ALCATEL_JOBS")):
            with self.subTest(target=target):
                with patch.dict(os.environ, {"DIAMOND_JOBS": "12", legacy: "10", "MAKEFLAGS": "-j16"}):
                    self.assertEqual(build.parse_args([target, "--host", "linux", "--jobs", "3"]).jobs, 3)
                    self.assertEqual(build.parse_args([target, "--host", "linux"]).jobs, 12)
                with patch.dict(os.environ, {legacy: "10", "MAKEFLAGS": "-j16"}):
                    self.assertEqual(build.parse_args([target, "--host", "linux"]).jobs, 10)
                with patch.object(build.os, "cpu_count", return_value=192):
                    self.assertEqual(build.parse_args([target, "--host", "linux"]).jobs, build.DEFAULT_MAX_JOBS)

    def test_unlimited_or_malformed_makeflags_use_bounded_cpu_fallback(self):
        for flags in ("-j --jobserver-auth=3,4", "--jobs=0", "-j0", "unclosed'", "-- VAR=-j99"):
            with self.subTest(flags=flags), patch.dict(os.environ, {"MAKEFLAGS": flags}), patch.object(build.os, "cpu_count", return_value=192):
                self.assertEqual(build.default_jobs("alcatel-pixi7"), build.DEFAULT_MAX_JOBS)
        with patch.object(build.os, "cpu_count", return_value=None):
            self.assertEqual(build.default_jobs("j36-ultra"), 1)

    def test_linux_dispatch_uses_prepared_source_and_keeps_board_hooks_separate(self):
        records = []
        prepares = []
        for board in build.BOARDS:
            args = self.args(board, "--kernel-only")
            args.stage.mkdir(parents=True)
            self.capture(args)
            destination = args.stage / "fresh-package"
            destination.mkdir()
            report = self.report(args)

            def source_prepare(*arguments, **options):
                prepares.append((arguments, options))
                return report

            def command_run(command, **options):
                command = list(map(str, command))
                records.append((board, command, options))
                self.assertEqual(options["env"]["DIAMOND_KERNEL_SOURCE"], report["source_directory"])
                self.assertEqual(options["env"]["DIAMOND_UPDATE_KERNEL"], "0")
                if board == "j36-ultra":
                    artifacts = args.stage / "artifacts"
                    artifacts.mkdir()
                    for name in build.J36_KERNEL_FILES:
                        (artifacts / name).write_bytes(name.encode())
                else:
                    self.alcatel_products(args, destination, report)

            with patch.object(build.kernel_source, "prepare", side_effect=source_prepare), patch.object(build, "run", side_effect=command_run):
                build.linux_build(args, destination)
            build.verify_checksums(destination)
            receipt = json.loads((destination / "kernel-source.json").read_text())
            self.assertEqual(receipt["board"], board)
            self.assertEqual(receipt["commit"], report["commit"])
        self.assertEqual(prepares[0][0][0], prepares[1][0][0])
        self.assertNotEqual(prepares[0][0][1], prepares[1][0][1])
        self.assertTrue(records[0][1][1].endswith("device/j36-ultra/build-in-vm.sh"))
        self.assertEqual(records[0][1][-1], "--kernel-only")
        self.assertTrue(records[1][1][1].endswith("device/alcatel-9006w/build-diamond.py"))
        self.assertIn("--host", records[1][1])
        self.assertIn("--kernel-source", records[1][1])
        self.assertNotIn("--mali", records[1][1])

    def test_vm_arguments_keep_spaces_literal_and_do_not_forward_mac_paths(self):
        marker = self.root / "must-not-run"
        literal = f"file:///source with spaces/kernel.git?literal=$(touch '{marker}')"
        with patch.dict(os.environ, {"J36_UPDATE_KERNEL": "1", "J36_KERNEL_URL": literal,
                                     "J36_WORK_DIR": "/a host-only work path", "SOURCE_DATE_EPOCH": "1234",
                                     "J36_ARM_SYSROOT": "/a VM-side sysroot with spaces"}):
            args = self.args("j36-ultra", "--kernel-only")
            command = build.vm_worker_command(args, "/a remote run with spaces")
        self.assertEqual(command[command.index("--kernel-url") + 1], literal)
        self.assertIn("--update-kernel", command)
        self.assertIn("SOURCE_DATE_EPOCH=1234", command)
        self.assertIn("J36_ARM_SYSROOT=/a VM-side sysroot with spaces", command)
        self.assertEqual(command[command.index("--stage") + 1], "/home/ubuntu/j36-ultra-work")
        self.assertIn("/a remote run with spaces/Diamond/device/common/build.py", command)
        self.assertNotIn("/a host-only work path", command)
        self.assertFalse(any(item.startswith("J36_WORK_DIR=") for item in command))
        self.assertFalse(marker.exists())

    def test_alcatel_panel_selection_crosses_linux_and_vm_boundaries(self):
        self.assertEqual(self.args("alcatel-pixi7").panel, "preferred")
        with patch.dict(os.environ, {"ALCATEL_PANEL": "txd-boe"}):
            args = self.args("alcatel-pixi7", "--kernel-only")
            explicit = self.args("alcatel-pixi7", "--kernel-only", "--panel", "hx8279a")
        self.assertEqual(args.panel, "txd-boe")
        self.assertEqual(explicit.panel, "hx8279a")
        command = build.vm_worker_command(explicit, "/remote run with spaces")
        self.assertEqual(command.count("--panel"), 1)
        self.assertEqual(command[command.index("--panel") + 1], "hx8279a")
        self.capture(args)
        destination = self.root / "panel export"
        destination.mkdir()
        report = self.report(args)

        def command_run(command, **options):
            self.assertEqual(command.count("--panel"), 1)
            self.assertEqual(command[command.index("--panel") + 1], "txd-boe")
            self.alcatel_products(args, destination, report)

        with patch.object(build.kernel_source, "prepare", return_value=report), patch.object(build, "run", side_effect=command_run):
            build.linux_build(args, destination)

    def test_j36_full_release_keeps_mali_hook_and_packages_at_board_root(self):
        args = self.args("j36-ultra")
        args.stage.mkdir(parents=True)
        destination = self.root / "release staging"
        destination.mkdir()
        report = self.report(args)
        commands = []

        def command_run(command, **options):
            command = list(map(str, command))
            commands.append(command)
            if command[0] == "bash":
                self.assertEqual(command[-1], "--mali")
                artifacts = args.stage / "artifacts"
                artifacts.mkdir()
                for name in (*build.J36_KERNEL_FILES, *build.J36_RELEASE_FILES):
                    (artifacts / name).write_bytes(name.encode())
                # This matches the existing worker's inventory, which omits
                # the separately built debug example.
                build.write_checksums(artifacts)
                sums = artifacts / "SHA256SUMS"
                sums.write_text("".join(line + "\n" for line in sums.read_text().splitlines()
                                        if not line.endswith("  debug-hello")))
            else:
                self.assertTrue(command[1].endswith("device/j36-ultra/build-update.py"))
                self.assertEqual(command[2], str(destination))
                (destination / "boot.img").write_bytes(b"signed boot package")

        for name in ("mixos-debug.py", "mixos-media.py"):
            (self.repo / "tools").mkdir(exist_ok=True)
            (self.repo / "tools" / name).write_text("#!/usr/bin/env python3\n")
        examples = self.repo / "device/j36-ultra/examples/usb-debug"
        examples.mkdir(parents=True)
        for name in ("message.txt", "expected-result.txt"):
            (examples / name).write_text(name)
        with patch.object(build.kernel_source, "prepare", return_value=report), patch.object(build, "run", side_effect=command_run):
            build.linux_build(args, destination, loader_id="loader-sha")
        self.assertEqual(len(commands), 2)
        self.assertTrue((destination / "tools/mixos-debug").is_file())
        self.assertFalse((destination / "update").exists())
        build.verify_checksums(destination)

    def test_mac_transfers_use_unique_runs_and_check_source_receipts(self):
        args = self.args("j36-ultra", "--kernel-only")
        args.stage.mkdir(parents=True)
        calls = []
        report = dict(self.report(args), board=args.target)
        export = self.root / "mock VM export"
        export.mkdir()
        for name in build.J36_KERNEL_FILES:
            (export / name).write_bytes(name.encode())
        (export / "kernel-source.json").write_text(json.dumps(report))
        build.write_checksums(export)

        def fake_process(command, **options):
            command = list(map(str, command))
            calls.append(command)
            if command[:2] == ["multipass", "transfer"] and command[2].startswith(args.vm + ":"):
                with tarfile.open(command[3], "w:gz") as archive:
                    archive.add(export, arcname=".")
            return subprocess.CompletedProcess(command, 0)

        with patch.object(build.platform, "machine", return_value="x86_64"), patch.object(build.shutil, "which", return_value="/mock/multipass"), \
             patch.object(build, "source_archive", side_effect=lambda path, unused: path.write_bytes(b"source archive")), \
             patch.object(build.subprocess, "run", side_effect=fake_process):
            for count in range(2):
                destination = self.root / ("host result " + str(count))
                destination.mkdir()
                build.mac_build(args, destination)
                build.verify_checksums(destination)
        worker_calls = [call for call in calls if "--worker" in call]
        self.assertEqual(len(worker_calls), 2)
        paths = [next(value for value in call if value.endswith("/device/common/build.py")) for call in worker_calls]
        self.assertNotEqual(paths[0], paths[1])
        self.assertTrue(all(call[2] == "darkos-r36" for call in worker_calls))
        self.assertTrue(all("/home/ubuntu/diamond-work" in call for call in worker_calls))
        self.assertEqual(len([call for call in calls if "rm" in call]), 2)

    def test_alcatel_export_binds_capture_source_runtime_and_custom_image(self):
        args = self.args("alcatel-pixi7", "--output", str(self.repo / "build/package/alcatel-pixi7/custom.img"))
        self.capture(args)
        directory = self.root / "alcatel export"
        report = self.report(args)
        self.alcatel_products(args, directory, report)
        build.validate_alcatel_package(args, directory, report)
        metadata_path = directory / "custom.img.json"
        metadata = json.loads(metadata_path.read_text())
        for section, key, value in (("inputs", "stock_boot_sha256", "0" * 64),
                                    ("inputs", "kernel_origin", "captured-stock"),
                                    ("runtime", "kind", "usb-diagnostic")):
            modified = json.loads(json.dumps(metadata))
            modified[section][key] = value
            metadata_path.write_text(json.dumps(modified))
            with self.assertRaises(ValueError):
                build.validate_alcatel_package(args, directory, report)
        metadata_path.write_text(json.dumps(metadata))
        wrong_source = dict(report, commit="f" * 40)
        with self.assertRaisesRegex(ValueError, "source differs"):
            build.validate_alcatel_package(args, directory, wrong_source)

    def test_publication_preserves_previous_package_and_removes_stale_image_from_current(self):
        args = self.args("j36-ultra", "--kernel-only")
        staged = self.root / "ready"
        staged.mkdir()
        (staged / "zImage").write_bytes(b"fresh kernel")
        build.write_checksums(staged)
        args.package_dir.mkdir(parents=True)
        (args.package_dir / "boot.img").write_bytes(b"old boot")
        build.publish(staged, args.package_dir, args.stage)
        self.assertEqual((args.package_dir / "zImage").read_bytes(), b"fresh kernel")
        self.assertFalse((args.package_dir / "boot.img").exists())
        old = list((args.stage / "previous-packages").glob("*/boot.img"))
        self.assertEqual(len(old), 1)
        self.assertEqual(old[0].read_bytes(), b"old boot")

    def test_checksum_failure_preserves_current_package(self):
        args = self.args("j36-ultra")
        staged = self.root / "ready"
        staged.mkdir()
        (staged / "boot.img").write_bytes(b"fresh")
        build.write_checksums(staged)
        (staged / "boot.img").write_bytes(b"damaged")
        args.package_dir.mkdir(parents=True)
        (args.package_dir / "boot.img").write_bytes(b"current")
        with self.assertRaisesRegex(ValueError, "checksum mismatch"):
            build.publish(staged, args.package_dir, args.stage)
        self.assertEqual((args.package_dir / "boot.img").read_bytes(), b"current")

    def test_refresh_does_not_build_or_publish_a_board(self):
        with patch.object(build.kernel_source, "refresh", return_value={"branch": "linux-6.12.y", "version": "6.12.121", "commit": "a" * 40}) as refresh, \
             patch.object(build, "linux_build") as compile_board, patch.object(build, "publish") as publish:
            self.assertEqual(build.main(["kernel-refresh", "--host", "linux"]), 0)
        refresh.assert_called_once()
        compile_board.assert_not_called()
        publish.assert_not_called()

    def test_vm_archive_cannot_escape_export_directory(self):
        payload = self.root / "escape.tar.gz"
        with tarfile.open(payload, "w:gz") as archive:
            item = tarfile.TarInfo("../escaped")
            item.size = 3
            archive.addfile(item, io.BytesIO(b"bad"))
        destination = self.root / "extracted"
        destination.mkdir()
        with self.assertRaisesRegex(ValueError, "unsupported path"):
            build.safe_extract(payload, destination)
        self.assertFalse((self.root / "escaped").exists())


if __name__ == "__main__":
    unittest.main()
