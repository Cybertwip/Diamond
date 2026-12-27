# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Exercise board dispatch, VM argv and package publication without compiling."""
import importlib.util
from contextlib import redirect_stderr, redirect_stdout
import errno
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
        self.root = Path(self.temporary.name).resolve()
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
                "version": "6.12.121", "source_snapshot_bundled": False,
                "architecture": args.architecture, "kernel_arch": args.kernel_arch}

    def capture(self, args):
        # This fixture deliberately exercises the explicit legacy workflow.
        args.device = None
        args.capture = args.input_dir / "capture.json"
        args.board_input = args.capture
        args.capture.parent.mkdir(parents=True, exist_ok=True)
        args.capture.write_text(json.dumps({
            "boot": {"sha256": "b" * 64, "filename": "stock-boot.img"},
            "partitions": [{"name": "boot", "start_sector": 1000, "num_sectors": 100},
                           {"name": "system", "start_sector": 2000, "num_sectors": 200}],
            "disk_guid": "98101b32-bbe2-4bf2-a06e-2bb33d000c20", "disk_sectors": 10000,
            "device": {"programmer_sha256": build.hashlib.sha256(b"programmer").hexdigest()},
            "gpt": {"primary": {"start_sector": 0, "num_sectors": 34, "sha256": "1" * 64},
                    "backup": {"start_sector": 9967, "num_sectors": 33, "sha256": "2" * 64}}}))

    def alcatel_products(self, args, directory, report):
        directory.mkdir(parents=True, exist_ok=True)
        manifest = {"schema": "diamond.alcatel9006w.kernel-build.v1", "profile": "msm8916-mainline",
                    "arch": args.kernel_arch, "source": {"commit": report["commit"], "url": report["url"]},
                    "stock_boot_sha256": "b" * 64, "kernel": {"sha256": "c" * 64}, "kernel_release": "6.12.121-fixture"}
        path = directory / "kernel-build-manifest.json"
        path.write_text(json.dumps(manifest))
        if args.kernel_only:
            (directory / "zImage").write_bytes(b"compiled ARM kernel")
        else:
            image = directory / args.output_name
            image.write_bytes(b"compiled Diamond boot image".ljust(512, b"\0"))
            app_identity = {"board": args.target, "architecture": args.kernel_arch, "start_sector": "2000", "num_sectors": "200",
                            "filesystem_uuid": "12345678-1234-5678-1234-567812345678", "release_id": "d" * 64, "manifest_sha256": "e" * 64}
            (directory / "apps-runtime.conf").write_text("".join(f"{key}={value}\n" for key, value in sorted(app_identity.items())))
            runtime_config_sha = build.sha256(directory / "apps-runtime.conf")
            image.with_suffix(image.suffix + ".json").write_text(json.dumps({
                "sha256": build.sha256(image), "kernel_arch": args.kernel_arch, "runtime": {"kind": "diamond", "apps_mount_config_sha256": runtime_config_sha,
                                                          "apps_mount_mode": "ro,noload,nodev,nosuid"},
                "inputs": {"stock_boot_sha256": "b" * 64, "kernel_origin": "source-built",
                           "kernel_build_manifest_sha256": build.sha256(path)}}))
            (directory / "diamond-apps.img").write_bytes(b"apps".ljust(512, b"\0"))
            (directory / "prog_firehose.mbn").write_bytes(b"programmer")
            (directory / "firmware-version.txt").write_text("Diamond Alcatel fixture\n")
            capture = json.loads(args.capture.read_text())
            (directory / "apps-build.json").write_text(json.dumps({
                "schema": "diamond.alcatel9006w.apps.v1", "board": args.target,
                "architecture": args.architecture, "kernel_arch": args.kernel_arch,
                "image": {"filename": "diamond-apps.img", "sha256": build.sha256(directory / "diamond-apps.img"), "size_bytes": 512},
                "partition": capture["partitions"][1], "capture_sha256": build.sha256(args.capture),
                "disk_guid": capture["disk_guid"], "runtime_config_sha256": runtime_config_sha,
                "filesystem_uuid": app_identity["filesystem_uuid"], "release_id": app_identity["release_id"],
                "manifest_sha256": app_identity["manifest_sha256"], "kernel_sha256": "c" * 64,
                "kernel_release": "6.12.121-fixture"}))
        build.write_checksums(directory)

    def test_defaults_use_shared_source_and_vm_with_separate_board_paths(self):
        j36, alcatel = self.args("j36-ultra"), self.args("alcatel-pixi7")
        self.assertEqual(j36.kernel_url, alcatel.kernel_url)
        self.assertEqual(j36.kernel_branch, "linux-6.12.y")
        self.assertEqual(j36.kernel_branch, alcatel.kernel_branch)
        self.assertEqual(j36.cache, alcatel.cache)
        self.assertEqual(j36.vm, "diamond")
        self.assertEqual(j36.vm, alcatel.vm)
        self.assertNotEqual(j36.stage, alcatel.stage)
        self.assertEqual(j36.stage, self.repo / "build/stage/j36-ultra")
        self.assertEqual(j36.architecture, 32)
        self.assertEqual(j36.kernel_arch, "arm")
        self.assertEqual(j36.package_dir, self.repo / "build/package/arm/j36-ultra")
        self.assertEqual(alcatel.package_dir, self.repo / "build/package/arm/alcatel-pixi7")
        self.assertEqual(alcatel.reports_dir, self.repo / "build/stage/reports/arm/alcatel-pixi7")

    def test_reports_override_stays_separate_from_package_stage_and_inputs(self):
        reports = self.root / "separate reports"
        args = self.args("alcatel-pixi7", "--reports-dir", str(reports))
        self.assertEqual(args.reports_dir, reports)
        for forbidden in (args.package_dir, args.stage, args.input_dir, self.repo / "device", self.repo / "build/stage/reports/arm64/alcatel-pixi7"):
            with self.subTest(forbidden=forbidden), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                self.args("alcatel-pixi7", "--reports-dir", str(forbidden))

    def test_build_tree_separates_release_and_work_paths_before_creating_files(self):
        root = self.repo / "build"
        for flag, value in (("--package-dir", "stage/other/package/arm/j36-ultra"),
                            ("--package-dir", "package"), ("--reports-dir", "reports/arm/test"),
                            ("--reports-dir", "package/arm/logs"), ("--stage", "temporary"),
                            ("--stage", "package/scratch"), ("--work-root", "package/cache")):
            with self.subTest(flag=flag, value=value), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                self.args("j36-ultra", flag, str(root / value))
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.args("alcatel-pixi7", "--output", str(root / "stage/boot.img"))
        with patch.dict(os.environ, {"DIAMOND_KERNEL_CACHE": str(root / "package/kernel-cache")}), \
                redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.args("j36-ultra")
        self.assertFalse(root.exists())

    def test_build_tree_rejects_linked_stage_and_package(self):
        root = self.repo / "build"
        (root / "stage").mkdir(parents=True)
        (root / "package").symlink_to(root / "stage", target_is_directory=True)
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.args("j36-ultra")
        self.assertFalse(list((root / "stage").iterdir()))

    def test_architecture64_refusal_precedes_every_build_side_effect(self):
        board = "j36-ultra"
        for host in ("linux", "mac"):
            with self.subTest(board=board, host=host):
                error = io.StringIO()
                with patch.object(build.kernel_source, "prepare") as prepare, \
                     patch.object(build.kernel_source, "refresh") as refresh, \
                     patch.object(build.multipass_host, "ensure_vm") as vm, \
                     patch.object(build.host_tools, "prepare") as tools, \
                     patch.object(build, "run") as command, patch.object(Path, "mkdir") as mkdir, \
                     redirect_stderr(error), self.assertRaises(SystemExit) as stopped:
                    build.main([board, "--architecture", "64", "--host", host, "--kernel-only"])
                self.assertEqual(stopped.exception.code, 2)
                self.assertIn("cannot execute an ARM64 kernel", error.getvalue())
                prepare.assert_not_called()
                refresh.assert_not_called()
                vm.assert_not_called()
                tools.assert_not_called()
                command.assert_not_called()
                mkdir.assert_not_called()

    def test_architecture_cli_overrides_shared_then_make_environment(self):
        with patch.dict(os.environ, {"DIAMOND_ARCHITECTURE": "64", "ARCHITECTURE": "32"}):
            explicit = self.args("alcatel-pixi7", "--architecture", "32")
            self.assertEqual(explicit.architecture, 32)
            self.assertEqual(self.args("alcatel-pixi7").architecture, 64)
        with patch.dict(os.environ, {"DIAMOND_ARCHITECTURE": "32", "ARCHITECTURE": "64"}):
            self.assertEqual(self.args("j36-ultra").architecture, 32)
        with patch.dict(os.environ, {"ARCHITECTURE": "64"}), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.args("j36-ultra")
        with patch.dict(os.environ, {"DIAMOND_ARCHITECTURE": "arm64"}), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.args("alcatel-pixi7")

    def test_pixi_arm64_isolated_namespaces_and_worker(self):
        for board in ("alcatel-pixi7", "alcatel-9006w"):
            args = self.args(board, "--architecture", "64", "--jobs", "12")
            self.assertEqual(args.kernel_arch, "arm64")
            self.assertEqual(args.package_dir, self.repo / "build/package/arm64/alcatel-pixi7")
            self.assertEqual(args.stage, args.work_root / "boards/arm64/alcatel-pixi7")
            with patch.dict(os.environ, {"DIAMOND_WIN32": "1"}):
                command = build.vm_worker_command(args, "/remote")
            self.assertEqual(command[command.index("--architecture") + 1], "64")
            self.assertIn("DIAMOND_WIN32=1", command)
            self.assertIn(build.VM_ROOT + "/boards/arm64/alcatel-pixi7", command)

    def test_read_only_architecture_check_creates_nothing(self):
        with patch.object(Path, "mkdir") as mkdir, patch.object(build, "run") as command, \
             patch.object(build.kernel_source, "prepare") as prepare, redirect_stdout(io.StringIO()):
            self.assertEqual(build.main(["alcatel-pixi7", "--architecture", "32", "--check-architecture"]), 0)
        mkdir.assert_not_called()
        command.assert_not_called()
        prepare.assert_not_called()

    def test_refresh_uses_one_cache_for_both_architecture_selections(self):
        arm = self.args("kernel-refresh", "--architecture", "32")
        arm64 = self.args("kernel-refresh", "--architecture", "64")
        self.assertEqual(arm.cache, arm64.cache)
        self.assertEqual(arm.stage, arm64.stage)
        self.assertEqual(arm64.kernel_arch, "arm64")
        command = build.vm_worker_command(arm64, "/remote refresh")
        self.assertEqual(command[command.index("--architecture") + 1], "64")
        with patch.object(build.kernel_source, "refresh", return_value={"branch": "linux-6.12.y", "version": "6.12.121", "commit": "a" * 40}) as refresh, \
             patch.object(build, "linux_build") as compile_board, redirect_stdout(io.StringIO()):
            self.assertEqual(build.main(["kernel-refresh", "--architecture", "64", "--host", "linux"]), 0)
        refresh.assert_called_once()
        compile_board.assert_not_called()
        self.assertFalse((self.repo / "build/package/arm64").exists())

    def test_opposite_architecture_output_and_symlink_alias_are_rejected_without_writes(self):
        wrong = self.repo / "build/package/arm64/alcatel-pixi7"
        alias = self.root / "output alias"
        alias.symlink_to(wrong, target_is_directory=True)
        for options in (("--package-dir", str(wrong)), ("--package-dir", str(alias)),
                        ("--output", str(wrong / "boot.img"))):
            with self.subTest(options=options), patch.object(Path, "mkdir") as mkdir, \
                 redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                build.main(["alcatel-pixi7", "--architecture", "32", *options])
            mkdir.assert_not_called()
        self.assertFalse(wrong.exists())
        custom = self.args("alcatel-pixi7", "--package-dir", str(self.root / "custom output"))
        self.assertEqual(custom.package_dir, self.root / "custom output")

    def test_imported_source_receipt_must_match_target_architecture(self):
        args = self.args("j36-ultra")
        correct = dict(self.report(args), board=args.target)
        build.validate_source_receipt(args, correct)
        for changes in ({"architecture": 64, "kernel_arch": "arm64"}, {"architecture": "32"},
                        {"kernel_arch": "arm64"}, {"architecture": None}):
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, "target architecture"):
                build.validate_source_receipt(args, dict(correct, **changes))

    def test_make_architecture_variable_routes_flags_and_all_board_namespaces(self):
        targets = ("j36-ultra", "kernel", "alcatel-pixi7", "alcatel-kernel", "alcatel-diagnostic", "alcatel-ui", "firmware", "lk")
        for bits, kernel_arch in (("32", "arm"), ("64", "arm64")):
            result = subprocess.run(["make", "-f", str(REPO / "Makefile"), "-n", "ARCHITECTURE=" + bits, *targets],
                                    cwd=self.repo, env=dict(os.environ), text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('--architecture "' + bits + '"', result.stdout)
            self.assertIn('device/alcatel-9006w/build-diagnostic.py --architecture "' + bits + '"', result.stdout)
            self.assertIn("build/stage/reports/" + kernel_arch + "/alcatel-pixi7/ui/dashboard", result.stdout)
            self.assertIn("build/package/" + kernel_arch + "/j36-ultra/MVIIFlash.bin", result.stdout)
            self.assertIn("--check-architecture", result.stdout)
        # Exercise each shared-build recipe's first command. The independent
        # stock diagnostic builder validates architecture in its own parser;
        # its dispatch is checked above and its guard has dedicated tests.
        guard = self.repo / "build-device.sh"
        guard.write_text("#!/bin/sh\nprintf '%s\\n' \"$*\" >> \"$GUARD_LOG\"\nexit 42\n")
        log = self.root / "make guard.log"
        for target in (name for name in targets if name != "alcatel-diagnostic"):
            log.unlink(missing_ok=True)
            result = subprocess.run(["make", "-f", str(REPO / "Makefile"), "ARCHITECTURE=64", target],
                                    cwd=self.repo, env=dict(os.environ, GUARD_LOG=str(log)), text=True, capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(len(log.read_text().splitlines()), 1)
            self.assertIn("--architecture 64", log.read_text())
        self.assertFalse((self.repo / "build").exists())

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

    def test_macos_make_381_loses_job_count_in_makeflags(self):
        with patch.object(build.sys, "platform", "darwin"), patch.dict(os.environ, {"MAKELEVEL": "1"}), \
                patch.object(build.subprocess, "check_output") as parent, patch.object(build.os, "cpu_count", return_value=16):
            for option, count in (("-j12", 12), ("-j 4", 4), ("--jobs=6", 6), ("-j1", 1)):
                os.environ["MAKEFLAGS"] = " --jobserver-fds=3,4 -j" if count > 1 else ""
                parent.return_value = f"/usr/bin/make alcatel-pixi7 {option}"
                self.assertEqual(build.default_jobs("alcatel-pixi7"), count)
            parent.return_value = "/bin/sh build-device.sh -j6"
            self.assertEqual(build.default_jobs("j36-ultra"), 16)
            parent.side_effect = PermissionError()
            self.assertEqual(build.default_jobs("j36-ultra"), 16)
            os.environ["MAKEFLAGS"] = "-j7 --jobserver-auth=3,4"
            self.assertEqual(build.default_jobs("j36-ultra"), 7)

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

    def test_worker_limits_parallelism_to_allocated_cpus_and_preserves_lower_requests(self):
        with patch.object(build.os, "sched_getaffinity", return_value=set(range(12)), create=True):
            for target in build.BOARDS:
                for request, expected in ((16, 12), (12, 12), (3, 3)):
                    worker = build.parse_args([target, "--host", "linux", "--worker", "--jobs", str(request)])
                    self.assertEqual(worker.jobs, expected)
                    with patch.object(build.subprocess, "run") as child:
                        build.run(["builder"], env=build.job_environment(worker.jobs))
                    environment = child.call_args.kwargs["env"]
                    self.assertEqual(environment["MAKEFLAGS"], f"-j{expected}")
                    for key in ("DIAMOND_JOBS", "CARGO_BUILD_JOBS", "CMAKE_BUILD_PARALLEL_LEVEL", "GOMAXPROCS"):
                        self.assertEqual(environment[key], str(expected))

    def test_unlimited_or_malformed_makeflags_use_bounded_cpu_fallback(self):
        for flags in ("-j --jobserver-auth=3,4", "--jobs=0", "-j0", "unclosed'", "-- VAR=-j99"):
            with self.subTest(flags=flags), patch.dict(os.environ, {"MAKEFLAGS": flags}), patch.object(build.os, "cpu_count", return_value=192):
                self.assertEqual(build.default_jobs("alcatel-pixi7"), build.DEFAULT_MAX_JOBS)
        with patch.object(build.os, "cpu_count", return_value=None):
            self.assertEqual(build.default_jobs("j36-ultra"), 1)

    def test_board_workers_export_firmware_without_apps_or_verity(self):
        for board in build.BOARDS:
            with self.subTest(board=board):
                args = self.args(board, "--worker", "--board-only")
                self.capture(args)
                destination = args.stage / "export"
                destination.mkdir(parents=True)
                report = self.report(args)

                def compile_board(command, **kwargs):
                    self.assertIn("--board-only", command)
                    if board == "j36-ultra":
                        artifacts = args.stage / "artifacts"
                        artifacts.mkdir()
                        for name in build.J36_KERNEL_FILES + build.J36_BOARD_FILES:
                            (artifacts / name).write_bytes(name.encode())
                        build.write_checksums(artifacts)
                    else:
                        self.alcatel_products(args, destination, report)
                        for name in ("diamond-apps.img", "apps-runtime.conf", "apps-build.json"):
                            (destination / name).unlink()
                        path = destination / (args.output_name + ".json")
                        metadata = json.loads(path.read_text())
                        metadata["runtime"] = {"kind": "diamond", "apps_mount_config_sha256": None}
                        path.write_text(json.dumps(metadata))
                        build.write_checksums(destination)

                with patch.object(build.kernel_source, "prepare", return_value=report), \
                     patch.object(build, "ensure_veritysetup") as verity, \
                     patch.object(build, "run", side_effect=compile_board) as run:
                    build.linux_build(args, destination)
                run.assert_called_once()
                verity.assert_not_called()
                build.verify_checksums(destination)
                self.assertTrue((destination / "boot.img").is_file())
                self.assertFalse(any("apps" in path.name for path in destination.iterdir()))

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
                self.assertEqual(options["env"]["DIAMOND_ARCHITECTURE"], "32")
                self.assertEqual(options["env"]["DIAMOND_JOBS"], str(args.jobs))
                if board == "j36-ultra":
                    self.assertEqual(options["env"]["J36_MESA_JOBS"], str(args.jobs))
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
            self.assertEqual(receipt["architecture"], 32)
            self.assertEqual(receipt["kernel_arch"], "arm")
        self.assertEqual(prepares[0][0][0], prepares[1][0][0])
        self.assertNotEqual(prepares[0][0][1], prepares[1][0][1])
        self.assertTrue(records[0][1][1].endswith("device/j36-ultra/build-in-vm.sh"))
        self.assertEqual(records[0][1][-1], "--kernel-only")
        self.assertTrue(records[1][1][1].endswith("device/alcatel-9006w/build-diamond.py"))
        self.assertIn("--host", records[1][1])
        self.assertIn("--kernel-source", records[1][1])
        self.assertEqual(records[1][1][records[1][1].index("--architecture") + 1], "32")
        self.assertNotIn("--mali", records[1][1])

    def test_win32_default_and_explicit_overrides_reach_each_arm_apps_worker(self):
        for target in build.BOARDS:
            for supplied, expected in (
                ({}, "1"),
                ({"DIAMOND_WIN32": "0"}, "0"),
                ({"DIAMOND_WINE32": "0"}, "0"),
                ({"DIAMOND_WIN32": "1", "DIAMOND_WINE32": "0"}, "1"),
            ):
                with self.subTest(target=target, supplied=supplied), patch.dict(os.environ, supplied, clear=True):
                    args = self.args(target)
                    normal = build.vm_worker_command(args, "/remote")
                    self.assertIn(f"DIAMOND_WIN32={expected}", normal)
                    self.assertFalse(any(value.startswith("DIAMOND_WINE32=") for value in normal))
                    self.assertNotIn(f"DIAMOND_WIN32={expected}",
                                     build.vm_worker_command(self.args(target,"--kernel-only"),"/remote"))
        with patch.dict(os.environ, {"DIAMOND_WIN32": "yes"}, clear=True):
            with self.assertRaisesRegex(ValueError, "DIAMOND_WIN32 must be 0 or 1"):
                build.vm_worker_command(self.args("j36-ultra"), "/remote")

    def test_vm_arguments_keep_spaces_literal_and_do_not_forward_mac_paths(self):
        marker = self.root / "must-not-run"
        literal = f"file:///source with spaces/kernel.git?literal=$(touch '{marker}')"
        with patch.dict(os.environ, {"J36_UPDATE_KERNEL": "1", "J36_KERNEL_URL": literal,
                                     "J36_WORK_DIR": "/a host-only work path", "SOURCE_DATE_EPOCH": "1234",
                                     "J36_ARM_SYSROOT": "/a VM-side sysroot with spaces",
                                     "J36_APPS_IMAGE_MODE": "legacy"}):
            args = self.args("j36-ultra", "--kernel-only")
            command = build.vm_worker_command(args, "/a remote run with spaces")
        self.assertEqual(command[command.index("--kernel-url") + 1], literal)
        self.assertIn("--update-kernel", command)
        self.assertIn("SOURCE_DATE_EPOCH=1234", command)
        self.assertIn("J36_ARM_SYSROOT=/a VM-side sysroot with spaces", command)
        self.assertIn("J36_APPS_IMAGE_MODE=legacy", command)
        self.assertEqual(command[command.index("--architecture") + 1], "32")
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

    @patch.object(build, "ensure_veritysetup", return_value=None)
    def test_j36_full_release_keeps_mali_hook_and_packages_at_board_root(self, verifier):
        args = self.args("j36-ultra")
        args.stage.mkdir(parents=True)
        destination = self.root / "release staging"
        destination.mkdir()
        report = self.report(args)
        commands = []
        payload = args.stage / "release-feed/MVIIFlash.bin"
        payload.parent.mkdir()
        payload.write_bytes(b"source-built feed loader")
        feed_receipt = {"payload": {"sha256": build.sha256(payload)}}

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
                runtime = artifacts / "sd-root/opt/diamond/bin"
                runtime.mkdir(parents=True)
                (runtime / "diamond-shutdown").symlink_to("/bin/busybox")
            else:
                self.assertTrue(command[1].endswith("device/j36-ultra/build-update.py"))
                self.assertEqual(command[2], str(destination))
                self.assertEqual(command[-1], str(payload))
                (destination / "boot.img").write_bytes(b"signed boot package")
                (destination / "MVIIFlash.bin").write_bytes(payload.read_bytes())

        for name in ("diamond-debug.py", "diamond-media.py"):
            (self.repo / "tools").mkdir(exist_ok=True)
            (self.repo / "tools" / name).write_text("#!/usr/bin/env python3\n")
        examples = self.repo / "device/j36-ultra/examples/usb-debug"
        examples.mkdir(parents=True)
        for name in ("message.txt", "expected-result.txt"):
            (examples / name).write_text(name)
        with patch.object(build.kernel_source, "prepare", return_value=report), \
             patch.object(build, "verify_j36_feed", return_value=(payload, feed_receipt)), \
             patch.object(build, "run", side_effect=command_run):
            build.linux_build(args, destination, loader_id="loader-sha")
        self.assertEqual(len(commands), 2)
        self.assertTrue((destination / "tools/diamond-debug").is_file())
        self.assertFalse((destination / "update").exists())
        build.verify_checksums(destination)

    def test_mac_builds_reuse_locked_workspace_and_check_source_receipts(self):
        args = self.args("j36-ultra", "--kernel-only")
        args.stage.mkdir(parents=True)
        calls = []
        uploads = {}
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
            if command[1] == "transfer":
                source = Path(command[2])
                self.assertEqual(source.read_bytes(), b"source archive")
                self.assertNotIn(command[3], uploads)
                uploads[command[3]] = build.sha256(source)
            if "diamond-worker" in command:
                self.assertIn("flock", command)
                self.assertEqual(options["stdin"], subprocess.DEVNULL)
                index = command.index("diamond-worker")
                upload, digest = command[index + 4:index + 6]
                self.assertEqual(uploads[f"{args.vm}:{upload}"], digest)
                with tarfile.open(fileobj=options["stdout"], mode="w:gz") as archive:
                    archive.add(export, arcname=".")
            return subprocess.CompletedProcess(command, 0)

        with patch.object(build.platform, "machine", return_value="x86_64"), patch.object(build.shutil, "which", return_value="/mock/multipass"), \
             patch.object(build.multipass_host, "ensure_vm") as startup, \
             patch.object(build, "source_archive", side_effect=lambda path, unused, client_dir: path.write_bytes(b"source archive")), \
             patch.object(build.subprocess, "run", side_effect=fake_process):
            for count in range(2):
                destination = self.root / ("host result " + str(count))
                destination.mkdir()
                build.mac_build(args, destination)
                build.verify_checksums(destination)
            self.assertEqual(startup.call_count, 2)
            startup.assert_called_with(args.vm, args.jobs)
        probes = [call[6] for call in calls if "diamond-dependencies" in call]
        self.assertEqual(len(probes), 2)
        self.assertIn("mtools", build.VM_DEPENDENCIES)
        for probe in probes:
            self.assertIn("command -v mkfs.fat", probe)
            self.assertIn("command -v mmd", probe)
        worker_calls = [call for call in calls if "--worker" in call]
        self.assertEqual(len(worker_calls), 2)
        paths = [next(value for value in call if value.endswith("/device/common/build.py")) for call in worker_calls]
        self.assertEqual(paths[0], paths[1])
        self.assertTrue(all(call[2] == "diamond" for call in worker_calls))
        self.assertTrue(all("/home/ubuntu/diamond-work" in call for call in worker_calls))
        self.assertEqual(len(uploads), 2)
        for command in worker_calls:
            self.assertEqual(command[command.index("--no-fork") + 1], build.vm_workspace("j36-ultra", 32))
            self.assertIn("diamond-worker", command)

    def test_mac_failed_upload_or_worker_cleans_only_its_own_archive(self):
        args = self.args("alcatel-pixi7", "--board-only")
        args.stage.mkdir(parents=True)
        for failure in ("transfer", "diamond-worker"):
            calls = []

            def fake_process(command, **options):
                calls.append(command)
                if failure in command:
                    raise subprocess.CalledProcessError(19, command)
                return subprocess.CompletedProcess(command, 0)

            with self.subTest(failure=failure), patch.object(build.multipass_host, "ensure_vm"), \
                 patch.object(build, "source_archive", side_effect=lambda path, *args: path.write_bytes(b"test")), \
                 patch.object(build.subprocess, "run", side_effect=fake_process):
                with self.assertRaises(subprocess.CalledProcessError) as error:
                    build.mac_build(args, self.root / "unused")
                self.assertEqual(error.exception.returncode, 19)
                upload = next(call for call in calls if call[1] == "transfer")
                self.assertEqual(calls[-1], ["multipass", "exec", args.vm, "--", "rm", "-f", "--",
                                             upload[3].split(":", 1)[1]])
                self.assertEqual(any("diamond-worker" in call for call in calls), failure == "diamond-worker")

    def test_alcatel_arm64_package_binds_both_images_and_rejects_mixed_architecture(self):
        args = self.args("alcatel-pixi7", "--architecture", "64")
        self.capture(args)
        directory = self.root / "alcatel-64"
        report = self.report(args)
        self.alcatel_products(args, directory, report)
        build.validate_alcatel_package(args, directory, report)
        for filename in ("boot.img.json", "apps-build.json"):
            path = directory / filename
            metadata = json.loads(path.read_text())
            path.write_text(json.dumps(dict(metadata, kernel_arch="arm")))
            with self.assertRaisesRegex(ValueError, "architecture"):
                build.validate_alcatel_package(args, directory, report)
            path.write_text(json.dumps(metadata))

    def test_alcatel_export_binds_capture_source_runtime_and_custom_image(self):
        args = self.args("alcatel-pixi7", "--output", str(self.repo / "build/package/arm/alcatel-pixi7/custom.img"))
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

    def test_publication_discards_previous_package_and_removes_stale_image_from_current(self):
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
        self.assertFalse((args.stage / "previous-packages").exists())
        self.assertFalse(list(args.package_dir.parent.glob(".diamond-previous-*")))

    def test_worker_publication_failure_restores_previous_package(self):
        args = self.args("j36-ultra")
        staged = self.root / "ready"
        staged.mkdir()
        (staged / "boot.img").write_bytes(b"fresh")
        build.write_checksums(staged)
        args.package_dir.mkdir(parents=True)
        (args.package_dir / "boot.img").write_bytes(b"current")
        replace = os.replace

        def fail_install(source, destination):
            if Path(source).name.startswith("diamond-package-") and destination == args.package_dir:
                raise OSError("modeled install failure")
            return replace(source, destination)

        with patch.object(build.os, "replace", side_effect=fail_install), \
             self.assertRaisesRegex(OSError, "modeled install failure"):
            build.publish(staged, args.package_dir, args.stage)
        self.assertEqual((args.package_dir / "boot.img").read_bytes(), b"current")
        self.assertFalse((args.stage / "previous-packages").exists())
        self.assertFalse(list(args.package_dir.parent.glob(".diamond-previous-*")))

    def test_worker_publication_reuses_staged_image_on_same_filesystem(self):
        args = self.args("j36-ultra")
        with tempfile.TemporaryDirectory(dir=self.root) as temporary:
            staged = Path(temporary)
            image = staged / "diamond-apps.img"
            image.write_bytes(b"verified image")
            identity = image.stat()
            build.write_checksums(staged)
            with patch.object(build.shutil, "copytree", side_effect=AssertionError("extra image copy")):
                build.publish(staged, args.package_dir, args.stage)
        self.assertTrue(os.path.samestat(identity, (args.package_dir / image.name).stat()))
        build.verify_checksums(args.package_dir)

    def test_worker_publication_verifies_cross_device_copy_before_replacement(self):
        args = self.args("j36-ultra")
        staged = self.root / "ready"
        staged.mkdir()
        (staged / "diamond-apps.img").write_bytes(b"fresh")
        build.write_checksums(staged)
        args.package_dir.mkdir(parents=True)
        (args.package_dir / "boot.img").write_bytes(b"current")
        replace, copytree = os.replace, build.shutil.copytree

        def cross_device(source, destination):
            if source == staged:
                raise OSError(errno.EXDEV, "different filesystems")
            return replace(source, destination)

        def corrupt_copy(source, destination, **options):
            copytree(source, destination, **options)
            (destination / "diamond-apps.img").write_bytes(b"truncated")

        with patch.object(build.os, "replace", side_effect=cross_device):
            with patch.object(build.shutil, "copytree", side_effect=corrupt_copy), \
                 self.assertRaisesRegex(ValueError, "checksum mismatch"):
                build.publish(staged, args.package_dir, args.stage)
            self.assertEqual((args.package_dir / "boot.img").read_bytes(), b"current")
            self.assertFalse(list(args.package_dir.parent.glob("diamond-package-*")))
            build.publish(staged, args.package_dir, args.stage)
        build.verify_checksums(args.package_dir)
        self.assertFalse((args.package_dir / "boot.img").exists())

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

    def test_make_boards_and_apps_are_independent(self):
        def dry_run(*args):
            return subprocess.check_output(
                ["make", "-f", str(REPO / "Makefile"), "-n", "-j16", *args],
                cwd=self.repo, text=True)

        for board in (*build.BOARDS, "joinet-j13"):
            with self.subTest(board=board):
                commands = dry_run(board)
                self.assertNotIn("tablet_apps.py", commands)
                self.assertNotIn("build-apps.py", commands)
                self.assertNotIn("--apps ", commands)
                paired = dry_run(board, "WITH_APPS=1")
                if board in build.BOARDS:
                    self.assertIn("--board-only", commands)
                    self.assertNotIn("--board-only", paired)
                else:
                    self.assertIn("build-apps.py", paired)
                    self.assertIn("--apps ", paired)
        apps = dry_run("apps")
        self.assertIn("device/common/tablet_apps.py", apps)
        self.assertNotIn("build-device.sh", apps)
        self.assertNotIn("build-initramfs.py", apps)

    def test_board_only_worker_skips_vault_and_all_app_clients(self):
        (self.repo / "apps/neogeo").mkdir(parents=True)
        (self.repo / "apps/neogeo/unused").touch()
        (self.root / "diamond-vault").write_bytes(b"vault")
        payload = self.root / "source.tar.gz"
        for board in build.BOARDS:
            args = self.args(board, "--board-only")
            command = build.vm_worker_command(args, "/remote")
            self.assertIn("--board-only", command)
            self.assertFalse(any("_CLIENT=" in s for s in command))
            with patch.object(build, "capture_files", return_value={}):
                build.source_archive(payload, args, self.root)
            with tarfile.open(payload) as archive:
                self.assertNotIn("inputs/diamond-vault", archive.getnames())
                self.assertFalse(any(name.startswith("Diamond/apps/") for name in archive.getnames()))

    def test_vm_board_cache_miss_has_prebuilt_app_clients(self):
        from types import SimpleNamespace
        ota = self.root / "diamond-ota"
        ota.write_bytes(b"updater")
        (self.root / "diamond-vault").write_bytes(b"vault")
        (self.root / "neogeo").write_bytes(b"store")
        payload = self.root / "source.tar.gz"
        build.source_archive(payload, self.args("j36-ultra"), self.root)
        with tarfile.open(payload) as archive:
            self.assertEqual(archive.extractfile("inputs/diamond-ota").read(), b"updater")
            self.assertEqual(archive.extractfile("inputs/neogeo").read(), b"store")
            self.assertEqual(archive.extractfile("inputs/diamond-vault").read(), b"vault")
        workers = [self.args(board) for board in build.BOARDS]
        workers += [SimpleNamespace(target=target, architecture=bits, vm="diamond", jobs=3)
                    for target, bits in (("joinet-j13", 32), ("apps", 32), ("apps", 64))]
        for args in workers:
            command = build.vm_worker_command(args, "/remote")
            self.assertIn("DIAMOND_OTA_CLIENT=/remote/inputs/diamond-ota", command)
            self.assertIn("DIAMOND_NEOGEO_CLIENT=/remote/inputs/neogeo", command)
            self.assertIn("DIAMOND_VAULT_CLIENT=/remote/inputs/diamond-vault", command)
        for board in build.BOARDS:
            command = build.vm_worker_command(self.args(board, "--kernel-only"), "/remote")
            self.assertFalse(any("_CLIENT=" in arg for arg in command))

    def test_vm_archive_selects_one_box_source_by_target_architecture(self):
        from types import SimpleNamespace
        for directory in ("box86", "box64"):
            src = self.repo / "apps" / directory
            src.mkdir(parents=True)
            (src / "CMakeLists.txt").write_text(directory)
        for bits, expected in ((32, "box86"), (64, "box64")):
            payload = self.root / f"source-{bits}.tar.gz"
            build.source_archive(payload, SimpleNamespace(target="j36-ultra", architecture=bits))
            with tarfile.open(payload) as archive:
                self.assertEqual([n for n in archive.getnames() if n.startswith("Diamond/apps/box")],
                                 [f"Diamond/apps/{expected}/CMakeLists.txt"])

    def test_source_archive_skips_only_obsolete_opensles_hashgen_link(self):
        from types import SimpleNamespace
        source = self.repo / "apps/libopensles-standalone"
        (source / "libopensles").mkdir(parents=True)
        (source / "tools/hashgen").mkdir(parents=True)
        (source / "include").mkdir()
        (source / "libopensles/OpenSLESUT.h").write_text("header")
        (source / "libopensles/IID_to_MPH.c").write_text("generated table")
        (source / "include/OpenSLESUT.h").symlink_to("../libopensles/OpenSLESUT.h")
        (source / "tools/hashgen/interfaces.c").symlink_to("../../libopensles/interfaces.c")
        payload = self.root / "source.tar.gz"
        build.source_archive(payload, SimpleNamespace(target="j36-ultra"))
        prefix = "Diamond/apps/libopensles-standalone/"
        with tarfile.open(payload) as archive:
            self.assertNotIn(prefix + "tools/hashgen/interfaces.c", archive.getnames())
            self.assertIn(prefix + "libopensles/IID_to_MPH.c", archive.getnames())
            link = archive.getmember(prefix + "include/OpenSLESUT.h")
            self.assertTrue(link.issym())
            self.assertEqual(link.linkname, "../libopensles/OpenSLESUT.h")

    def test_source_archive_rejects_missing_required_header_and_external_link(self):
        from types import SimpleNamespace
        source = self.repo / "apps/libopensles-standalone"
        source.mkdir(parents=True)
        link = source / "required.h"
        link.symlink_to("missing.h")
        args = SimpleNamespace(target="j36-ultra")
        payload = self.root / "source.tar.gz"
        with self.assertRaises(FileNotFoundError):
            build.source_archive(payload, args)
        link.unlink()
        external = self.root / "external.h"
        external.write_text("not a vendored source")
        link.symlink_to(os.path.relpath(external, source))
        with self.assertRaisesRegex(ValueError, "Unsafe vendored source symlink"):
            build.source_archive(payload, args)

    def test_vm_source_archive_keeps_art_product_makefiles_not_cargo_output(self):
        from types import SimpleNamespace
        art = Path("apps/art_standalone/build/target/product")
        included = [art / "AndroidProducts.mk", art / "full.mk"]
        excluded = [Path("device/j36-ultra/rust/target/release/dashboard"),
                    Path("apps/openxcloud/target/debug/cache"),
                    art / "__pycache__/stale.pyc"]
        for path in included + excluded:
            target = self.repo / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes((REPO / path).read_bytes() if path in included else b"generated output")
        for board in ("alcatel-pixi7", "j36-ultra"):
            with self.subTest(board=board), patch.object(build, "capture_files", return_value={}):
                payload = self.root / (board + ".tar.gz")
                build.source_archive(payload, SimpleNamespace(target=board))
                with tarfile.open(payload) as archive:
                    for path in included:
                        member = archive.extractfile("Diamond/" + path.as_posix())
                        self.assertEqual(member.read(), (REPO / path).read_bytes())
                    for path in excluded:
                        self.assertNotIn("Diamond/" + path.as_posix(), archive.getnames())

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

    def j36_artifacts(self, directory):
        directory.mkdir(parents=True)
        for name in (*build.J36_KERNEL_FILES, *build.J36_RELEASE_FILES):
            (directory / name).write_bytes(name.encode())
        build.write_checksums(directory)
        sums = directory / "SHA256SUMS"
        sums.write_text("".join(line + "\n" for line in sums.read_text().splitlines()
                                if not line.endswith("  debug-hello")))

    @patch.object(build, "ensure_veritysetup", return_value=None)
    def test_j36_worker_exports_only_leaf_files_with_symlinked_runtime_staging(self, verifier):
        args = self.args("j36-ultra", "--worker")
        destination = self.root / "worker export"
        destination.mkdir()
        report = self.report(args)
        artifacts = args.stage / "artifacts"

        def compile_worker(command, **options):
            self.j36_artifacts(artifacts)
            runtime = artifacts / "sd-root/opt/diamond/bin"
            runtime.mkdir(parents=True)
            (runtime / "diamond-shutdown").symlink_to("/bin/busybox")
            (runtime / "external").symlink_to(self.root)
            (artifacts / "old-diagnostic.img").write_bytes(b"keep in work directory")

        with patch.object(build.kernel_source, "prepare", return_value=report), \
             patch.object(build, "run", side_effect=compile_worker):
            build.linux_build(args, destination)
        self.assertEqual({p.name for p in destination.iterdir()},
                         set(build.J36_KERNEL_FILES + build.J36_RELEASE_FILES) | {"kernel-source.json", "ctw-version.txt", "SHA256SUMS"})
        build.verify_checksums(destination)
        self.assertEqual(build.verify_j36_artifacts(destination),
                         build.J36_KERNEL_FILES + build.J36_RELEASE_FILES)
        (destination / build.update_package.VERSION_FILE).write_text("tampered\n")
        with self.assertRaisesRegex(ValueError, r"checksum mismatch: ctw-version\.txt"):
            build.verify_j36_artifacts(destination)
        self.assertTrue((artifacts / "sd-root/opt/diamond/bin/diamond-shutdown").is_symlink())
        self.assertEqual((artifacts / "old-diagnostic.img").read_bytes(), b"keep in work directory")

    def test_j36_artifact_inventory_rejects_stale_or_unexpected_entries(self):
        artifacts = self.root / "artifacts"
        self.j36_artifacts(artifacts)
        inventory = artifacts / "SHA256SUMS"
        good = inventory.read_text()
        for name, content, reason in (
            ("parent traversal", good + "a" * 64 + "  ../secret\n", "unexpected"),
            ("runtime entry", good + "a" * 64 + "  sd-root/bin/diamond-shutdown\n", "unexpected"),
            ("duplicate", good + good.splitlines()[0] + "\n", "duplicate"),
            ("missing boot", "\n".join(line for line in good.splitlines() if not line.endswith("  boot.img")), "incomplete"),
            ("bad hash", good.replace(build.sha256(artifacts / "boot.img"), "f" * 64), "checksum mismatch"),
        ):
            with self.subTest(name=name):
                inventory.write_text(content)
                with self.assertRaisesRegex(ValueError, reason):
                    build.verify_j36_artifacts(artifacts)
        inventory.write_text(good)
        build.verify_j36_artifacts(artifacts)

    def test_j36_actual_artifacts_and_published_packages_still_reject_links_and_specials(self):
        artifacts = self.root / "artifacts"
        self.j36_artifacts(artifacts)
        saved = self.root / "saved boot"
        (artifacts / "boot.img").rename(saved)
        (artifacts / "boot.img").symlink_to(saved)
        with self.assertRaisesRegex(ValueError, "regular file"):
            build.verify_j36_artifacts(artifacts)
        (artifacts / "boot.img").unlink()
        os.mkfifo(artifacts / "boot.img")
        with self.assertRaisesRegex(ValueError, "regular file"):
            build.verify_j36_artifacts(artifacts)
        (artifacts / "boot.img").unlink()
        saved.rename(artifacts / "boot.img")
        (artifacts / "unexpected-link").symlink_to(self.root)
        with self.assertRaisesRegex(ValueError, "link or special"):
            build.verify_checksums(artifacts)
        alias = self.root / "artifact alias"
        alias.symlink_to(artifacts, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "regular directory"):
            build.verify_j36_artifacts(alias)

    def test_kernel_only_export_ignores_old_release_inventory_but_requires_regular_kernel(self):
        artifacts = self.root / "artifacts"
        self.j36_artifacts(artifacts)
        (artifacts / "SHA256SUMS").write_text("old release inventory is not used\n")
        self.assertEqual(build.verify_j36_artifacts(artifacts, kernel_only=True), build.J36_KERNEL_FILES)
        (artifacts / "zImage").unlink()
        (artifacts / "zImage").symlink_to(artifacts / "boot.img")
        with self.assertRaisesRegex(ValueError, "regular file"):
            build.verify_j36_artifacts(artifacts, kernel_only=True)

    def test_build_children_receive_selected_jobs_without_dead_jobserver_descriptors(self):
        environment = dict(os.environ, MAKEFLAGS=" --jobserver-fds=3,4 -j", MFLAGS="-j",
                           MAKELEVEL="1", MAKEOVERRIDES="J36_JOBS=16", CARGO_MAKEFLAGS="--jobserver-auth=3,4",
                           CARGO_BUILD_JOBS="16", J36_JOBS="16", PATH="/tool chain/bin")
        with patch.object(build.subprocess, "run", return_value=subprocess.CompletedProcess([], 0)) as child:
            build.run(["example", "literal path"], env=environment)
        passed = child.call_args.kwargs["env"]
        for name in ("MAKEFLAGS", "MFLAGS", "MAKELEVEL", "MAKEOVERRIDES", "CARGO_MAKEFLAGS"):
            self.assertNotIn(name, passed)
        self.assertEqual(passed["CARGO_BUILD_JOBS"], "16")
        self.assertEqual(passed["J36_JOBS"], "16")
        self.assertIn("MAKEFLAGS", environment)

    def test_vm_worker_builds_and_verifies_in_its_private_export(self):
        with patch.object(build, "VM_ROOT", str(self.root / "worker")):
            export = Path(build.vm_workspace("j36-ultra", 32)) / "export"
            export.parent.mkdir(parents=True)
            args = self.args("j36-ultra", "--worker", "--kernel-only", "--package-dir", str(export))

            def assemble(worker, destination, loader_id):
                self.assertEqual(destination, export)
                self.assertFalse(list(worker.stage.glob("package-run-*")))
                (destination / "zImage").write_bytes(b"kernel")
                build.write_checksums(destination)

            with patch.object(build, "parse_args", return_value=args), \
                 patch.object(build, "linux_build", side_effect=assemble), \
                 patch.object(build, "verify_checksums", wraps=build.verify_checksums) as verify:
                self.assertEqual(build.main(), 0)
                verify.assert_called_once_with(export)
                # A stale or concurrently created export must never be overlaid.
                self.assertNotEqual(build.main(), 0)
            self.assertEqual((export / "zImage").read_bytes(), b"kernel")

    def test_normal_build_prepares_host_tools_and_runtime_but_worker_never_builds_host_tools(self):
        for board in build.BOARDS:
            for worker in (False, True):
                with self.subTest(board=board, worker=worker):
                    args = self.args(board, *(('--worker',) if worker else ()))
                    calls = []
                    with patch.object(build, "parse_args", return_value=args), \
                         patch.object(build, "capture_files", side_effect=lambda *a, **k: calls.append("capture")), \
                         patch.object(build.host_tools, "prepare", side_effect=lambda *a: calls.append("tools")), \
                         patch.object(build, "prepare_alcatel_runtime", side_effect=lambda *a: calls.append("runtime")), \
                         patch.object(build, "prepare_j36_host", return_value="loader") as loader, \
                         patch.object(build, "linux_build", side_effect=lambda *a: calls.append("build")), \
                         patch.object(build, "publish", side_effect=lambda *a: calls.append("publish")), \
                         patch.object(build, "publish_release", side_effect=lambda *a: calls.append("publish")):
                        self.assertEqual(build.main(), 0)
                    self.assertEqual(calls.count("tools"), 0 if worker else 1)
                    self.assertEqual(calls.count("runtime"), 1 if board == "alcatel-pixi7" else 0)
                    self.assertEqual(calls[-2:], ["build", "publish"])
                    self.assertEqual(loader.call_count, 1 if board == "j36-ultra" and not worker else 0)
                    if board == "alcatel-pixi7":
                        self.assertEqual(calls[0], "capture")
                        self.assertLess(calls.index("runtime"), calls.index("build"))

    def test_alcatel_runtime_preparation_preserves_explicit_inputs_and_capture_filename(self):
        for options, explicit in (((), False), (("--busybox", str(self.root / "custom runtime")), True)):
            args = self.args("alcatel-pixi7", "--capture", str(self.root / "capture/capture.json"), *options)
            args.capture.parent.mkdir(parents=True, exist_ok=True)
            args.capture.write_text(json.dumps({"boot": {"filename": "measured-stock.img"}}))
            with patch.object(build, "run") as command:
                build.prepare_alcatel_runtime(args)
            argv = list(map(str, command.call_args.args[0]))
            self.assertEqual(argv[argv.index("--stock-boot") + 1], str(args.capture.parent / "measured-stock.img"))
            self.assertEqual(argv[argv.index("--output") + 1], str(args.busybox))
            self.assertEqual("--check-existing" in argv, explicit)
        args = self.args("alcatel-pixi7", "--kernel-only")
        with patch.object(build, "run") as command:
            build.prepare_alcatel_runtime(args)
        command.assert_not_called()

    def test_failed_runtime_preparation_never_builds_or_publishes_board(self):
        args = self.args("alcatel-pixi7")
        with patch.object(build, "parse_args", return_value=args), \
             patch.object(build, "capture_files"), patch.object(build.host_tools, "prepare"), \
             patch.object(build, "prepare_alcatel_runtime", side_effect=ValueError("runtime was preserved")), \
             patch.object(build, "linux_build") as compile_board, patch.object(build, "publish_release") as publish, \
             redirect_stderr(io.StringIO()):
            self.assertEqual(build.main(), 1)
        compile_board.assert_not_called()
        publish.assert_not_called()


if __name__ == "__main__":
    unittest.main()
