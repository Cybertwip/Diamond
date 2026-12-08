# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Check dependency and patch-preservation guards without running a build."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[1]
SCRIPT = (REPO / "device/j36-ultra/build-in-vm.sh").read_text()


class J36WorkerGuards(unittest.TestCase):
    def test_available_kernel_tools_do_not_require_installation_stamp_or_sudo(self):
        with tempfile.TemporaryDirectory(prefix="j36 dependencies ") as temporary:
            root = Path(temporary)
            commands = root / "commands"
            commands.mkdir()
            for name in ("git", "python3", "make", "gcc", "bc", "bison", "flex", "dtc", "fdtget",
                         "readelf", "rsync", "gzip", "arm-linux-gnueabihf-gcc", "arm-linux-gnueabihf-ld",
                         "arm-linux-gnueabihf-objcopy"):
                path = commands / name
                path.write_text("#!/bin/sh\nexit 0\n")
                path.chmod(0o755)
            for name in ("apt-get", "sudo"):
                path = commands / name
                path.write_text("#!/bin/sh\necho 'installation should not be attempted' >&2\nexit 99\n")
                path.chmod(0o755)
            start = SCRIPT.index("required_tools=(")
            end = SCRIPT.index("# ── the device tree, first", start)
            body = "set -euo pipefail\nlog() { :; }\ndie() { echo \"$*\" >&2; exit 1; }\n" + SCRIPT[start:end]
            result = subprocess.run(["bash", "-c", body, "guard-test", "--kernel-only"], text=True,
                                    capture_output=True, env=dict(os.environ, PATH=str(commands) + os.pathsep + os.environ["PATH"], WORK=str(root)))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse((root / ".deps-installed").exists())

    def test_unknown_patch_conflict_preserves_existing_source(self):
        with tempfile.TemporaryDirectory(prefix="j36 patch ") as temporary:
            root = Path(temporary)
            source = root / "linux"
            source.mkdir()
            for arguments in (("init",), ("config", "user.email", "fixture@example.invalid"),
                              ("config", "user.name", "Patch Test")):
                subprocess.run(["git", "-C", str(source), *arguments], check=True, capture_output=True)
            (source / "driver.c").write_text("upstream\n")
            subprocess.run(["git", "-C", str(source), "add", "driver.c"], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(source), "commit", "-m", "upstream"], check=True, capture_output=True)
            (source / "driver.c").write_text("unrecognized developer change\n")
            patch_dir = root / "device/j36-ultra/linux"
            patch_dir.mkdir(parents=True)
            (patch_dir / "test.patch").write_text("diff --git a/driver.c b/driver.c\n--- a/driver.c\n+++ b/driver.c\n@@ -1 +1 @@\n-upstream\n+board patch\n")
            start = SCRIPT.index("apply_kernel_patch() {")
            end = SCRIPT.index("\n}\napply_kernel_patch", start) + 2
            body = "set -euo pipefail\nlog() { :; }\ndie() { echo \"$*\" >&2; exit 1; }\n" + SCRIPT[start:end]
            body += "\napply_kernel_patch test.patch test\n"
            result = subprocess.run(["bash", "-c", body], text=True, capture_output=True,
                                    env=dict(os.environ, ROOT=str(root), KERNEL_SRC=str(source), KERNEL_BRANCH="linux-6.12.y"))
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("existing changes were preserved", result.stderr)
            self.assertEqual((source / "driver.c").read_text(), "unrecognized developer change\n")


if __name__ == "__main__":
    unittest.main()
