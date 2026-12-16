# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch


spec = importlib.util.spec_from_file_location("virtua_launcher", Path(__file__).with_name("virtua-launcher.py"))
launcher = importlib.util.module_from_spec(spec)
with patch.dict(sys.modules, {spec.name: launcher}), patch.object(
        sys, "path", [str(Path(__file__).resolve().parents[2] / "apps/apk-starter/src"), *sys.path]):
    spec.loader.exec_module(launcher)


def executable(path, machine=40, elf_class=1):
    path.parent.mkdir(parents=True, exist_ok=True)
    header = bytearray(64)
    header[:7] = b"\x7fELF" + bytes([elf_class, 1, 1])
    header[16:20] = bytes([2, 0, machine, 0])
    header[24] = 1
    path.write_bytes(header)
    return path


class VirtuaTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.public = root / "SD"
        self.installed = root / "profile/apps"
        self.library = self.public / "virtua"
        settings = patch.multiple(launcher, BASES=(self.public, root / "DIAMOND"),
                                  CARD=self.installed.parent, NATIVE=(1, 40),
                                  BOX="/usr/bin/box86", BOX64=False)
        settings.start()
        self.addCleanup(settings.stop)

    def test_collections_and_desktop_icons(self):
        game = executable(self.public / "games/Puzzle/launch", machine=3)
        installed = executable(self.installed / "Notes")
        tool = executable(self.library / "Tools/bin/edit")
        other = executable(self.library / "Tools/Other_Tool")
        icon = tool.parent.parent / "paper.png"
        icon.write_bytes(b"artwork")
        (icon.parent / "edit.desktop").write_text(
            "[Desktop Entry]\nName=Text Editor\nIcon=paper\nExec=bin/edit %F\n")
        installed.with_suffix(".svg").write_text("<svg/>")
        entries = list(launcher.catalog())
        self.assertCountEqual([e.program for e in entries], [game, installed, tool, other])
        by_name = {e.label: e for e in entries}
        self.assertEqual(by_name["Puzzle"].source, "Games")
        self.assertEqual(by_name["Notes"].source, "Installed")
        self.assertEqual(by_name["Notes"].icon, installed.with_suffix(".svg"))
        self.assertEqual(by_name["Text Editor"].icon, icon)
        self.assertIsNone(by_name["Other Tool"].icon)

    def test_installed_bundle_keeps_its_entry_point(self):
        program = executable(self.library / "Puzzle/bin/main")
        root = program.parent.parent
        executable(root / "helper")
        (root / ".mixdbg-entry").write_text("bin/main\n")
        (root / ".diamond-package-owner").write_text("Puzzle\n")
        (root / "icon.png").write_bytes(b"icon")
        entry, = launcher.catalog()
        self.assertEqual((entry.program, entry.label, entry.source, entry.icon),
                         (program, "Puzzle", "Installed", root / "icon.png"))
        (root / ".mixdbg-kind").write_text("windows\n")
        self.assertFalse(list(launcher.catalog()))

    def test_foreign_files_symlinks_and_invalid_entries_are_skipped(self):
        outside = executable(self.public / "android/elsewhere")
        for name in ("win.exe", "thing.apk", "driver.so", "lib.so.1"):
            executable(self.library / name)
        executable(self.library / "amd64", 62, 2)
        (self.library / "copy").symlink_to(outside)
        (self.library / "link").symlink_to(outside.parent)
        (self.library / "escape.desktop").write_text("[Desktop Entry]\nExec=../android/elsewhere\n")
        (self.library / "broken").write_bytes(b"\x7fELF")
        self.assertFalse(list(launcher.catalog()))

    @patch.object(launcher, "check_card")
    @patch.object(launcher.subprocess, "Popen")
    def test_launch_rechecks_program_and_keeps_companions(self, popen, check):
        program = executable(self.library / "App/run")
        launcher.start_program(program)
        self.assertEqual(popen.call_args.args[0], [str(program)])
        self.assertEqual(popen.call_args.kwargs["cwd"], program.parent)
        executable(program, machine=3)
        launcher.start_program(program)
        self.assertEqual(popen.call_args.args[0], ["/usr/bin/box86", str(program)])
        self.assertEqual(popen.call_args.kwargs["env"]["BOX86_PATH"], str(program.parent))
        program.write_bytes(b"no longer an executable")
        with self.assertRaises(RuntimeError):
            launcher.start_program(program)
        with self.assertRaises(RuntimeError):
            launcher.start_program(self.library / "../android/app")
        self.assertEqual(popen.call_count, 2)
        self.assertEqual(check.call_count, 4)
