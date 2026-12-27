# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import unittest
import zipfile
from unittest.mock import patch


spec = importlib.util.spec_from_file_location("virtua_launcher", Path(__file__).with_name("virtua-launcher.py"))
launcher = importlib.util.module_from_spec(spec)
with patch.dict(sys.modules, {spec.name: launcher}), patch.object(
        sys, "path", [str(Path(__file__).resolve().parents[2] / "apps/apk-starter/src"), *sys.path]):
    spec.loader.exec_module(launcher)
    from apk_starter.diamond_library import Watch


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

    @patch.object(launcher, "check_card")
    def test_removal_is_scoped_to_the_selected_program(self, check):
        app = executable(self.installed / "Notes/bin/run")
        sibling = executable(app.parent / "Calendar")
        save = app.parent / "file.txt"
        save.write_text("keep")
        target = launcher.removal_target(app)
        self.assertEqual(target.root, self.installed)
        target.unlink()
        self.assertEqual([entry.program for entry in launcher.catalog()], [sibling])
        self.assertEqual(save.read_text(), "keep")
        managed = executable(self.public / "games/Pack/run")
        (managed.parent / ".diamond-package-owner").write_text("Pack")
        for path in (managed, executable(self.public / "other/run")):
            with self.assertRaises(RuntimeError):
                launcher.removal_target(path)
            self.assertTrue(path.is_file())
        self.assertEqual(check.call_count, 3)

    def test_control_channel_is_private_and_only_live_during_launcher(self):
        reader, writer = os.pipe()
        self.addCleanup(os.close, reader)
        os.set_blocking(reader, False)
        os.set_inheritable(writer, True)

        def run(guest_input):
            self.assertNotIn("DIAMOND_VIRTUA_CONTROL_FD", os.environ)
            self.assertFalse(os.get_inheritable(writer))
            guest_input(True)
            guest_input(False)
            return launcher.LIBRARY_EXIT

        with patch.dict(os.environ, DIAMOND_VIRTUA_CONTROL_FD=str(writer)), patch.object(launcher, "run", run):
            self.assertEqual(launcher.main(), launcher.LIBRARY_EXIT)
        self.assertEqual(os.read(reader, 2), b"PS")
        self.assertEqual(os.read(reader, 1), b"")

    def test_invalid_control_channel_cannot_write_to_stdout_or_a_file(self):
        with tempfile.TemporaryFile() as stream, patch.object(launcher, "run") as run:
            for value in ("bad", "1", str(stream.fileno())):
                with patch.dict(os.environ, DIAMOND_VIRTUA_CONTROL_FD=value), self.assertRaises(RuntimeError):
                    launcher.main()
            run.assert_not_called()

    @patch.object(launcher, "configure")
    @patch.object(launcher, "start_program")
    def test_direct_entry_hands_over_only_while_child_is_running(self, start, configure):
        program = executable(self.installed / "Notes")
        events = []
        start.return_value.wait.side_effect = lambda: events.append("wait") or 7
        with patch.dict(os.environ, DIAMOND_LAUNCH_ENTRY=str(program)):
            self.assertEqual(launcher.run(events.append), 7)
        self.assertEqual(events, [True, "wait", False])
        start.assert_called_once_with(program)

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

    def test_power_game_display_name_is_independent_of_its_identity(self):
        folder = self.installed / "power-ReganX-123456789abc"
        program = executable(folder / "Power Game")
        (folder / ".mixdbg-entry").write_text(program.name)
        (folder / "Content").mkdir()
        settings = folder / "Content/game.settings"
        settings.write_text('{"gameName":"Power Game"}')
        watch = Watch()
        item, = launcher.catalog(watch)
        self.assertEqual((item.label, item.key), ("Power Game", str(program)))
        settings.write_text('{"gameName":"ReganX"}')
        self.assertTrue(watch.changed())
        item, = launcher.catalog()
        self.assertEqual((item.label, item.key), ("ReganX", str(program)))
        (folder / "manifest.json").write_text('{"title":"Regan_X Deluxe","slug":"regan-x"}')
        item, = launcher.catalog()
        self.assertEqual((item.label, item.key), ("Regan_X Deluxe", str(program)))

    def test_power_game_icon_and_embedded_player(self):
        root = self.installed / "demo"
        player = executable(root / "bin/arm")
        (root / ".mixdbg-entry").write_text("bin/arm")
        content = root / "Content"
        content.mkdir()
        icon = content / "PowerGameIcon.png"
        icon.write_bytes(b"cover")
        watch = Watch()
        entry, = launcher.catalog(watch)
        self.assertEqual(entry.icon, icon)
        icon.write_bytes(b"updated cover")
        self.assertTrue(watch.changed())
        self.assertNotEqual(next(launcher.catalog(Watch())).revision, entry.revision)
        (player.parent / "icon.png").write_bytes(b"player cover")
        self.assertEqual(next(launcher.catalog()).icon, player.parent / "icon.png")
        (player.parent / "icon.png").unlink()
        icon.unlink()
        icon.symlink_to(player)
        self.assertIsNone(next(launcher.catalog()).icon)
        image = b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR" + b"\0\0\4\0" * 2
        with zipfile.ZipFile(player, "a") as archive:
            archive.writestr("icon.png", image)
            archive.writestr("Content/icon.png", b"unrelated")
        self.assertEqual(launcher.player_icon(player), image)
        self.assertIsNone(launcher.player_icon(icon))
        self.assertFalse((player.parent / "icon.png").exists())

    def test_title_handles_bad_or_missing_metadata(self):
        folder = self.installed / "demo"
        folder.mkdir(parents=True)
        name = folder / ".mixdbg-title"
        for bad in (b'\xff', b'{}', b'"\\u0000oops"', b'null', b'""', b'"\\ud800"', b'"' + b'a'*2048 + b'"'):
            name.write_bytes(bad)
            self.assertFalse(launcher.package_title(folder, lambda _: None, deployed=True))
        name.write_bytes(b'"Caf\\u00e9 \\"One\\""')
        self.assertEqual(launcher.package_title(folder, lambda _: None, deployed=True), 'Café "One"')
        name.unlink()
        other = self.installed / "private"
        other.write_text('"Hidden"')
        name.symlink_to(other)
        self.assertFalse(launcher.package_title(folder, lambda _: None, deployed=True))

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

    @patch.object(launcher, "check_card")
    @patch.object(launcher.subprocess, "Popen")
    def test_owned_public_copies_never_launch_outside_game_library(self, popen, check):
        for base in launcher.BASES:
            games = base / "games"
            root = games / "Example-1.0"
            cached = executable(root / "bin/run")
            helper = executable(root / "helper")
            (root / ".mixdbg-entry").write_text("bin/run")
            (games / "shortcut.desktop").write_text(
                "[Desktop Entry]\nName=Cached\nExec=Example-1.0/bin/run\n")
            self.assertIn(cached, [item.program for item in launcher.catalog()])
            (root / ".diamond-package-owner").write_bytes(b"Example-1.0")
            self.assertEqual(list(launcher.catalog()), [])
            for path in (cached, helper):
                with self.assertRaisesRegex(RuntimeError, "Game library"):
                    launcher.start_program(path)
            with patch.object(launcher, "configure"), patch.dict(
                    os.environ, DIAMOND_LAUNCH_ENTRY=str(cached)):
                self.assertEqual(launcher.main(), launcher.LIBRARY_EXIT)
            # The mirror may have lost its entry file during publication.
            (root / ".mixdbg-entry").unlink()
            self.assertEqual(list(launcher.catalog()), [])
        popen.assert_not_called()

    def test_only_exact_public_game_owners_are_reserved(self):
        public = self.public / "games"
        single = executable(public / "Single/Single")
        (single.parent / ".diamond-package-owner").write_bytes(b"Single")
        expected = [executable(self.installed / "Single"), executable(self.library / "Single/Single")]
        (self.library / "Single/.diamond-package-owner").write_bytes(b"Single")
        for folder, owner in (("Mismatch", "other"), ("Outside ID", "Outside ID"),
                              ("Tail", "Tail\n"), ("x" * 65, "x" * 65)):
            expected.append(executable(public / folder / "run"))
            (public / folder / ".diamond-package-owner").write_text(owner)
        raw = executable(public / "Unowned/run")
        marker = self.public / "unrelated"
        marker.write_text("Unowned")
        (raw.parent / ".diamond-package-owner").symlink_to(marker)
        expected.append(raw)
        self.assertTrue(launcher.managed_game(single))
        self.assertCountEqual([e.program for e in launcher.catalog()], expected)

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
