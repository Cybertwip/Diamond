# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Session cleanup tests; no Multipass instance or hardware required."""
import contextlib
import io
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import build


class SessionCleanupTests(unittest.TestCase):
    def test_cleanup_is_scoped_and_respects_worker_lock(self):
        if not shutil.which("flock"):
            self.skipTest("Linux flock required")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run = root / "session"
            cache = root / "kernel-cache"
            other = root / "other-session"
            for directory in (run, cache, other):
                directory.mkdir()
                (directory / "data").write_text("keep unless owned")
            incoming, outgoing = root / "input.tar.gz", root / "output.tar.gz"
            incoming.touch(); outgoing.touch()
            command = ["sh", "-c", build.VM_CLEANUP_SCRIPT, "cleanup", str(run), str(incoming), str(outgoing)]
            # A real process holds the same directory lock used by the worker.
            holder = subprocess.Popen(["flock", "--exclusive", "--no-fork", str(run), "sh", "-c", "echo locked; read x"],
                                      stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
            try:
                self.assertEqual(holder.stdout.readline().strip(), "locked")
                self.assertNotEqual(subprocess.run(command).returncode, 0)
                self.assertTrue(run.exists() and incoming.exists() and outgoing.exists())
            finally:
                holder.communicate("done\n", timeout=5)
            subprocess.run(command, check=True)
            self.assertFalse(run.exists() or incoming.exists() or outgoing.exists())
            self.assertTrue(cache.exists() and other.exists())
            subprocess.run(command, check=True)  # idempotent

    def exercise(self, failure=None, keep=False):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            args = SimpleNamespace(vm="fixture", jobs=2, work_root=root, stage=root,
                                   kernel_work=None, target="j36-ultra")
            worker = ["multipass", "exec", "fixture", "--", "env", "python3", "--worker"]
            calls = []
            def fake_run(command, **kwargs):
                calls.append(list(command))
                stage = ("upload" if command[1] == "transfer" and str(command[2]).endswith("input.tar.gz") else
                         "extract" if "-xzf" in command else "worker" if "--worker" in command else
                         "archive" if "-czf" in command else "download" if command[1] == "transfer" else "other")
                if stage == failure:
                    raise subprocess.CalledProcessError(1, command)
                if failure == "interrupt" and stage == "worker":
                    raise KeyboardInterrupt
                if stage == "download":
                    Path(command[-1]).touch()
                return subprocess.CompletedProcess(command, 0)
            def extract(*args):
                if failure == "validation":
                    raise ValueError("bad archive")
                (args[1] / "kernel-source.json").write_text("{}")
            with patch.dict(os.environ, {"DIAMOND_KEEP_VM_RUN": "1" if keep else "0"}), \
                 patch.object(build.platform, "machine", return_value="x86_64"), \
                 patch.object(build.multipass_host, "ensure_vm"), \
                 patch.object(build, "source_archive", side_effect=lambda path, args: path.touch()), \
                 patch.object(build, "vm_worker_command", return_value=worker), \
                 patch.object(build, "run", side_effect=fake_run), \
                 patch.object(build.subprocess, "run", return_value=subprocess.CompletedProcess([], 0)), \
                 patch.object(build, "safe_extract", side_effect=extract), \
                 patch.object(build, "verify_checksums"), \
                 patch.object(build, "validate_source_receipt"), \
                 patch.object(build.shutil, "copytree"), \
                 patch.object(build, "j36_package"), \
                 patch.object(build, "attach_source_receipt"), contextlib.redirect_stdout(io.StringIO()):
                args.kernel_only = True
                if failure:
                    expected = KeyboardInterrupt if failure == "interrupt" else ValueError if failure == "validation" else subprocess.CalledProcessError
                    with self.assertRaises(expected):
                        build.mac_build(args, root / "output")
                else:
                    build.mac_build(args, root / "output")
            cleanup = [c for c in calls if "diamond-session-cleanup" in c]
            self.assertEqual(len(cleanup), 0 if keep else 1)
            if cleanup:
                self.assertEqual(cleanup[-1][2], "fixture")
                self.assertRegex(cleanup[-1][-3], r"/runs/[a-f0-9]{32}$")
                self.assertTrue(cleanup[-1][-2].endswith("-input.tar.gz"))
                self.assertTrue(cleanup[-1][-1].endswith("-output.tar.gz"))
            self.assertFalse(any(root.glob("vm-transfer-*")))

    def test_success(self):
        self.exercise()

    def test_all_failure_paths_cleanup(self):
        for stage in ("upload", "extract", "worker", "archive", "download", "validation", "interrupt"):
            with self.subTest(stage=stage):
                self.exercise(stage)

    def test_explicit_debug_retention(self):
        self.exercise("worker", keep=True)

    def test_cleanup_failure_warns_without_masking_build_result(self):
        error = io.StringIO()
        with patch.object(build, "run", side_effect=subprocess.CalledProcessError(1, ["multipass"])), contextlib.redirect_stderr(error):
            build.cleanup_vm_run("fixture", "1" * 32)
        self.assertIn("cleanup deferred", error.getvalue())

    def test_invalid_session_token_refused(self):
        with patch.object(build, "run") as command, self.assertRaises(ValueError):
            build.cleanup_vm_run("fixture", "../boards")
        command.assert_not_called()


if __name__ == "__main__":
    unittest.main()
