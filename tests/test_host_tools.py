# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Native tool preparation: real filesystem publication, modeled compilers."""
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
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
        self.repo = Path(self.temporary.name) / "checkout with spaces"
        (self.repo / "tools").mkdir(parents=True)
        (self.repo / "tools/diamond-debug.py").write_text("#!/usr/bin/env python3\n")
        self.calls = []

    def tool(self, name, path=None):
        return "/compiler path/" + name

    def process(self, command, **options):
        self.calls.append((command, options))
        if command[1:3] == ["env", "-json"]:
            return subprocess.CompletedProcess(command, 0, json.dumps({"GOHOSTOS": "linux", "GOHOSTARCH": "amd64"}), "")
        if command[1] == "build":
            Path(command[command.index("-o") + 1]).write_bytes(b"native executable fixture")
        return subprocess.CompletedProcess(command, 0, "", "")

    def test_only_unified_flash_and_debug_helper_are_atomically_published_as_executables(self):
        with patch.object(helper.shutil, "which", side_effect=self.tool), \
             patch.object(helper.subprocess, "run", side_effect=self.process), redirect_stdout(io.StringIO()):
            output = helper.prepare(self.repo)
        self.assertEqual(output, self.repo / "build/package/tools/flash")
        self.assertEqual({p.name for p in output.parent.iterdir()}, {"flash", "diamond-debug"})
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
