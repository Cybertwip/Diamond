# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Prove normal J36 packages use this checkout's newly compiled feed loader."""
import importlib.util
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "device/common"))
spec = importlib.util.spec_from_file_location("diamond_j36_feed_build", REPO / "device/common/build.py")
build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build)
sys.path.pop(0)


class J36FeedBuildTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="diamond feed build ")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.repo = self.root / "checkout"
        self.repo.mkdir()
        self.repo_patch = patch.object(build, "REPO", self.repo)
        self.repo_patch.start()
        self.addCleanup(self.repo_patch.stop)
        self.env_patch = patch.dict(os.environ, {"PATH": os.environ["PATH"], "HOME": str(self.root)}, clear=True)
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
        self.args = build.parse_args(["j36-ultra", "--host", "linux", "--jobs", "2"])
        source = self.repo / "MVII/flash"
        source.mkdir(parents=True)
        for name in ("build.sh", "flash_stage.c", "flash_stage.S", "flash_stage_linker.ld", "stage1.h"):
            (source / name).write_text("fixture source " + name + "\n")
        headers = self.repo / "device/j36-ultra/mvii-board"
        headers.mkdir(parents=True)
        (headers / "mt6592_disp_hw.h").write_text("conditional board header\n")
        self.reference = self.repo / "tools/boot/MVIIFlash.bin"
        self.reference.parent.mkdir(parents=True)
        self.reference.write_bytes(b"older vendored reference without normal reboot capability")
        self.commands = []
        self.compiled = b"newly compiled fixture: normal reboot capability"

    def compile_host(self, command, **options):
        command = list(map(str, command))
        self.commands.append(command)
        if command[1] == str(self.repo / "MVII/flash/build.sh"):
            output = Path(command[-1])
            output.mkdir(parents=True, exist_ok=True)
            (output / "MVIIFlash.bin").write_bytes(self.compiled)
            (output / "MVIIFlash.elf").write_bytes(b"fixture ELF")
        elif command[1] == str(self.repo / "MVII/lk/build.sh"):
            output = Path(command[-1])
            output.mkdir(parents=True, exist_ok=True)
            (output / "diamond-lk.img").write_bytes(b"fixture LK".ljust(512, b"\0"))
        elif command[1] == str(self.repo / "device/j36-ultra/build-update.py"):
            return subprocess.run(command, check=True, **options)
        else:
            self.assertEqual(command[1], str(self.repo / "device/j36-ultra/generate-localized-font.py"))
        return subprocess.CompletedProcess(command, 0)

    def prepare(self):
        with patch.object(build, "run", side_effect=self.compile_host):
            build.prepare_j36_feed(self.args)

    def artifacts(self):
        directory = self.args.stage / "artifacts"
        directory.mkdir(parents=True, exist_ok=True)
        for name in (*build.J36_KERNEL_FILES, *build.J36_RELEASE_FILES):
            (directory / name).write_bytes(name.encode())
        (directory / "boot.img").write_bytes(b"fixture boot".ljust(512, b"\0"))
        with (directory / "diamond-apps.img").open("wb") as stream:
            stream.truncate(1024 * 1024)
        image = directory / "diamond-apps.img"
        (directory / "apps-image.json").write_text(json.dumps({
            "board": "diamond-tablet", "architecture": "arm",
            "image_sha256": build.sha256(image), "image_bytes": image.stat().st_size,
        }))
        (directory / "firmware-version.txt").write_text("Diamond 20261209-12000000\n")
        build.write_checksums(directory)
        return directory

    def test_every_build_uses_fresh_directory_and_never_overwrites_vendored_reference(self):
        self.prepare()
        first, report = build.verify_j36_feed(self.args)
        self.assertEqual(first, self.args.stage / "release-feed/MVIIFlash.bin")
        self.assertEqual(first.read_bytes(), self.compiled)
        self.assertIn("MVII/flash/stage1.h", report["inputs"]["files"])
        self.assertIn("MVII/flash/flash_stage.c", report["inputs"]["files"])
        self.assertFalse(report["hardware_boot_tested"])
        (self.repo / "MVII/flash/stage1.h").write_text("changed header\n")
        self.compiled += b" with changed header"
        self.prepare()
        second, newer = build.verify_j36_feed(self.args)
        self.assertEqual(second.read_bytes(), self.compiled)
        self.assertNotEqual(report["inputs"]["sha256"], newer["inputs"]["sha256"])
        self.assertEqual(len(self.commands), 2)
        self.assertNotEqual(self.commands[0][-1], self.commands[1][-1])
        self.assertTrue(self.reference.read_bytes().startswith(b"older vendored reference"))

    def test_source_header_assembly_linker_recipe_and_added_header_invalidate_receipt(self):
        names = ["MVII/flash/" + name for name in
                 ("flash_stage.c", "stage1.h", "flash_stage.S", "flash_stage_linker.ld", "build.sh", "new.h")]
        names.append("device/j36-ultra/mvii-board/mt6592_disp_hw.h")
        for name in names:
            with self.subTest(name=name):
                self.prepare()
                changed = self.repo / name
                changed.write_text("new source bytes for " + name)
                with self.assertRaisesRegex(ValueError, "fingerprint is stale"):
                    build.verify_j36_feed(self.args)

    def test_changed_binary_and_missing_receipt_are_not_accepted_as_current(self):
        self.prepare()
        payload, _ = build.verify_j36_feed(self.args)
        payload.write_bytes(self.reference.read_bytes())
        with self.assertRaisesRegex(ValueError, "differs from its build receipt"):
            build.verify_j36_feed(self.args)
        (payload.parent / build.J36_FEED_RECEIPT).unlink()
        with self.assertRaises(FileNotFoundError):
            build.verify_j36_feed(self.args)

    def test_failed_rebuild_invalidates_old_payload_and_package_does_not_fall_back(self):
        self.prepare()
        payload, _ = build.verify_j36_feed(self.args)
        with patch.object(build, "run", side_effect=subprocess.CalledProcessError(1, ["compiler"])), \
             self.assertRaises(subprocess.CalledProcessError):
            build.prepare_j36_feed(self.args)
        self.assertEqual(payload.read_bytes(), self.compiled)
        self.assertFalse((payload.parent / build.J36_FEED_RECEIPT).exists())
        artifacts = self.artifacts()
        with patch.object(build, "run") as update, self.assertRaises(FileNotFoundError):
            build.j36_package(self.args, artifacts, self.root / "package")
        update.assert_not_called()

    def test_source_change_during_compilation_cannot_create_usable_receipt(self):
        def changing_compile(command, **options):
            result = self.compile_host(command, **options)
            (self.repo / "MVII/flash/flash_stage.c").write_text("changed during build")
            return result
        with patch.object(build, "run", side_effect=changing_compile), \
             self.assertRaisesRegex(ValueError, "changed during compilation"):
            build.prepare_j36_feed(self.args)
        self.assertFalse((self.args.stage / "release-feed" / build.J36_FEED_RECEIPT).exists())

    @unittest.skipUnless(shutil.which("openssl"), "OpenSSL is required for the actual update producer")
    def test_normal_package_and_release_hash_current_loader_from_host_build(self):
        board = self.repo / "device/j36-ultra"
        (board / "resources").mkdir(parents=True)
        shutil.copyfile(REPO / "device/j36-ultra/build-update.py", board / "build-update.py")
        key = self.root / "isolated test signing key.pem"
        subprocess.run(["openssl", "genpkey", "-algorithm", "Ed25519", "-out", str(key)],
                       check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        subprocess.run(["openssl", "pkey", "-in", str(key), "-pubout", "-out", str(board / "resources/update-public.pem")],
                       check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        examples = board / "examples/usb-debug"
        examples.mkdir(parents=True)
        for name in ("message.txt", "expected-result.txt"):
            (examples / name).write_text("fixture")
        for name in ("diamond-debug.py", "diamond-media.py"):
            (self.repo / "tools" / name).write_text("fixture")
        artifacts = self.artifacts()
        destination = self.root / "internal package"
        with patch.object(build, "run", side_effect=self.compile_host), \
             patch.dict(os.environ, {"J36_UPDATE_KEY": str(key), "OPENSSL": shutil.which("openssl")}):
            loader_id = build.prepare_j36_host(self.args)
            self.assertEqual(loader_id, build.sha256(self.args.stage / "release-lk/diamond-lk.img"))
            build.j36_package(self.args, artifacts, destination)
        update = next(command for command in self.commands if command[1] == str(board / "build-update.py"))
        self.assertEqual(update[-1], str(self.args.stage / "release-feed/MVIIFlash.bin"))
        self.assertEqual((destination / "MVIIFlash.bin").read_bytes(), self.compiled)
        self.assertNotEqual(build.sha256(destination / "MVIIFlash.bin"), build.sha256(self.reference))
        source = {"url": self.args.kernel_url, "branch": self.args.kernel_branch,
                  "commit": "a" * 40, "version": "6.12.121"}
        build.attach_source_receipt(destination, source, self.args)
        build.verify_checksums(destination)
        package, reports = self.root / "portable package", self.root / "reports"
        build.release_package.split(self.args, destination, package, reports, build.package_files(destination),
                                    build.write_checksums, build.verify_checksums)
        release = json.loads((package / "release.json").read_text())
        expected_hash = build.hashlib.sha256(self.compiled).hexdigest()
        self.assertEqual(release["loader"]["sha256"], expected_hash)
        self.assertEqual(release["loader"]["size_bytes"], len(self.compiled))
        self.assertEqual((package / "MVIIFlash.bin").read_bytes(), self.compiled)
        self.assertIn(expected_hash + "  MVIIFlash.bin", (package / "SHA256SUMS").read_text())
        self.assertTrue((reports / build.J36_FEED_RECEIPT).is_file())
        self.assertFalse((package / build.J36_FEED_RECEIPT).exists())
        self.assertTrue(self.reference.read_bytes().startswith(b"older vendored reference"))

    def test_kernel_only_and_worker_builds_do_not_prepare_host_loaders(self):
        for options in (("--kernel-only",), ("--worker",), ("--worker", "--kernel-only")):
            with self.subTest(options=options):
                args = build.parse_args(["j36-ultra", "--host", "linux", "--jobs", "2", *options])
                with patch.object(build, "parse_args", return_value=args), \
                     patch.object(build.host_tools, "prepare"), patch.object(build, "prepare_j36_host") as loader, \
                     patch.object(build, "linux_build"), patch.object(build, "publish"), \
                     patch.object(build, "publish_release"), redirect_stdout(io.StringIO()):
                    self.assertEqual(build.main(), 0)
                loader.assert_not_called()


if __name__ == "__main__":
    unittest.main()
