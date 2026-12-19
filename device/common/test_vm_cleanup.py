# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Exercise the Multipass worker transaction without a VM or hardware."""
import io
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import unittest

import build


class WorkspaceTests(unittest.TestCase):
    def test_names_are_bounded_and_isolated(self):
        paths = set()
        for target in (*build.BOARDS, "joinet-j13", "apps", "kernel-refresh"):
            for bits in (32, 64):
                path = build.vm_workspace(target, bits)
                self.assertEqual(path, build.vm_workspace(target, bits))
                self.assertNotIn(path, paths)
                self.assertTrue(path.startswith(build.VM_ROOT + "/workspaces/"))
                paths.add(path)
        with self.assertRaises(ValueError):
            build.vm_workspace("../boards", 32)

    def test_worker_shell_parses(self):
        subprocess.run(["sh", "-n", "-c", build.VM_WORKER_SCRIPT], check=True)


@unittest.skipUnless(shutil.which("flock"), "Linux build worker tools required")
class WorkerTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name).resolve()
        self.upload = root / "input.tar.gz"
        self.work = root / "workspace"
        self.work.mkdir()
        self.cache = root / "shared-build-cache"
        self.cache.mkdir()
        self.untouched = self.cache / "keep"
        self.untouched.touch()

    def transaction(self, script, *, keep=False, archive=None, target="apps", truncate=False):
        if archive is None:
            buf = io.BytesIO()
            with tarfile.open(fileobj=buf, mode="w:gz") as tar:
                tar.add(self.untouched, arcname="Diamond/source")
                tar.add(self.untouched, arcname="inputs/client")
            archive = buf.getvalue()
        self.upload.write_bytes(archive)
        digest = build.sha256(self.upload)
        if truncate:
            self.upload.write_bytes(archive[:-1])
        return subprocess.run(["flock", "-n", "--no-fork", self.work, "sh", "-c",
                               build.VM_WORKER_SCRIPT, "diamond-worker", self.work,
                               str(int(keep)), target, self.upload, digest, "sh", "-ec", script],
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=10)

    def test_reuse_clears_stale_output_and_keeps_binary_stream_clean(self):
        inode = self.work.stat().st_ino
        (self.work / "export").mkdir()
        (self.work / "export/old").touch()
        for target in ("apps", "j36-ultra"):
            result = self.transaction("test -f Diamond/source && test -f inputs/client || exit 2; "
                                      "echo progress; mkdir export; echo fresh >export/image", target=target)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(b"progress", result.stderr)
            with tarfile.open(fileobj=io.BytesIO(result.stdout), mode="r:gz") as tar:
                self.assertEqual(tar.extractfile("./image").read(), b"fresh\n")
            self.assertEqual(inode, self.work.stat().st_ino)
            self.assertEqual(list(self.work.iterdir()), [])
            self.assertFalse(self.upload.exists())
            self.assertTrue(self.untouched.exists())

    def test_truncated_upload_rejected_before_workspace_changes(self):
        (self.work / "Diamond").mkdir()
        kept = self.work / "Diamond/kept"
        kept.touch()
        result = self.transaction("echo unexpected", truncate=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, b"")
        self.assertIn(b"sha256sum", result.stderr)
        self.assertTrue(kept.exists())

    def test_failed_extraction_worker_and_export_clear_the_slot(self):
        for script, archive in (("true", b"truncated"), ("mkdir export; exit 19", None), ("true", None)):
            with self.subTest(script=script):
                result = self.transaction(script, archive=archive)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(list(self.work.iterdir()), [])
                self.assertTrue(self.untouched.exists())

    def test_debug_retention_until_next_build_and_refresh_without_export(self):
        result = self.transaction("touch Diamond/kept; exit 15", keep=True)
        self.assertEqual(result.returncode, 15)
        self.assertFalse(self.upload.exists())
        self.assertTrue((self.work / "Diamond/kept").exists())
        result = self.transaction("test ! -e Diamond/kept", target="kernel-refresh")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, b"")
        self.assertEqual(list(self.work.iterdir()), [])

    def test_live_worker_survives_another_caller(self):
        import fcntl
        fd = os.open(self.work, os.O_RDONLY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            (self.work / "inputs").mkdir()
            self.assertNotEqual(self.transaction("true").returncode, 0)
            self.assertTrue((self.work / "inputs").exists())
        finally:
            os.close(fd)

    def test_linked_workspace_is_not_cleared(self):
        self.work.rmdir()
        self.work.symlink_to(self.cache, target_is_directory=True)
        (self.cache / "export").mkdir()
        self.assertNotEqual(self.transaction("true").returncode, 0)
        self.assertTrue((self.cache / "export").exists())


if __name__ == "__main__":
    unittest.main()
