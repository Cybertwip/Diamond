# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile

from test_common_build import build, COMMON



class NightlyZipTests(unittest.TestCase):
    def package(self, root, board):
        package = root / board
        package.mkdir()
        names = {"diamond": "boot.img", "apps": "diamond-apps.img",
                 "splash": "diamond-lk.img" if board == "j36-ultra" else "splash.img"}
        for filename in names.values():
            (package / filename).write_bytes(filename.encode().ljust(512, b"\x00"))
        loader, kind = ("MVIIFlash.bin", "mvii-feed") if board == "j36-ultra" else ("prog_firehose.mbn", "firehose")
        (package / loader).write_bytes(b"loader-fixture")
        (package / "firmware-version.txt").write_text("Diamond\n")
        manifest = {
            "schema": build.release_package.SCHEMA, "board": board,
            "architecture": 32, "kernel_arch": "arm", "kernel_only": False,
            "images": {role: build.release_package.file_record(package, name) for role, name in names.items()},
            "loader": dict(build.release_package.file_record(package, loader), kind=kind),
        }
        (package / "release.json").write_text(json.dumps(manifest))
        build.write_checksums(package)
        return package

    def zip(self, board, package, output):
        return subprocess.run([sys.executable, str(COMMON / "nightly_firmware.py"),
                               board, str(package), str(output)], capture_output=True, text=True)

    def test_both_downloads_are_single_zip_and_keep_the_native_flash_layout(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for board in build.BOARDS:
                package = self.package(root, board)
                output = root / f"{board}.zip"
                result = self.zip(board, package, output)
                self.assertEqual(result.returncode, 0, result.stderr)
                with zipfile.ZipFile(output) as archive:
                    self.assertEqual(set(archive.namelist()), {p.name for p in package.iterdir()})
                    for p in package.iterdir():
                        self.assertEqual(archive.read(p.name), p.read_bytes())

    def test_shared_apps_are_included_once_in_a_portable_zip(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "arm"
            root.mkdir()
            board = "alcatel-pixi7"
            package = self.package(root, board)
            release = json.loads((package / "release.json").read_text())
            release["images"]["apps"]["filename"] = "apps.img"
            (package / "release.json").write_text(json.dumps(release))
            (package / "diamond-apps.img").rename(root / "apps.img")
            build.write_checksums(package)
            output = root / "firmware.zip"
            result = self.zip(board, package, output)
            self.assertEqual(result.returncode, 0, result.stderr)
            with zipfile.ZipFile(output) as archive:
                archive.extractall(root / "extracted")
            build.verify_checksums(root / "extracted")
            self.assertEqual((root / "extracted/apps.img").read_bytes(), (root / "apps.img").read_bytes())
            (root / "apps.img").write_bytes(b"other release")
            self.assertNotEqual(self.zip(board, package, output).returncode, 0)

    def test_invalid_files_are_not_published(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            package = self.package(root, "j36-ultra")
            output = root / "firmware.zip"
            bad = package / "update.ctw"
            bad.write_bytes(b"do not ship")
            self.assertNotEqual(self.zip("j36-ultra", package, output).returncode, 0)
            bad.unlink()
            (package / "boot.img").write_bytes(b"changed")
            result = self.zip("j36-ultra", package, output)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("checksum", result.stderr)
            self.assertFalse(output.exists())
            build.write_checksums(package)
            result = self.zip("j36-ultra", package, output)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("release manifest", result.stderr)
            self.assertFalse(output.exists())

    def test_raw_build_flag_is_j36_full_host_only(self):
        self.assertTrue(build.parse_args(["j36-ultra", "--raw-images-only"]).raw_images_only)
        self.assertFalse(build.parse_args(["j36-ultra"]).raw_images_only)
        for target, flag in (("alcatel-pixi7", []), ("j36-ultra", ["--kernel-only"]), ("j36-ultra", ["--worker"])):
            with self.assertRaises(SystemExit):
                build.parse_args([target, "--raw-images-only", *flag])
