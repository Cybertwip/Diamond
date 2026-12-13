# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("box86_launcher", Path(__file__).with_name("box86-launcher.py"))
launcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(launcher)


class Box86Environment(unittest.TestCase):
    def test_mount_requires_dedicated_writable_profile(self):
        card = launcher.CARD
        valid = f"23 10 179:1 /.diamond-box86 {card} rw,nodev,nosuid - ext4 /dev/mmcblk1p1 rw"
        launcher.check_mount(card, valid)
        for invalid in ("", valid.replace("/.diamond-box86", "/.diamond-android"),
                        valid.replace("ext4", "tmpfs"), valid.replace("rw,nodev", "ro,nodev"),
                        valid.replace("nodev,", ""), valid + "\n" + valid):
            with self.assertRaises(RuntimeError):
                launcher.check_mount(card, invalid)

    @patch.object(launcher, "BOX64", False)
    def test_catalog_only_linux_elf32_i386(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            header = bytearray(52)
            header[:7] = b"\x7fELF\x01\x01\x01"
            header[16:18] = b"\x02\x00"
            header[18:20] = b"\x03\x00"
            header[24] = 1
            (root / "x86").write_bytes(header)
            (root / "alias").symlink_to(root / "x86")
            header[18] = 40
            (root / "arm").write_bytes(header)
            header[4] = 2
            header[18] = 62
            (root / "x64").write_bytes(header)
            (root / "windows.exe").write_bytes(b"MZ")
            self.assertEqual(launcher.catalog(root), [root / "x86"])
            with patch.object(launcher, "BOX64", True):
                self.assertEqual(launcher.catalog(root), [root / "x86"])  # truncated ELF64
                (root / "x64").write_bytes(header.ljust(64, b"\0"))
                self.assertEqual(set(launcher.catalog(root)), {root / "x86", root / "x64"})
                header[4] = 1
                (root / "x64").write_bytes(header.ljust(64, b"\0"))
                self.assertEqual(launcher.catalog(root), [root / "x86"])


if __name__ == "__main__":
    unittest.main()
