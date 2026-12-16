# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Run with GTK4 under Xvfb. No mounted cards, guest execution or packages required."""
import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch


try:
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gio, GLib, Gtk
except (ImportError, ValueError):
    Gtk = None

SOURCE = Path(__file__).resolve().parents[2] / "apps/apk-starter/src"


class TileLayout(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(sys, "path", [str(SOURCE), *sys.path]))
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_compact_moves_across_rows_in_both_directions(self):
        from apk_starter.diamond_layout import compact, move
        keys = list("abcdefg")
        order = move(keys, "f", "b")
        self.assertEqual(order, list("afbcdeg"))
        self.assertEqual(move(order, "f", "e"), keys)
        self.assertEqual(compact("acdegh", order), list("acdegh"))
        self.assertEqual(compact("abcgh", ["g", "a", "a", "x"]), list("gabch"))

    def test_private_orders_ignore_corruption_aliases_and_missing_card(self):
        from apk_starter.diamond_layout import load_order, save_order
        path = self.home / "tiles.json"
        order = ["Books", "A", "B"]
        save_order(path, order)
        self.assertEqual(load_order(path), order)
        self.assertEqual(path.stat().st_mode & 0o077, 0)
        other = self.home / "linked"
        other.symlink_to(path)
        self.assertEqual(load_order(other), [])
        save_order(other, ["other"])
        self.assertEqual(load_order(path), order)
        for data in ("{}", "bad", "[1, 2]", "[\"ok\", null]"):
            path.write_text(data)
            self.assertEqual(load_order(path), [])
        with self.assertRaises(OSError):
            save_order(self.home / "removed" / "tiles.json", order)


