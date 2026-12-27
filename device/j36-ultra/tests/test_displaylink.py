# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Exercise the J36 USB display path without touching a real display."""
from pathlib import Path
import subprocess
import tempfile
import unittest


class DisplayLink(unittest.TestCase):
    def test_mirror(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "displaylink"
            source = Path(__file__).with_name("displaylink.c").resolve()
            subprocess.run(["cc", "-std=gnu11", "-O2", "-Wall", "-Wextra", "-Werror",
                            str(source), "-o", str(exe)], check=True)
            subprocess.run([exe], cwd=tmp, check=True, timeout=15)


if __name__ == "__main__":
    unittest.main()
