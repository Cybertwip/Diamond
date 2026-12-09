# SPDX-License-Identifier: GPL-2.0-only
"""Exercise the real PM8916 shutdown sequence without PMIC or USB access."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

HERE = Path(__file__).resolve().parent


class PoweroffSequence(unittest.TestCase):
    def test_revision_order_and_failure_readbacks(self):
        compiler = shutil.which("cc")
        if compiler is None:
            self.skipTest("native C compiler is required")
        with tempfile.TemporaryDirectory() as tmp:
            executable = Path(tmp) / "poweroff-test"
            subprocess.run([compiler, "-std=c11", "-Wall", "-Wextra", "-Werror",
                            "-I", str(HERE), str(HERE / "tests/pm8916_poweroff_harness.c"),
                            "-o", str(executable)], check=True, capture_output=True)
            result = subprocess.run([str(executable)], check=True, capture_output=True, text=True)
            self.assertIn("all I/O failures", result.stdout)


if __name__ == "__main__":
    unittest.main()
