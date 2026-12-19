# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""The graphical launcher reuses each board's command and confirmation."""
import importlib.util
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("diamond_flash_gui", ROOT / "device/common/flash_gui.py")
gui = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gui)


class FlashGuiTests(unittest.TestCase):
    def test_all_four_flash_targets(self):
        self.assertEqual(set(gui.BOARDS), {"vizio-m260va-mx", "alcatel-pixi7", "j36-ultra", "joinet-j13"})
        for board in (gui.PIXI, gui.J36, gui.J13):
            for component in ("diamond", "apps", "splash"):
                with self.subTest(board=board, component=component):
                    write = gui.board_args(board, "write", component=component, package="my package")
                    self.assertEqual(write, [board, component, "--package", "my package", "--verify"])
                    check = gui.board_args(board, "check", component=component, package="my package")
                    self.assertEqual(check, write + ["--dry-run"])
        with self.assertRaises(ValueError):
            gui.board_args(gui.VIZIO, "write")

    def test_operations_are_board_specific(self):
        self.assertEqual(gui.board_args(gui.PIXI, "write", component="diagnostic", reboot=True),
                         [gui.PIXI, "diagnostic", "--reboot"])
        self.assertEqual(gui.board_args(gui.J36, "reboot"), [gui.J36, "--reboot"])
        self.assertEqual(gui.board_args(gui.J13, "backup", device="ABC", backup="new dir"),
                         [gui.J13, "recovery", "--serial", "ABC", "--backup", "new dir"])
        self.assertEqual(gui.board_args(gui.J13, "write", component="apps", image="one file"),
                         [gui.J13, "apps", "--image", "one file", "--verify"])
        with self.assertRaises(ValueError):
            gui.board_args(gui.J13, "write", image="unsupported")
        with self.assertRaises(ValueError):
            gui.board_args(gui.J36, "write", component="diagnostic")

    def test_confirmation_is_requested_before_sending_flash(self):
        child = ('import sys\n'
                 'print("WARNING: test only")\n'
                 'print("Type FLASH to write diamond on j36-ultra (before connecting the device): ", end="", flush=True)\n'
                 'print("Answer", repr(sys.stdin.readline().strip()))')
        reports = []
        ask = Mock()
        gui.run_cli(sys.executable, ["-c", child], reports.append, ask, Mock())
        ask.assert_called_once()
        self.assertIn("WARNING: test only", ask.call_args.args[0])
        self.assertIn("Answer 'FLASH'", "".join(reports))
        ask.side_effect = ValueError("Cancelled")
        with self.assertRaisesRegex(ValueError, "Cancelled"):
            gui.run_cli(sys.executable, ["-c", child], reports.append, ask, Mock())
