# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Portable package layout, capture binding and paired publication rollback."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_common_build import build


class ReleasePublicationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="release publication ")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.repo = self.root / "checkout"
        self.repo.mkdir()
        self.repo_patch = patch.object(build, "REPO", self.repo)
        self.repo_patch.start()
        self.addCleanup(self.repo_patch.stop)
        self.env_patch = patch.dict(os.environ, {"PATH": os.environ["PATH"], "HOME": str(self.root)}, clear=True)
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)

    def fixture(self, board, kernel_only=False):
        args = build.parse_args([board, "--host", "linux", "--jobs", "2", *(("--kernel-only",) if kernel_only else ()),
                                 *(("--capture", str(self.root / "legacy-input/capture.json")) if board == "alcatel-pixi7" else ())])
        args.stage.mkdir(parents=True, exist_ok=True)
        staged = args.stage / "complete-export"
        staged.mkdir()
        source = {"schema": "diamond.kernel-source.v1", "board": board, "architecture": 32, "kernel_arch": "arm",
                  "kernel_only": kernel_only, "url": args.kernel_url, "branch": args.kernel_branch,
                  "commit": "a" * 40, "version": "6.12.121"}
        (staged / "kernel-source.json").write_text(json.dumps(source))
        (staged / "kernel.config").write_text("CONFIG_ARM=y\n")
        (staged / "zImage").write_bytes(b"kernel fixture")
        if not kernel_only:
            (staged / "boot.img").write_bytes(b"boot fixture".ljust(512, b"\0"))
            (staged / "diamond-apps.img").write_bytes(b"filesystem fixture".ljust(1024, b"\0"))
            (staged / "firmware-version.txt").write_text("Diamond fixture\n")
            (staged / "apps-image.json").write_text('{"image_bytes":1024}\n')
            if board == "j36-ultra":
                (staged / "apps-image.json").write_text(json.dumps({
                    "image_bytes": 1024, "image_sha256": build.sha256(staged / "diamond-apps.img"),
                    "board": "diamond-tablet", "architecture": "arm",
                }))
                for name in ("MVIIFlash.bin", "diamond-lk.img", "update.ctw"):
                    data = name.encode()
                    if name == "diamond-lk.img":
                        data = data.ljust(512, b"\0")
                    (staged / name).write_bytes(data)
                (staged / "tools").mkdir()
                (staged / "tools/diamond-debug").write_text("#!/usr/bin/env python3\n")
            else:
                (staged / "prog_firehose.mbn").write_bytes(b"programmer fixture")
                capture = {
                    "disk_guid": "98101b32-bbe2-4bf2-a06e-2bb33d000c20", "disk_sectors": 10000,
                    "device": {"programmer_sha256": build.sha256(staged / "prog_firehose.mbn")},
                    "partitions": [{"name": "boot", "start_sector": 1000, "num_sectors": 100},
                                   {"name": "system", "start_sector": 2000, "num_sectors": 200}],
                    "gpt": {"primary": {"start_sector": 0, "num_sectors": 34, "sha256": "1" * 64},
                            "backup": {"start_sector": 9967, "num_sectors": 33, "sha256": "2" * 64}}}
                args.capture.parent.mkdir(parents=True)
                args.capture.write_text(json.dumps(capture))
                identity = {"board": board, "architecture": "arm", "start_sector": "2000", "num_sectors": "200",
                            "filesystem_uuid": "12345678-1234-5678-1234-567812345678", "release_id": "d" * 64, "manifest_sha256": "e" * 64}
                (staged / "apps-runtime.conf").write_text("".join(f"{key}={value}\n" for key, value in sorted(identity.items())))
                config_sha = build.sha256(staged / "apps-runtime.conf")
                (staged / "boot.img.json").write_text(json.dumps({"runtime": {
                    "apps_mount_config_sha256": config_sha, "apps_mount_mode": "ro,noload,nodev,nosuid"}}))
                (staged / "kernel-build-manifest.json").write_text(json.dumps({"kernel": {"sha256": "c" * 64},
                                                                            "kernel_release": "6.12.121-fixture"}))
                (staged / "apps-build.json").write_text(json.dumps({
                    "schema": "diamond.alcatel9006w.apps.v1", "board": board, "architecture": 32, "kernel_arch": "arm",
                    "capture_sha256": build.sha256(args.capture), "disk_guid": capture["disk_guid"],
                    "partition": capture["partitions"][1], "runtime_config_sha256": config_sha,
                    "filesystem_uuid": identity["filesystem_uuid"], "release_id": identity["release_id"],
                    "manifest_sha256": identity["manifest_sha256"], "kernel_sha256": "c" * 64,
                    "kernel_release": "6.12.121-fixture", "image": {
                        "filename": "diamond-apps.img", "sha256": build.sha256(staged / "diamond-apps.img"), "size_bytes": 1024}}))
                (staged / "rawprogram0.xml").write_text('<data><program filename="boot.img"/></data>\n')
        build.write_checksums(staged)
        return args, staged

    def test_board_only_publication_leaves_separate_apps_untouched(self):
        for board in build.BOARDS:
            with self.subTest(board=board):
                args, staged = self.fixture(board)
                args.board_only = True
                for name in ("diamond-apps.img", "apps-image.json", "apps-build.json", "apps-runtime.conf", "update.ctw"):
                    (staged / name).unlink(missing_ok=True)
                if board == "alcatel-pixi7":
                    (staged / "boot.img.json").write_text('{"runtime":{"apps_mount_config_sha256":null}}')
                (staged / "ctw-version.txt").write_text("42\n")
                build.write_checksums(staged)
                shared = args.package_dir.parent / "apps.img"
                shared.parent.mkdir(parents=True, exist_ok=True)
                shared.write_bytes(b"independent release")
                with patch.object(build.update_package, "signing_enabled", return_value=True), \
                     patch.object(build.update_package, "sign_boot") as sign_boot, \
                     patch.object(build.update_package, "sign_apps") as sign_apps:
                    build.publish_release(args, staged)
                sign_boot.assert_called_once()
                self.assertEqual(sign_boot.call_args.args[1:], (32, board))
                sign_apps.assert_not_called()
                manifest = json.loads((args.package_dir / "release.json").read_text())
                self.assertEqual(manifest["role"], "board-only")
                self.assertIn("diamond", manifest["images"])
                self.assertNotIn("apps", manifest["images"])
                self.assertEqual(shared.read_bytes(), b"independent release")
                self.assertFalse((shared.parent / ".apps.lock").exists())
                build.verify_checksums(args.package_dir)

    def test_both_boards_publish_clean_portable_packages_and_hash_bound_reports(self):
        for board in build.BOARDS:
            with self.subTest(board=board):
                args, staged = self.fixture(board)
                build.publish_release(args, staged)
                expected = {"boot.img", "firmware-version.txt", "SHA256SUMS", "release.json"}
                self.assertTrue((args.package_dir.parent / "apps.img").is_file())
                self.assertFalse((args.package_dir.parent / ".apps.lock").exists())
                self.assertTrue((self.repo / "build/stage/locks/arm/apps.lock").is_file())
                self.assertEqual(list((self.repo / "build/stage/publish").iterdir()), [])
                self.assertFalse((args.package_dir / "boot.img").samefile(staged / "boot.img"))
                expected |= {"MVIIFlash.bin", "diamond-lk.img", "update.ctw"} if board == "j36-ultra" else {"prog_firehose.mbn"}
                self.assertEqual({p.name for p in args.package_dir.iterdir()}, expected)
                self.assertTrue(all(p.is_file() for p in args.package_dir.iterdir()))
                self.assertTrue((args.reports_dir / "kernel.config").is_file())
                self.assertTrue((args.reports_dir / "kernel-source.json").is_file())
                self.assertFalse((args.reports_dir / "boot.img").exists())
                manifest = json.loads((args.package_dir / "release.json").read_text())
                self.assertEqual(manifest["schema"], "diamond.flash-package.v1")
                self.assertEqual((manifest["board"], manifest["architecture"], manifest["kernel_arch"]), (board, 32, "arm"))
                self.assertEqual(manifest["reports_sha256"], build.sha256(args.reports_dir / "SHA256SUMS"))
                binding = json.loads((args.reports_dir / "release-binding.json").read_text())
                self.assertEqual(binding["release_id"], manifest["release_id"])
                for image in manifest["images"].values():
                    root = args.package_dir.parent if image["filename"] == "apps.img" else args.package_dir
                    self.assertEqual(image["sha256"], build.sha256(root / image["filename"]))
                    self.assertEqual(image["sector_size"], 512)
                if board == "j36-ultra":
                    self.assertEqual(manifest["images"]["diamond"]["start_sector"], 64000)
                    self.assertEqual(manifest["images"]["apps"]["start_sector"], 163840)
                    self.assertEqual(manifest["images"]["apps"]["partition_sectors"], 2457600)
                    self.assertEqual(manifest["images"]["apps"]["partition"], "ANDROID")
                    self.assertEqual(manifest["images"]["splash"]["partition"], "UBOOT")
                    self.assertEqual(manifest["images"]["splash"]["filename"], "diamond-lk.img")
                else:
                    self.assertEqual(manifest["images"]["apps"]["filename"], "apps.img")
                    self.assertEqual(manifest["images"]["apps"]["partition"], "system")
                    self.assertEqual(manifest["images"]["apps"]["start_sector"], 2000)
                    self.assertEqual(manifest["layout"]["gpt_backup"]["start_sector"], 9967)
                    self.assertEqual(manifest["loader"]["read_mode"], "direct")
                    self.assertFalse((args.package_dir / "rawprogram0.xml").exists())
                build.verify_checksums(args.package_dir)
                build.verify_checksums(args.reports_dir)
                # The published files do not alias the mutable build stage.
                (staged / "boot.img").write_bytes(b"changed staging data")
                build.verify_checksums(args.package_dir)

    def test_shared_abi_publication_and_reuse(self):
        args, staged = self.fixture("alcatel-pixi7")
        for arch, bits in (("arm", 32), ("arm64", 64)):
            args.kernel_arch, args.architecture = arch, bits
            args.package_dir = self.repo / "build/package" / arch / args.target
            args.reports_dir = self.repo / "build/stage/reports" / arch / args.target
            config = staged / "apps-runtime.conf"
            config.write_text(config.read_text().replace("architecture=arm\n", f"architecture={arch}\n"))
            for filename in ("kernel-source.json", "apps-build.json", "boot.img.json"):
                path = staged / filename
                data = json.loads(path.read_text())
                if filename == "boot.img.json":
                    data["runtime"]["apps_mount_config_sha256"] = build.sha256(config)
                else:
                    data.update(architecture=bits, kernel_arch=arch)
                    if filename == "apps-build.json":
                        data["runtime_config_sha256"] = build.sha256(config)
                path.write_text(json.dumps(data))
            build.write_checksums(staged)
            build.publish_release(args, staged)
            shared = args.package_dir.parent / "apps.img"
            checksum = shared.with_name("apps.img.sha256")
            self.assertEqual(checksum.read_text(), f"{build.sha256(shared)}  apps.img\n")
            checksum.unlink()
            inode = shared.stat().st_ino
            build.publish_release(args, staged)
            self.assertEqual(shared.stat().st_ino, inode)
            self.assertEqual(checksum.read_text(), f"{build.sha256(shared)}  apps.img\n")
            self.assertEqual(shared.read_bytes(), (staged / "diamond-apps.img").read_bytes())
            self.assertFalse((args.package_dir / "diamond-apps.img").exists())
        self.assertFalse((self.repo / "build/package/arm/apps.img").samefile(shared))

    def test_unrelated_apps_checksum_or_link_prevents_replacement(self):
        image = self.root / "apps.img"
        image.write_bytes(b"old")
        source = self.root / "new"
        source.write_bytes(b"new")
        notes = self.root / "notes"
        notes.write_text("keep this file")
        checksum = self.root / "apps.img.sha256"
        checksum.write_text(notes.read_text())
        for linked in (False, True):
            if linked:
                checksum.unlink()
                checksum.symlink_to(notes)
            with self.assertRaisesRegex(ValueError, "unrecognized apps checksum"):
                build.release_package.publish_shared_image(source, image, build.sha256(source))
            self.assertEqual(image.read_bytes(), b"old")
            self.assertEqual(checksum.read_text(), "keep this file")
            self.assertEqual(checksum.is_symlink(), linked)

    def test_j36_shared_apps_extent_tracks_verified_size(self):
        _, staged = self.fixture("j36-ultra")
        package = build.release_package
        digest = "d" * 64
        for mib in (1200, 1201, 1712, 1713):
            size = mib << 20
            receipt = {"board": "diamond-tablet", "architecture": "arm",
                       "image_sha256": digest, "image_bytes": size}
            (staged / "apps-image.json").write_text(json.dumps(receipt))
            record = {"filename": "diamond-apps.img", "sha256": digest, "size_bytes": size}
            with self.subTest(mib=mib), patch.object(package, "file_record", return_value=record):
                apps = package.j36_apps_record(staged, shared=True)
                self.assertEqual(apps["start_sector"] * 512, 80 << 20)
                self.assertEqual(apps["partition"], "ANDROID" if mib <= 1200 else "DIAMOND_APPS")
                self.assertEqual(apps["partition_sectors"] * 512, (1200 if mib <= 1200 else 1712) << 20)
                if mib > 1200:
                    with self.assertRaisesRegex(ValueError, "does not fit"):
                        package.j36_apps_record(staged, shared=False)
                    receipt["architecture"] = "arm64"
                    (staged / "apps-image.json").write_text(json.dumps(receipt))
                    with self.assertRaisesRegex(ValueError, "verified shared ARM32"):
                        package.j36_apps_record(staged, shared=True)

    def test_raw_j36_has_all_flash_targets_without_an_ota_container(self):
        args, staged = self.fixture("j36-ultra")
        args.raw_images_only = True
        with self.assertRaisesRegex(ValueError, "unexpectedly contains update.ctw"):
            build.publish_release(args, staged)
        (staged / "update.ctw").unlink()
        build.write_checksums(staged)
        build.publish_release(args, staged)
        manifest = json.loads((args.package_dir / "release.json").read_text())
        self.assertEqual(set(manifest["images"]), {"splash", "apps", "diamond"})
        self.assertEqual(manifest["loader"]["kind"], "mvii-feed")
        self.assertFalse((args.package_dir / "update.ctw").exists())
        build.verify_checksums(args.package_dir)

    def test_alcatel_mismatched_apps_or_loader_preserve_previous_release(self):
        args, staged = self.fixture("alcatel-pixi7")
        args.package_dir.mkdir(parents=True)
        (args.package_dir / "boot.img").write_bytes(b"previous image")
        apps = json.loads((staged / "apps-build.json").read_text())
        for changes, reason in (({"capture_sha256": "f" * 64}, "validated device input"),
                                ({"partition": {"name": "system", "start_sector": 2001, "num_sectors": 200}}, "system partition"),
                                ({"image": {"filename": "diamond-apps.img", "sha256": "f" * 64, "size_bytes": 1024}}, "build report"),
                                ({"read_mode": "guess"}, "read mode"),
                                ({"filesystem_uuid": "22345678-1234-5678-1234-567812345678"}, "boot-pinned apps identity"),
                                ({"kernel_sha256": "f" * 64}, "different compiled kernel")):
            with self.subTest(changes=changes):
                (staged / "apps-build.json").write_text(json.dumps(dict(apps, **changes)))
                build.write_checksums(staged)
                with self.assertRaisesRegex(ValueError, reason):
                    build.publish_release(args, staged)
                self.assertEqual((args.package_dir / "boot.img").read_bytes(), b"previous image")
        (staged / "apps-build.json").write_text(json.dumps(apps))
        (staged / "prog_firehose.mbn").write_bytes(b"wrong loader")
        build.write_checksums(staged)
        with self.assertRaisesRegex(ValueError, "programmer differs"):
            build.publish_release(args, staged)

    def bootlog_fixture(self):
        args, staged = self.fixture("alcatel-pixi7")
        capture = json.loads(args.capture.read_text())
        capture["disk_sectors"] = 200000
        capture["partitions"][0].update(start_sector=100000, num_sectors=65536)
        capture["gpt"]["backup"]["start_sector"] = 199967
        args.capture.write_text(json.dumps(capture))
        apps = json.loads((staged / "apps-build.json").read_text())
        apps["capture_sha256"] = build.sha256(args.capture)
        (staged / "apps-build.json").write_text(json.dumps(apps))
        report = json.loads((staged / "boot.img.json").read_text())
        report["emmc_bootlog"] = {
            "reserved_boot_tail_bytes": 2 * 1024 * 1024,
            "image_limit_bytes": 30 * 1024 * 1024,
            "compiled_logger": True, "kernel_logger_enabled": True, "image_id": "a" * 32,
            "profile": {"partition_name": "boot", "partition_start_sector": 100000,
                        "partition_num_sectors": 65536, "tail_size_bytes": 2 * 1024 * 1024,
                        "tail_offset_bytes": 30 * 1024 * 1024,
                        "format": "linux-pstore-zone-console-le32"}}
        (staged / "boot.img.json").write_text(json.dumps(report))
        build.write_checksums(staged)
        return args, staged, report

    def test_bootlog_release_publishes_reserved_tail_and_image_identity(self):
        args, staged, report = self.bootlog_fixture()
        build.publish_release(args, staged)
        manifest = json.loads((args.package_dir / "release.json").read_text())
        self.assertEqual(manifest["reserved_boot_tail_bytes"], 2 * 1024 * 1024)
        self.assertEqual(manifest["emmc_bootlog"], {
            "image_id": "a" * 32, "enabled": True,
            "format": "linux-pstore-zone-console-le32", "tail_offset_bytes": 30 * 1024 * 1024})
        self.assertEqual(manifest["images"]["diamond"]["partition_sectors"], 65536)
        self.assertEqual(manifest["images"]["diamond"]["size_bytes"], 512)

    def test_bootlog_tail_overlap_or_malformed_identity_preserves_existing_release(self):
        args, staged, report = self.bootlog_fixture()
        args.package_dir.mkdir(parents=True)
        (args.package_dir / "boot.img").write_bytes(b"previous image")
        original = json.dumps(report)
        for key, value in (("reserved_boot_tail_bytes", 1024), ("image_limit_bytes", "31457280"),
                           ("image_id", "0" * 32), ("image_id", "bad"),
                           ("image_id", None), ("kernel_logger_enabled", False),
                           ("compiled_logger", False)):
            with self.subTest(key=key, value=value):
                report = json.loads(original)
                report["emmc_bootlog"][key] = value
                (staged / "boot.img.json").write_text(json.dumps(report))
                build.write_checksums(staged)
                with self.assertRaisesRegex(ValueError, "persistent bootlog identity|reserved log tail"):
                    build.publish_release(args, staged)
                self.assertEqual((args.package_dir / "boot.img").read_bytes(), b"previous image")
        (staged / "boot.img.json").write_text(original)
        with (staged / "boot.img").open("r+b") as image:
            image.truncate(30 * 1024 * 1024 + 512)
        build.write_checksums(staged)
        with self.assertRaisesRegex(ValueError, "reserved log tail"):
            build.publish_release(args, staged)
        self.assertEqual((args.package_dir / "boot.img").read_bytes(), b"previous image")

    def test_kernel_only_release_has_no_flash_images_and_keeps_kernel_evidence_in_reports(self):
        args, staged = self.fixture("j36-ultra", kernel_only=True)
        args.package_dir.mkdir(parents=True)
        (args.package_dir / "boot.img").write_bytes(b"preceding full release")
        build.publish_release(args, staged)
        self.assertEqual({p.name for p in args.package_dir.iterdir()}, {"release.json", "SHA256SUMS"})
        manifest = json.loads((args.package_dir / "release.json").read_text())
        self.assertTrue(manifest["kernel_only"])
        self.assertEqual(manifest["images"], {})
        self.assertEqual((args.reports_dir / "zImage").read_bytes(), b"kernel fixture")
        self.assertFalse((args.stage / "previous-releases").exists())
        self.assertFalse(list(args.package_dir.parent.glob(".diamond-previous-*")))

    def test_repeated_publication_keeps_only_current_pair(self):
        for board in build.BOARDS:
            with self.subTest(board=board):
                args, staged = self.fixture(board)
                for revision in range(3):
                    image = str(revision).encode().ljust(512, b"\0")
                    (staged / "boot.img").write_bytes(image)
                    (staged / "kernel.config").write_text(f"CONFIG_FIXTURE={revision}\n")
                    build.write_checksums(staged)
                    build.publish_release(args, staged)
                    self.assertEqual((args.package_dir / "boot.img").read_bytes(), image)
                    self.assertEqual((args.reports_dir / "kernel.config").read_text(), f"CONFIG_FIXTURE={revision}\n")
                    build.verify_checksums(args.package_dir)
                    build.verify_checksums(args.reports_dir)
                    self.assertFalse((args.stage / "previous-releases").exists())
                    for parent in (args.package_dir.parent, args.reports_dir.parent):
                        self.assertFalse(list(parent.glob(".diamond-*")))

    def test_failure_during_second_publication_restores_both_previous_directories(self):
        args, staged = self.fixture("alcatel-pixi7")
        args.package_dir.mkdir(parents=True)
        shared = args.package_dir.parent / "apps.img"
        shared.write_bytes(b"previous apps")
        checksum = shared.with_name("apps.img.sha256")
        checksum.write_text(f"{build.sha256(shared)}  apps.img\n")
        args.reports_dir.mkdir(parents=True)
        (args.package_dir / "old.img").write_bytes(b"old package")
        (args.reports_dir / "old.json").write_bytes(b"old reports")
        replace = os.replace

        def fail_new_package(source, destination):
            if Path(source).name.startswith(".diamond-release-") and destination == args.package_dir:
                raise OSError("modeled package rename failure")
            return replace(source, destination)

        with patch.object(build.release_package.os, "replace", side_effect=fail_new_package), \
             self.assertRaisesRegex(OSError, "modeled package rename"):
            build.publish_release(args, staged)
        self.assertEqual({p.name for p in args.package_dir.iterdir()}, {"old.img"})
        self.assertEqual((args.package_dir / "old.img").read_bytes(), b"old package")
        self.assertEqual(shared.read_bytes(), b"previous apps")
        self.assertEqual(checksum.read_text(), f"{build.sha256(shared)}  apps.img\n")
        self.assertEqual({p.name for p in args.reports_dir.iterdir()}, {"old.json"})
        self.assertEqual((args.reports_dir / "old.json").read_bytes(), b"old reports")
        for parent in (args.package_dir.parent, args.reports_dir.parent):
            self.assertFalse(list(parent.glob(".diamond-*")))

    def test_corrupted_final_copy_is_rejected_before_current_release_is_moved(self):
        args, staged = self.fixture("j36-ultra")
        args.package_dir.mkdir(parents=True)
        (args.package_dir / "old.img").write_bytes(b"preserved")
        copytree = build.release_package.shutil.copytree

        def corrupt_copy(source, destination, *arguments, **options):
            result = copytree(source, destination, *arguments, **options)
            if (Path(destination) / "boot.img").exists():
                (Path(destination) / "boot.img").write_bytes(b"bad copy")
            return result

        with patch.object(build.release_package.shutil, "copytree", side_effect=corrupt_copy), \
             self.assertRaisesRegex(ValueError, "checksum mismatch"):
            build.publish_release(args, staged)
        self.assertEqual((args.package_dir / "old.img").read_bytes(), b"preserved")


    def test_model_release_needs_no_stock_boot_or_unit_gpt_dump(self):
        args, staged = self.fixture("alcatel-pixi7")
        source = Path(__file__).resolve().parents[1] / "device/alcatel-9006w"
        model_path = self.root / "device.json"
        model_path.write_bytes((source / "device.json").read_bytes())
        model = json.loads(model_path.read_text())
        args.device = args.board_input = model_path
        args.capture = None
        (staged / "prog_firehose.mbn").write_bytes((source / "firehose/prog_firehose.mbn").read_bytes())
        apps = json.loads((staged / "apps-build.json").read_text())
        apps.pop("capture_sha256"); apps.pop("disk_guid")
        apps.update(input_kind="device-model", device_profile_id=model["id"], device_profile_sha256=build.sha256(model_path))
        system = next(p for p in model["storage"]["partitions"] if p["name"] == "system")
        apps["partition"] = {key: system[key] for key in ("name", "start_sector", "num_sectors")}
        config_path = staged / "apps-runtime.conf"
        config = dict(line.split("=", 1) for line in config_path.read_text().splitlines())
        config.update(start_sector=str(system["start_sector"]), num_sectors=str(system["num_sectors"]))
        config_path.write_text("".join(f"{key}={value}\n" for key, value in sorted(config.items())))
        apps["runtime_config_sha256"] = build.sha256(config_path)
        (staged / "apps-build.json").write_text(json.dumps(apps))
        boot_path = staged / "boot.img.json"
        boot = json.loads(boot_path.read_text())
        boot["runtime"]["apps_mount_config_sha256"] = apps["runtime_config_sha256"]
        boot_path.write_text(json.dumps(boot))
        images, loader, layout = build.release_package.alcatel_details(args, staged)
        self.assertEqual(layout["validation"], "model-gpt-crc")
        self.assertNotIn("disk_guid", layout)
        self.assertNotIn("sha256", layout["gpt_primary"])
        self.assertEqual(len(layout["partitions"]), 36)
        self.assertEqual(layout["gpt_primary"], {"start_sector": 0, "num_sectors": 11})
        self.assertEqual(layout["gpt_backup"], {"start_sector": 15269855, "num_sectors": 33})
        self.assertEqual(images["diamond"]["start_sector"], 400480)
        self.assertEqual(loader["sha256"], model["firmware"]["programmer_sha256"])
        # No stock boot, raw GPT, serial or unit UUID is part of this input.
        apps["disk_guid"] = "00000000-0000-0000-0000-000000000001"
        (staged / "apps-build.json").write_text(json.dumps(apps))
        with self.assertRaisesRegex(ValueError, "per-unit binding"):
            build.release_package.alcatel_details(args, staged)
        apps.pop("disk_guid"); (staged / "apps-build.json").write_text(json.dumps(apps))
        boot["emmc_bootlog"] = {"unbound": True}
        boot_path.write_text(json.dumps(boot))
        with self.assertRaisesRegex(ValueError, "unbound persistent"):
            build.release_package.alcatel_details(args, staged)

if __name__ == "__main__":
    unittest.main()