@unittest.skipUnless(Gtk is not None and (os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY")),
                     "requires GTK4 and a display (e.g. xvfb-run)")
class LauncherTiles(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, HOME=str(self.home)))
        self.enterContext(patch.object(sys, "path", [str(SOURCE), *sys.path]))

    def until(self, condition):
        deadline = time.monotonic() + 8
        while not condition():
            if time.monotonic() >= deadline:
                self.fail(f"GTK did not reach {condition!r}")
            GLib.MainContext.default().iteration(False)
            time.sleep(0.002)

    def test_android_launch_manage_and_add_from_empty(self):
        from apk_starter import diamond, gui
        from apk_starter.diamond_tiles import Collection
        from apk_starter.gui_model import AppRow
        from apk_starter.paths import Paths

        app = Gtk.Application(application_id="org.diamond.TestAndroid",
                              flags=Gio.ApplicationFlags.NON_UNIQUE)
        app.register(None)
        paths = Paths(self.home / "data", self.home / "cache", self.home / "prefix")
        paths.data_home.mkdir()
        rows = [AppRow("org.example." + name.lower(), name, "1", 1, None, None, None, None, True)
                for name in ("Atlas", "Books", "Camera", "Date", "Editor", "Forecast")]
        self.enterContext(patch.object(gui, "load_rows", return_value=rows))
        window = gui.Window(app, paths, None, [], env={diamond.FLAG: "1"})
        self.addCleanup(window.close)
        window.set_default_size(640, 480)
        window.present()
        panel = window.collection
        self.until(lambda: window.showing_collection() and panel.width >= 500 and
                   len(panel.buttons) == len(rows) + 1 and panel.buttons[1][0].get_width() >= 90)
        self.assertGreater(panel.buttons[0][0].get_width(), panel.buttons[1][0].get_width())
        with patch.object(window, "start") as start:
            original = panel.keys.copy()
            panel.arrange.emit("clicked")
            panel.buttons[5][0].emit("clicked")
            panel.buttons[0][0].emit("clicked")
            self.assertEqual(panel.keys, [original[5], *original[:5], original[6]])
            start.assert_not_called()
            panel.done.emit("clicked")
            self.assertTrue((paths.data_home / "tiles.json").is_file())
            window.show_rows(rows[1:])
            self.assertEqual(panel.keys, [original[5], *original[1:5], original[6]])
            panel.arrange.emit("clicked")
            panel.reset.emit("clicked")
            panel.cancel.emit("clicked")
            self.assertEqual(panel.keys[0], original[5])
            panel.arrange.emit("clicked")
            panel.reset.emit("clicked")
            panel.done.emit("clicked")
            window.show_rows(rows)
            self.assertEqual(panel.keys, original)
            panel.buttons[1][0].emit("clicked")
            start.assert_called_once_with(rows[1].package, None)
        panel.commands[0].emit("clicked")
        self.assertFalse(window.showing_collection())
        window.stack.get_child_by_name("list").get_first_child().emit("clicked")
        self.assertTrue(window.showing_collection())

        window.show_rows([])
        self.assertEqual(len(panel.buttons), 2)
        parts = [self.home / "base.apk", self.home / "config.apk"]

        def pickers():
            return [w for w in Gtk.Window.get_toplevels()
                    if w.get_transient_for() == window and isinstance(w.get_child(), Collection)]

        with patch.object(diamond, "catalog", return_value=[parts]), patch.object(window, "install") as install:
            panel.buttons[-1][0].emit("clicked")
            self.until(pickers)
            install.assert_not_called()
            pickers()[0].get_child().buttons[0][0].emit("clicked")
            install.assert_called_once_with(parts, expected_package=None)

    def test_windows_launch_confirm_install_and_empty_refresh(self):
        spec = importlib.util.spec_from_file_location("launcher", Path(__file__).with_name("box86-launcher.py"))
        launcher = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(launcher)
        apps = [(self.home / "Atlas.exe", "Atlas   ·   Portable"),
                (self.home / "Editor.msi", "Editor   ·   Installer")]
        child = Mock(returncode=0)
        child.poll.return_value = 0
        start = Mock(return_value=child)

        def exercise(app, argv):
            app.register(None)
            app.activate()
            window = app.get_active_window()
            self.addCleanup(window.close)
            window.set_default_size(1024, 600)
            panel = window.get_child()
            self.until(lambda: panel.width >= 900 and len(panel.buttons) == 3)
            panel.arrange.emit("clicked")
            panel.buttons[1][0].emit("clicked")
            panel.buttons[0][0].emit("clicked")
            panel.done.emit("clicked")
            start.assert_not_called()
            panel.commands[0].emit("clicked")
            self.until(lambda: len(panel.buttons) == 3)
            self.assertEqual(panel.keys[0], str(apps[1][0]))
            panel.arrange.emit("clicked")
            panel.reset.emit("clicked")
            panel.done.emit("clicked")
            panel.buttons[0][0].emit("clicked")
            start.assert_called_once_with(apps[0][0], {})
            self.until(window.get_visible)
            panel.buttons[1][0].emit("clicked")
            confirm = next(w for w in Gtk.Window.get_toplevels() if isinstance(w, Gtk.MessageDialog))
            self.assertEqual(start.call_count, 1)
            confirm.response(Gtk.ResponseType.ACCEPT)
            start.assert_called_with(apps[1][0], {})
            self.until(lambda: window.get_visible() and panel.commands[0].get_sensitive())
            apps.clear()
            panel.commands[0].emit("clicked")
            self.until(lambda: len(panel.buttons) == 2)
            panel.buttons[0][0].emit("clicked")
            self.assertIn("windows/", panel.notice.get_text())
            self.assertEqual(start.call_count, 2)
            return 0

        with patch.multiple(launcher, WINDOWS_CARD=self.home, WINDOWS_LAUNCHER=sys.executable,
                            configure=Mock(return_value={}), check_mount=Mock(), private_dir=Mock(),
                            windows_catalog=lambda: apps, start_program=start), \
                patch.object(Gtk.Application, "run", exercise):
            self.assertEqual(launcher.main(), 0)


if __name__ == "__main__":
    unittest.main()
