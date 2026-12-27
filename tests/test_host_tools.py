# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Native tool preparation: real filesystem publication, modeled compilers."""
import hashlib
import importlib.util
import io
import json
import os
import plistlib
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "device/common"))
spec = importlib.util.spec_from_file_location("diamond_host_tools_tests", REPO / "device/common/host_tools.py")
helper = importlib.util.module_from_spec(spec)
spec.loader.exec_module(helper)
sys.path.pop(0)


class NativeHostToolTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="native tools ")
        self.addCleanup(self.temporary.cleanup)
        self.repo = Path(self.temporary.name).resolve() / "checkout with spaces"
        (self.repo / "tools").mkdir(parents=True)
        for relative in helper.APP_UPDATE_SUPPORT:
            path = self.repo / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(REPO / relative, path)
        self.calls = []
        self.host = "linux"
        self.loader = b"newly built J36 loader"
        self.loader_status = 0

    def tool(self, name, path=None):
        return "/compiler path/" + name

    def process(self, command, **options):
        self.calls.append((command, options))
        if command[0] == "clang":
            Path(command[command.index("-o") + 1]).write_bytes(b"Finder launcher")
        if command[1:3] == ["env", "-json"]:
            return subprocess.CompletedProcess(command, 0, json.dumps({"GOHOSTOS": self.host, "GOHOSTARCH": "amd64"}), "")
        if command[1] == "build":
            Path(command[command.index("-o") + 1]).write_bytes(b"native executable fixture")
        if command[0] == "bash":
            self.assertEqual(command[1], self.repo / "MVII/flash/build.sh")
            Path(command[2]).mkdir()
            if self.loader_status:
                return subprocess.CompletedProcess(command, self.loader_status)
            (Path(command[2]) / "MVIIFlash.bin").write_bytes(self.loader)
            (Path(command[2]) / "MVIIFlash.elf").write_bytes(b"private staging only")
        return subprocess.CompletedProcess(command, 0, "", "")

    def standalone(self, platform=None):
        icon = self.repo / "device/common/flash-icon.icns"
        icon.parent.mkdir(parents=True, exist_ok=True)
        icon.write_bytes(b"icns")
        for relative in (helper.VIZIO_SKETCH, helper.VIZIO_SPI_SKETCH):
            sketch = self.repo / relative
            sketch.parent.mkdir(parents=True, exist_ok=True)
            sketch.write_text("Mega sketch")
        (sketch.parents[1] / "VIZIO_M260VA.bin").write_bytes(b"private")
        for folder, files in helper.BOARD_SUPPORT.items():
            for name in files:
                path = self.repo / "device" / folder / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(path.name)
        self.host = "darwin" if platform == "macos" else "linux"
        with patch.object(helper.shutil, "which", side_effect=self.tool), \
             patch.object(helper.host_usb, "prepare", return_value=()), \
             patch.object(helper.subprocess, "run", side_effect=self.process), redirect_stdout(io.StringIO()):
            return helper.prepare(self.repo, platform=platform, standalone=True).parent / "support/device"

    def test_tools_include_independent_board_inputs_and_fresh_loader(self):
        for platform in (None, "linux", "macos", "windows"):
            with self.subTest(platform=platform):
                root = self.standalone(platform)
                self.check_updater(root.parent)
                for relative in ("common/flash_gui.py", "common/flash_panel.py",
                                 "alcatel-9006w/device.json", "alcatel-9006w/firehose/prog_firehose.mbn",
                                 "joinet-j13/flash.py", "gsv1201s/flash.py", "vizio-m260va-mx/flash.py", "vizio-m260va-mx/vga.py",
                                 "vizio-m260va-mx/vga_gui.py"):
                    self.assertEqual((root / relative).read_text(), Path(relative).name)
                self.assertEqual((root.parent / helper.VIZIO_SKETCH).read_text(), "Mega sketch")
                self.assertEqual((root.parent / helper.VIZIO_SPI_SKETCH).read_text(), "Mega sketch")
                self.assertFalse((root.parent / "firmware/vizio-m260va-mx/VIZIO_M260VA.bin").exists())
                if platform == "macos":
                    bundle = root.parents[1] / "Diamond Flash.app/Contents"
                    info = plistlib.loads((bundle / "Info.plist").read_bytes())
                    self.assertEqual((bundle / "MacOS" / info["CFBundleExecutable"]).read_bytes(), b"Finder launcher")
                    self.assertEqual(info["DiamondPython"], sys.executable)
                    self.assertEqual((bundle / "MacOS/flash").read_bytes(), b"native executable fixture")
                    self.assertTrue((bundle / "Resources/support" / helper.VIZIO_SKETCH).is_file())
                    self.assertTrue((bundle / "Resources/support" / helper.VIZIO_SPI_SKETCH).is_file())
                    self.assertTrue((bundle / "Resources/support/device/common/flash_panel.py").is_file())
                    self.check_updater(bundle / "Resources/support")
                loader = root / "j36-ultra/MVIIFlash.bin"
                self.assertEqual(loader.read_bytes(), self.loader)
                self.assertFalse(loader.with_suffix(".elf").exists())
                digest = hashlib.sha256(self.loader).hexdigest()
                self.assertEqual(loader.with_suffix(".bin.sha256").read_bytes(),
                                 f"{digest}  MVIIFlash.bin\n".encode())
                loader.write_bytes(b"stale")
                self.standalone(platform)
                self.assertEqual(loader.read_bytes(), self.loader)

    def test_missing_llvm_only_optional_for_native_and_never_reuses_stale_loader(self):
        self.loader_status = 77
        with redirect_stderr(io.StringIO()) as log:
            root = self.standalone()
        self.assertIn("Skipping J36 loader", log.getvalue())
        self.assertTrue((root / "alcatel-9006w/device.json").is_file())
        with self.assertRaises(subprocess.CalledProcessError):
            self.standalone("linux")
        self.assertFalse((self.repo / "build/package/tools/linux/flash").exists())
        (root / "j36-ultra/MVIIFlash.bin").write_bytes(b"stale")
        with self.assertRaisesRegex(ValueError, "Cannot refresh"):
            self.standalone()
        self.loader_status = 1
        with self.assertRaises(subprocess.CalledProcessError):
            self.standalone()

    def check_updater(self, support):
        key = "device/j36-ultra/resources/update-public.pem"
        self.assertEqual((support / key).read_bytes(), (REPO / key).read_bytes())
        command = [sys.executable, "-B", support / "device/common/app_update.py", "j36-ultra", "--list"]
        result = subprocess.run(command, cwd=support, check=True, text=True, capture_output=True)
        self.assertIn("xbox=openxcloud", result.stdout)

    def test_only_unified_flash_and_debug_helper_are_atomically_published_as_executables(self):
        with patch.object(helper.shutil, "which", side_effect=self.tool), \
             patch.object(helper.subprocess, "run", side_effect=self.process), redirect_stdout(io.StringIO()):
            output = helper.prepare(self.repo)
        self.assertEqual(output, self.repo / "build/package/tools/flash")
        self.assertEqual({p.name for p in output.parent.iterdir()}, {"flash", "diamond-debug", "support"})
        self.check_updater(output.parent / "support")
        self.assertEqual(output.read_bytes(), b"native executable fixture")
        self.assertEqual(output.stat().st_mode & 0o777, 0o755)
        self.assertEqual((output.parent / "diamond-debug").stat().st_mode & 0o777, 0o755)
        build_call = next(call for call in self.calls if call[0][1] == "build")
        self.assertIn("libusb", build_call[0])
        self.assertIn("-ldflags=-s -w", build_call[0])
        self.assertEqual(build_call[0][-1], "./cmd/mvii-flash")
        self.assertEqual(build_call[1]["cwd"], self.repo / "tools")

    def test_target_cross_environment_and_dead_jobserver_cannot_change_host_tool_architecture(self):
        selected = {"GOOS": "android", "GOARCH": "arm", "GOARM": "7", "CGO_ENABLED": "0", "GOFLAGS": "-tags gui",
                    "MAKEFLAGS": "--jobserver-fds=3,4 -j", "CARGO_MAKEFLAGS": "--jobserver-auth=3,4"}
        with patch.dict(os.environ, selected), patch.object(helper.shutil, "which", side_effect=self.tool), \
             patch.object(helper.subprocess, "run", side_effect=self.process), redirect_stdout(io.StringIO()):
            helper.prepare(self.repo)
            self.assertEqual(os.environ["GOARCH"], "arm")
        environment = next(options["env"] for command, options in self.calls if command[1] == "build")
        self.assertEqual((environment["GOOS"], environment["GOARCH"], environment["CGO_ENABLED"]), ("linux", "amd64", "1"))
        self.assertEqual(environment["GOFLAGS"], "")
        for name in ("GOARM", "MAKEFLAGS", "CARGO_MAKEFLAGS"):
            self.assertNotIn(name, environment)

    def test_failed_compile_preserves_existing_flash_and_removes_temporary_files(self):
        destination = self.repo / "build/package/tools"
        destination.mkdir(parents=True)
        (destination / "flash").write_bytes(b"previous working tool")

        def failure(command, **options):
            result = self.process(command, **options)
            if command[1] == "build":
                raise subprocess.CalledProcessError(1, command)
            return result

        with patch.object(helper.shutil, "which", side_effect=self.tool), \
             patch.object(helper.subprocess, "run", side_effect=failure), redirect_stdout(io.StringIO()), \
             self.assertRaises(subprocess.CalledProcessError):
            helper.prepare(self.repo)
        self.assertEqual((destination / "flash").read_bytes(), b"previous working tool")
        self.assertEqual({p.name for p in destination.iterdir()}, {"flash"})

    def test_missing_libusb_never_publishes_a_usb_stub_or_creates_output(self):
        with patch.object(helper.shutil, "which", side_effect=self.tool), \
             patch.object(helper.subprocess, "run", return_value=subprocess.CompletedProcess([], 1, "", "missing")), \
             self.assertRaisesRegex(ValueError, "libusb development files"):
            helper.prepare(self.repo)
        self.assertFalse((self.repo / "build").exists())

    def test_missing_go_and_symlink_outputs_are_preserved(self):
        with patch.object(helper.shutil, "which", return_value=None), self.assertRaisesRegex(ValueError, "Go compiler"):
            helper.prepare(self.repo)
        outside = Path(self.temporary.name) / "existing output"
        outside.mkdir()
        (outside / "flash").write_bytes(b"preserve")
        (self.repo / "build").symlink_to(outside, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "regular directory"):
            helper.prepare(self.repo)
        self.assertEqual((outside / "flash").read_bytes(), b"preserve")


if __name__ == "__main__":
    unittest.main()
