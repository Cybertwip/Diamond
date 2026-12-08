# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Compatibility wrappers preserve argv and environment for the shared runner."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[1]

class CompatibilityWrappers(unittest.TestCase):
    def test_both_wrappers_dispatch_to_shared_pipeline_without_shell_reexpansion(self):
        with tempfile.TemporaryDirectory(prefix="diamond wrapper ") as temporary:
            root = Path(temporary)
            checkout = root / "Diamond checkout"
            checkout.mkdir()
            for name in ("build-device.sh", "build-j36-ultra.sh", "build-alcatel-diamond.sh"):
                shutil.copyfile(REPO / name, checkout / name)
            executable = root / "mock-python"
            executable.write_text(f"#!{sys.executable}\n" +
                "import json, os, sys\n" +
                "open(os.environ['WRAPPER_LOG'], 'w').write(json.dumps({'args':sys.argv[1:], 'url':os.environ['J36_KERNEL_URL']}))\n")
            executable.chmod(0o755)
            marker = root / "not-executed"
            value = f"file:///a source with spaces/kernel.git?literal=$(touch '{marker}')"
            log = root / "log.json"
            environment = dict(os.environ, DIAMOND_PYTHON=str(executable), WRAPPER_LOG=str(log),
                               J36_KERNEL_URL=value, J36_UPDATE_KERNEL="1")
            for wrapper, board in (("build-j36-ultra.sh", "j36-ultra"),
                                   ("build-alcatel-diamond.sh", "alcatel-pixi7")):
                result = subprocess.run(["bash", str(checkout / wrapper), "--kernel-only",
                                         "--kernel-url", value], env=environment, cwd=root,
                                        capture_output=True, text=True, timeout=10)
                self.assertEqual(result.returncode, 0, result.stderr)
                record = json.loads(log.read_text())
                self.assertEqual(record['args'], [str(checkout / "device/common/build.py"),
                                                 board, "--kernel-only", "--kernel-url", value])
                self.assertEqual(record['url'], value)
                self.assertFalse(marker.exists())

if __name__ == "__main__":
    unittest.main()
