# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Exercise architecture caching without a cross toolchain or attached device."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from test_common_build import COMMON
sys.path.insert(0, str(COMMON))
import tablet_apps as apps
sys.path.pop(0)


class SharedImageTests(unittest.TestCase):
    def test_changed_ota_receiver_invalidates_apps_cache(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(apps, "fingerprint_tree", return_value="tree"), \
             patch.object(apps.runpy, "run_path", return_value={"source_id": lambda: "android"}):
            client = Path(tmp) / "diamond-ota"
            with patch.dict(os.environ, DIAMOND_OTA_CLIENT=str(client)):
                client.write_bytes(b"previous receiver")
                key = apps.source_key(32, "arm-linux-gnueabihf-", "gcc")
                client.write_bytes(b"next receiver")
                self.assertNotEqual(key, apps.source_key(32, "arm-linux-gnueabihf-", "gcc"))

    def test_j36_worker_matches_standalone_apps_source_key(self):
        worker = COMMON.parent / "j36-ultra/../common/tablet_apps.py"
        args = (32, "arm-linux-gnueabihf-", "arm-linux-gnueabihf-gcc")
        # Skip the large vendored trees, but hash the builder and its path as in CI.
        with patch.object(apps, "fingerprint_tree", return_value="tree"), \
             patch.object(apps.runpy, "run_path", return_value={"source_id": lambda: "android"}):
            standalone = apps.source_key(*args)
            with patch.object(apps, "__file__", str(worker)):
                self.assertEqual(apps.source_key(*args), standalone)

    def test_unsigned_standalone_apps_replace_checksum_without_touching_previous_update(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(apps.update_package, "signing_enabled",
                                                              return_value=False):
            root = Path(tmp)
            bundle = root / "bundle"
            bundle.mkdir()
            for bits, arch in apps.ARCH.items():
                image = root / arch / "apps.img"
                index = image.parent / "update/apps.ctw"
                index.parent.mkdir(parents=True)
                index.write_bytes(b"existing signed update")
                for version in (1, 2):
                    data = apps.update_package.TAG.pack(b"DMAPP003", bits, version) + bytes(1024)
                    (bundle / "apps.img").write_bytes(data)
                    digest = apps.digest_file(bundle / "apps.img")
                    (bundle / "apps-image.json").write_text(json.dumps({
                        "board": "diamond-tablet", "architecture": arch, "image_bytes": len(data),
                        "image_sha256": digest, "ctw_version": version,
                    }))
                    apps.publish_apps(bundle, image, arch)
                    self.assertEqual(image.read_bytes(), data)
                    self.assertEqual(image.with_name("apps.img.sha256").read_text(), f"{digest}  apps.img\n")
                    self.assertEqual(index.read_bytes(), b"existing signed update")

    @patch.dict(os.environ)
    def test_publish_once_per_abi_and_rebuild_damaged_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            def runtime(base, architecture, scratch, **kwargs):
                source = scratch / "root"
                source.mkdir()
                supervisor = base / "supervisor"
                supervisor.write_bytes(b"supervisor")
                return source, dict(kernel_arch=apps.ARCH[architecture], runtime_sha256="a" * 64,
                                    supervisor=str(supervisor), supervisor_sha256=apps.digest_file(supervisor))

            def seal(source, report, output):
                output.mkdir()
                image = output / apps.IMAGE
                image.write_bytes(report["kernel_arch"].encode())
                receipt = dict(architecture=report["kernel_arch"], runtime_sha256=report["runtime_sha256"],
                               executables={apps.SUPERVISOR: report["supervisor_sha256"]},
                               image_sha256=apps.digest_file(image))
                (output / "apps-image.json").write_text(json.dumps(receipt))
                return receipt

            def build(bits, board):
                output = root / apps.ARCH[bits] / board
                apps.build(output, root / "cache", bits=bits, jobs=2,
                           supervisor_output=output / "boot-supervisor")
                self.assertEqual((output / "boot-supervisor").read_bytes(), b"supervisor")
                self.assertEqual((output / apps.IMAGE).read_bytes(), apps.ARCH[bits].encode())

            with patch.object(apps, "source_key", return_value="fixture") as key, \
                 patch.object(apps.runtime, "build_application_runtime", side_effect=runtime) as compile_apps, \
                 patch.object(apps, "seal_runtime", side_effect=seal):
                for bits in (32, 64):
                    build(bits, "board-a")
                    build(bits, "board-b")
                    bundle = root / ("ci-" + apps.ARCH[bits])
                    apps.build(bundle, root / "cache", bits=bits, jobs=2, export_bundle=True)
                    self.assertEqual((bundle / "apps.img").read_bytes(), apps.ARCH[bits].encode())
                    self.assertFalse((bundle / apps.IMAGE).exists())
                    with patch.dict(os.environ, DIAMOND_PREBUILT_APPS=str(bundle)):
                        # A clean runner has neither the SDK nor the producer's cache.
                        dest = root / ("worker-" + apps.ARCH[bits])
                        apps.build(dest, root / "empty", bits=bits, jobs=2,
                                   supervisor_output=dest / "supervisor")
                        self.assertEqual((dest / apps.IMAGE).read_bytes(), apps.ARCH[bits].encode())
                        self.assertTrue(os.access(dest / "supervisor", os.X_OK))
                        with self.assertRaises(ValueError):
                            apps.build(dest, root / "empty", bits=96-bits, jobs=2)
                        (bundle / "apps.img").write_bytes(b"changed")
                        with self.assertRaises(ValueError):
                            build(bits, "board-a")
                self.assertEqual(compile_apps.call_count, 2)
                (root / "cache/tablet-apps/arm64/current" / apps.IMAGE).write_bytes(b"changed")
                build(32, "board-a")
                self.assertEqual(compile_apps.call_count, 2)
                build(64, "board-b")
                self.assertEqual(compile_apps.call_count, 3)
                key.return_value = "changed-source"
                build(64, "board-a")
                self.assertEqual(compile_apps.call_count, 4)

    @patch.dict(os.environ, DIAMOND_PREBUILT_APPS="")
    def test_failed_seal_cleans_runtime_and_preserves_previous_bundle(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / "cache"
            base = cache / "tablet-apps/arm"
            scratch = base / ".apps-assembly"
            # Simulate interruption after moving current aside for publication.
            (scratch / "previous").mkdir(parents=True)
            (scratch / "previous" / apps.IMAGE).write_bytes(b"last good")
            (scratch / "root-interrupted").mkdir()
            sdk = base / "app-runtime/sdk"
            sdk.mkdir(parents=True)

            def runtime(base, scratch, **kwargs):
                self.assertFalse((scratch / "root-interrupted").exists())
                self.assertEqual((base / "current" / apps.IMAGE).read_bytes(), b"last good")
                source = scratch / "root"
                source.mkdir()
                (source / "libLLVM.so").write_bytes(b"payload")
                return source, {}

            def fail_seal(source, report, output):
                output.mkdir()
                (output / apps.IMAGE).write_bytes(b"partial image")
                raise RuntimeError("mke2fs failed")

            with patch.object(apps, "source_key", return_value="changed"), \
                 patch.object(apps.runtime, "build_application_runtime", side_effect=runtime), \
                 patch.object(apps, "seal_runtime", side_effect=fail_seal), \
                 self.assertRaisesRegex(RuntimeError, "mke2fs failed"):
                apps.build(Path(tmp) / "export", cache, bits=32, jobs=1)
            self.assertFalse(scratch.exists())
            self.assertTrue(sdk.is_dir())
            self.assertEqual((base / "current" / apps.IMAGE).read_bytes(), b"last good")

    def test_modules_and_board_executables_do_not_enter_shared_image(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Path(tmp)
            runtime = tree / "opt/diamond/runtime"
            runtime.mkdir(parents=True)
            supervisor = tree / "opt/diamond/bin" / apps.SUPERVISOR
            supervisor.parent.mkdir()
            supervisor.write_bytes(b"test")
            supervisor.chmod(0o755)
            apps.apps_verity.validate_tree_policy(tree)
            for extra in (runtime / "driver.ko", supervisor.with_name("dashboard")):
                extra.write_bytes(b"board")
                with self.assertRaises(ValueError):
                    apps.apps_verity.validate_tree_policy(tree)
                extra.unlink()
