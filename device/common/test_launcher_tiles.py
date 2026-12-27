# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Run with GTK4 under Xvfb. No mounted cards, guest execution or packages required."""
import importlib.util
import os
from pathlib import Path
import socket
import struct
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import ANY, Mock, patch
import zipfile
import zlib


try:
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gio, GLib, Gtk
except (ImportError, ValueError):
    Gtk = None

SOURCE = Path(__file__).resolve().parents[2] / "apps/apk-starter/src"


class TileLayout(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(sys, "path", [str(SOURCE), str(SOURCE.parent / "tests"), *sys.path]))
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_compact_moves_across_rows_in_both_directions(self):
        from apk_starter.diamond_layout import compact, move
        keys = list("abcdefg")
        order = move(keys, "f", "b")
        self.assertEqual(order, list("afbcdeg"))
        self.assertEqual(move(order, "f", "e"), keys)
        self.assertEqual(compact("acdegh", order), list("acdegh"))
        self.assertEqual(compact("abcgh", ["g", "a", "a", "x"]), list("gabch"))

    def test_private_removal_does_not_follow_links_or_remove_neighbors(self):
        from apk_starter.diamond_library import ProgramFile
        root = self.home.resolve()
        folder = root / "Tools"
        folder.mkdir()
        saved = folder / "data.sav"
        saved.write_bytes(b"keep")
        program = folder / "app"
        program.write_bytes(b"program")
        item = ProgramFile(root, program)
        program.unlink()
        program.symlink_to(saved)
        with self.assertRaises(ValueError):
            item.unlink()
        program.unlink()
        program.write_bytes(b"new")
        with self.assertRaises(ValueError):
            item.unlink()
        ProgramFile(root, program).unlink()
        self.assertFalse(program.exists())
        self.assertEqual(saved.read_bytes(), b"keep")

    def test_public_removal_survives_rescan_and_restore_keeps_source(self):
        from apk_starter.diamond_library import ProgramFile, RemovedPrograms
        root = self.home.resolve()
        store = root / "removed.json"
        app = root / "public.exe"
        app.write_bytes(b"portable")
        RemovedPrograms(store).remove(ProgramFile(root, app))
        self.assertTrue(RemovedPrograms(store).contains(app))
        self.assertEqual(app.read_bytes(), b"portable")
        RemovedPrograms(store).restore(app)
        self.assertFalse(RemovedPrograms(store).contains(app))
        RemovedPrograms(store).remove(ProgramFile(root, app))
        app.write_bytes(b"another program")
        self.assertFalse(RemovedPrograms(store).contains(app))

    def test_browser_shows_only_the_current_directory_and_allowed_roots(self):
        from apk_starter.diamond_library import Watch, read_folder
        sd, usb = [self.home / root / "windows" for root in ("SD", "DIAMOND")]
        watch = Watch()
        self.assertEqual(read_folder((sd, usb), None, watch), (None, [], []))
        sub = sd / "Games" / "Puzzle"
        sub.mkdir(parents=True)
        package = sub / "Puzzle.exe"
        package.touch()
        (sd / ".private").mkdir()
        (sd / "Alias").symlink_to(sub)
        (sd / "bad:name").mkdir()
        self.assertTrue(watch.changed())
        self.assertEqual(read_folder((sd, usb), None, Watch()), (sd, [sd / "Games"], []))
        self.assertEqual(read_folder((sd, usb), sub, Watch()), (sub, [], [package]))
        usb.mkdir(parents=True)
        self.assertEqual(read_folder((sd, usb), None, Watch()), (None, [sd, usb], []))
        for path in (sd / ".private", sd / "Alias", sd / "../windows", self.home, self.home / "SD"):
            with self.assertRaises(OSError):
                read_folder((sd, usb), path, Watch())

    def test_bundle_icon_is_read_without_unpacking(self):
        from apk_starter.diamond_icons import android_icon
        from apkgen import Res, arsc_table, axml_manifest, make_apk, png_bytes
        image = png_bytes(64, 64)
        table, ids = arsc_table("org.example.demo", [Res("mipmap", "icon", {"xhdpi": "res/icon.png"})])
        apk = make_apk(self.home / "demo.apk", manifest=axml_manifest(icon=ids["mipmap/icon"]),
                       arsc=table, files={"res/icon.png": image})
        self.assertEqual(android_icon([apk]), image)
        bundle = self.home / "demo.apks"
        with zipfile.ZipFile(bundle, "w") as archive:
            archive.write(apk, "splits/base-master.apk")
        self.assertEqual(android_icon([bundle]), image)
        self.assertEqual(set(self.home.iterdir()), {apk, bundle})

    def test_pe32_and_pe32_plus_group_icon_and_installer_sidecar(self):
        from apk_starter.diamond_icons import windows_icon
        from apkgen import png_bytes
        icon = png_bytes(64, 64)
        for magic, optional, resource in ((0x10b, 224, 112), (0x20b, 240, 128)):
            # An inert PE resource tree containing a single main icon.
            raw = bytearray(2048)
            raw[:2] = b"MZ"
            struct.pack_into("<I", raw, 60, 64)
            raw[64:68] = b"PE\0\0"
            struct.pack_into("<H12xH", raw, 70, 1, optional)
            struct.pack_into("<H", raw, 88, magic)
            struct.pack_into("<II", raw, 88 + resource, 4096, 1536)
            struct.pack_into("<III", raw, 88 + optional + 12, 4096, 1536, 512)
            for pos, pairs in ((0, [(3, 40), (14, 80)]), (40, [(7, 120)]), (80, [(1, 160)])):
                struct.pack_into("<H", raw, 512 + pos + 14, len(pairs))
                for i, (key, address) in enumerate(pairs):
                    struct.pack_into("<II", raw, 512 + pos + 16 + i * 8, key, 0x80000000 | address)
            for pos, leaf, address, length in ((120, 200, 300, len(icon)), (160, 216, 240, 20)):
                struct.pack_into("<HII", raw, 512 + pos + 14, 1, 1033, leaf)
                struct.pack_into("<II", raw, 512 + leaf, 4096 + address, length)
            struct.pack_into("<HHHBBBBHHIH", raw, 752, 0, 1, 1, 64, 64, 0, 0, 1, 32, len(icon), 7)
            raw[812:812 + len(icon)] = icon
            exe = self.home / "editor.exe"
            exe.write_bytes(raw)
            self.assertEqual(windows_icon(exe), icon)
            exe.write_bytes(raw[:820])
            self.assertIsNone(windows_icon(exe))
        setup = self.home / "setup.msi"
        setup.touch()
        setup.with_suffix(".ico").write_bytes(
            struct.pack("<HHHBBBBHHII", 0, 1, 1, 64, 64, 0, 0, 1, 32, len(icon), 22) + icon)
        self.assertEqual(windows_icon(setup), icon)

    def test_executable_titles_read_version_strings_without_icons(self):
        from apk_starter.diamond_icons import windows_title

        def utf16(text):
            return (text + "\0").encode("utf-16le")

        def block(key, value=b"", children=(), kind=1):
            raw = bytearray(struct.pack("<HHH", 0, len(value) // (2 if kind else 1), kind) + utf16(key))
            for piece in (value, *children):
                raw.extend(bytes(-len(raw) % 4) + piece)
            struct.pack_into("<H", raw, 0, len(raw))
            return raw

        def executable(magic, entries):
            table = block("040904b0", children=[block(k, utf16(v)) for k, v in entries])
            info = block("StringFileInfo", children=[table])
            data = block("VS_VERSION_INFO", bytes(52), [info], kind=0)
            raw = bytearray(768)
            raw[:2] = b"MZ"
            struct.pack_into("<I4s", raw, 60, 64, b"PE\0\0")
            optional, resource = (224, 112) if magic == 0x10b else (240, 128)
            struct.pack_into("<H12xH", raw, 70, 1, optional)
            struct.pack_into("<H", raw, 88, magic)
            struct.pack_into("<II", raw, 88 + resource, 4096, 256 + len(data))
            struct.pack_into("<III", raw, 88 + optional + 12, 4096, 256 + len(data), 512)
            for pos, name, ref in ((0, 16, 0x80000020), (32, 1, 0x80000040), (64, 1033, 96)):
                struct.pack_into("<HII", raw, 512 + pos + 14, 1, name, ref)
            struct.pack_into("<II", raw, 608, 4096 + 256, len(data))
            return raw + data

        exe = self.home / "a.EXE"
        for magic in (0x10b, 0x20b):
            entries = [("ProductName", "Suite"), ("FileDescription", "  Éditeur  棋  ")]
            raw = executable(magic, entries)
            exe.write_bytes(raw)
            self.assertEqual(windows_title(exe), "Éditeur 棋")
            exe.write_bytes(executable(magic, entries[:1] + [("FileDescription", " \t")]))
            self.assertEqual(windows_title(exe), "Suite")
            for invalid in [raw[:-1], raw[:768] + bytes(len(raw) - 768),
                            executable(magic, [("OriginalFilename", "wrong.exe")]),
                            executable(magic, [("FileDescription", "wrong\u202eexe")])]:
                exe.write_bytes(invalid)
                self.assertIsNone(windows_title(exe))

    def test_paletted_binary_icon_and_mask(self):
        from apk_starter.diamond_icons import windows_icon
        # Two padded scan lines, bottom first. Red, green, red on top,
        # with the central pixel transparent. No external image codec.
        for bits, top, bottom in ((1, b"\x40", b"\xa0"), (4, b"\x01\x00", b"\x10\x10"),
                                  (8, b"\x00\x01\x00", b"\x01\x00\x01")):
            dib = struct.pack("<IiiHH6I", 40, 3, 4, 1, bits, 0, 0, 0, 0, 2, 0)
            dib += bytes.fromhex("0000ff00 00ff0000")
            dib += bottom.ljust(4, b"\0") + top.ljust(4, b"\0") + bytes.fromhex("00000000 40000000")
            exe = self.home / "installer.exe"
            exe.with_suffix(".ico").write_bytes(
                struct.pack("<HHHBBBBHHII", 0, 1, 1, 3, 2, 2, 0, 1, bits, len(dib), 22) + dib)
            png = windows_icon(exe)
            self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
            self.assertEqual(struct.unpack_from(">II", png, 16), (3, 2))
            self.assertEqual(zlib.decompress(png[41:]), bytes.fromhex(
                "00 ff0000ff 00ff0000 ff0000ff 00 00ff00ff ff0000ff 00ff00ff"))

    def test_bitmap_icon_depths_and_alpha_precedence(self):
        from apk_starter.diamond_icons import _resource_image
        for bits, compression, data, expected in (
            (16, 0, "007c0000 00000000", "ff0000ff"),
            (16, 3, "00f80000 e0070000 1f000000 e0070000 00000000", "00ff00ff"),
            (24, 0, "12345600 00000000", "563412ff"),
            (32, 0, "12345600 00000000", "563412ff"),
            (32, 0, "12345680 80000000", "56341280"),
            (32, 0, "123456ff", "563412ff"),
        ):
            dib = struct.pack("<IiiHH6I", 40, 1, 2, 1, bits, compression, 0, 0, 0, 0, 0)
            png = _resource_image(dib + bytes.fromhex(data))
            self.assertEqual(zlib.decompress(png[41:]), b"\0" + bytes.fromhex(expected))

    def test_invalid_icon_frame_falls_through(self):
        from apk_starter.diamond_icons import _ico, _resource_image
        from apkgen import png_bytes
        png = png_bytes(32, 32)
        bad = struct.pack("<IiiHH6I", 40, 64, 128, 1, 4, 0, 0, 0, 0, 0, 0)
        ico = (struct.pack("<HHH", 0, 1, 2) +
               struct.pack("<BBBBHHII", 64, 64, 0, 0, 1, 4, len(bad), 38) +
               struct.pack("<BBBBHHII", 32, 32, 0, 0, 1, 32, len(png), 38 + len(bad)) + bad + png)
        self.assertEqual(_ico(ico), png)
        for end in (4, 8, 30, 39, len(ico) - 1):
            self.assertIsNone(_ico(ico[:end]))
        for width, height, bits, compression in ((-1, 2, 24, 0), (257, 2, 32, 0), (1, 3, 4, 0),
                                                  (1, 2, 8, 1), (1, 2, 16, 3)):
            dib = struct.pack("<IiiHH6I", 40, width, height, 1, bits, compression, 0, 0, 0, 0, 0)
            self.assertIsNone(_resource_image(dib + bytes(2048)))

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
    @classmethod
    def setUpClass(cls):
        settings = Gtk.Settings.get_default()
        key = "gtk-enable-animations"
        cls.addClassCleanup(settings.set_property, key, settings.get_property(key))
        settings.set_property(key, True)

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

    def test_launcher_button_asks_once_for_selected_app_without_launching(self):
        from apk_starter.diamond_tiles import Gdk, Launcher, Tile
        send, listener = socket.socketpair(type=socket.SOCK_DGRAM)
        self.addCleanup(send.close)
        self.enterContext(patch.dict(os.environ, DIAMOND_LAUNCHER_BUTTON_FD=str(listener.detach())))
        window = Gtk.Window(default_width=640, default_height=480)
        self.addCleanup(window.close)
        stack = Gtk.Stack()
        panel = Launcher(window, stack, "Virtua", self.home / "order", guest_input=Mock())
        window.set_child(stack)
        window.present()
        start, remove = Mock(), Mock()
        panel.populate([Tile("Notes", "", "app", start, uninstall=lambda: panel.confirm_removal(
            "app", "Keep saves.", remove)), Tile("Game library", "", "library", start)], 1)
        self.until(lambda: window.get_focus() == panel.tiles["app"][1] and panel.get_mapped())
        with patch.object(window, "is_active", return_value=True):
            send.send(b"S")
            self.until(lambda: panel.picked == "app")
            panel._key(None, Gdk.KEY_Right, 0, 0)
            self.assertEqual(panel.keys, ["library", "app"])
            send.send(b"S")
            self.until(lambda: panel.draft is None)
            self.assertEqual(panel.order, ["library", "app"])
            send.send(b"Y")
            self.until(lambda: panel.confirmation is not None)
        dialog = panel.confirmation
        self.until(lambda: dialog.card.get_width() > 0)
        self.assertIs(window.get_focus(), dialog.cancel)
        self.assertFalse(panel.content.get_can_target())
        ok, bounds = dialog.card.compute_bounds(panel.overlay)
        self.assertTrue(ok)
        self.assertAlmostEqual(bounds.origin.x + bounds.size.width / 2, panel.overlay.get_width() / 2, delta=1)
        self.assertAlmostEqual(bounds.origin.y + bounds.size.height / 2, panel.overlay.get_height() / 2, delta=1)
        self.assertIs(dialog.get_root(), window)
        panel._key(None, Gdk.KEY_x, 0, 0)
        self.assertIs(panel.confirmation, dialog)
        panel._key(None, Gdk.KEY_Return, 0, 0)
        self.assertTrue(panel.content.get_can_target())
        remove.assert_not_called()
        panel._key(None, Gdk.KEY_y, 0, 0)
        panel._key(None, Gdk.KEY_Right, 0, 0)
        panel._key(None, Gdk.KEY_Return, 0, 0)
        remove.assert_called_once_with()
        self.assertNotIn("inbox", panel.tiles)
        for key in ("library",):
            panel.tiles[key][1].grab_focus()
            panel._key(None, Gdk.KEY_y, 0, 0)
            self.assertIsNone(panel.confirmation)
        start.assert_not_called()
        panel.reload = Mock()
        for reply in (b"E", b"K"):
            panel.uninstall_package("win.game", 1234)
            self.assertFalse(panel.is_sensitive())
            self.assertEqual(send.recv(96), b"U1234 win.game")
            send.send(reply)
            self.until(panel.is_sensitive)
            self.assertEqual(bool(panel.reload.call_args.args[0]), reply == b"E")

    def test_touch_hold_rearranges_and_stale_prompt_cannot_remove_replacement(self):
        from apk_starter.diamond_tiles import Launcher, Tile
        window = Gtk.Window(default_width=640, default_height=480)
        self.addCleanup(window.close)
        stack = Gtk.Stack()
        panel = Launcher(window, stack, "Virtua", self.home / "order")
        window.set_child(stack)
        window.present()
        start, remove = Mock(), Mock()
        panel.populate([Tile("Notes", "", "a", start), Tile("Other", "", "b", start)], 2)
        first = panel.tiles["a"][1]
        self.until(lambda: panel.width >= 500 and first.get_width() > 100)
        ok, rect = first.compute_bounds(panel.scroll)
        self.assertTrue(ok)
        gesture = Mock()
        panel._pressed(gesture, rect.origin.x + 25, rect.origin.y + 25)
        gesture.set_state.assert_called_once_with(Gtk.EventSequenceState.CLAIMED)
        self.assertEqual(panel.picked, "a")
        ok, dest = panel.tiles["b"][1].compute_bounds(panel.scroll)
        self.assertTrue(ok)
        drag = Mock()
        drag.get_start_point.return_value = True, rect.origin.x + 25, rect.origin.y + 25
        dx = dest.origin.x - rect.origin.x
        dy = dest.origin.y - rect.origin.y
        panel._drag_update(drag, dx, dy)
        self.assertEqual(panel.keys, ["b", "a"])
        self.assertFalse(panel.order_path.exists())
        panel._drag_end(drag, dx, dy)
        self.assertIsNone(panel.draft)
        self.assertEqual(panel.order, ["b", "a"])
        settings = Mock()
        panel.populate([Tile("Notes", "", "a", start, settings=settings), Tile("Other", "", "b", start)], 2)
        with patch.object(panel, "_tile_at", return_value="a"):
            panel._pressed(gesture, 20, 20)
            panel._drag_end(drag, 0, 0)
            settings.assert_called_once_with()
            panel._pressed(gesture, 20, 20)
            panel._drag_end(drag, 30, 0)
            settings.assert_called_once_with()
        start.assert_not_called()
        panel.confirm_removal("a", "Remove Notes.", remove)
        panel.populate([Tile("New notes", "", "a", start, revision=2)], 1)
        panel.confirmation.confirm.emit("clicked")
        remove.assert_not_called()
        self.assertIsNone(panel.confirmation)

    def test_android_tiles_follow_external_installs_without_file_monitor(self):
        import json
        from apk_starter import diamond, gui
        from apk_starter.diamond_tiles import _texture, _platform_icon
        from apk_starter.paths import Paths
        self.enterContext(patch.object(sys, "path", [str(SOURCE.parent / "tests"), *sys.path]))
        from apkgen import png_bytes
        app = Gtk.Application(application_id="org.diamond.TestLiveApps", flags=Gio.ApplicationFlags.NON_UNIQUE)
        app.register(None)
        paths = Paths(self.home / "data", self.home / "cache", self.home / "prefix")
        self.enterContext(patch.object(diamond, "ensure_aurora"))
        window = gui.Window(app, paths, None, [], env={diamond.FLAG: "1"})
        self.addCleanup(window.close)
        if window.apps_monitor:
            window.apps_monitor.cancel()
        window.present()
        panel = window.collection
        self.until(lambda: panel.get_mapped() and panel.discovery.watch and not window.jobs)
        self.assertIn(gui.aurora.PACKAGE, panel.tiles)
        self.assertFalse(hasattr(panel, "store"))
        self.assertFalse(hasattr(panel, "manage"))
        pkg = "org.example.reader"
        paths.apk(pkg).touch()
        paths.icon(pkg).write_bytes(png_bytes(192, 192))
        self.assertIsNotNone(_texture(paths.icon(pkg)))
        meta = paths.meta(pkg)
        tmp = meta.with_suffix(".tmp")
        tmp.write_text(json.dumps({"package": pkg, "label": "Reader"}))
        tmp.replace(meta)
        self.until(lambda: pkg in panel.tiles)
        icon = panel.tiles[pkg][1].get_child().get_first_child().get_paintable()
        self.assertIsNotNone(icon)
        self.assertNotEqual(icon, _platform_icon("android"))
        meta.unlink()
        self.until(lambda: pkg not in panel.tiles)

    def test_unified_collection_live_artwork_and_guest_dispatch(self):
        import json
        from apk_starter import diamond, diamond_virtua, gui
        from apk_starter.diamond_tiles import _platform_icon
        from apk_starter.paths import Paths
        self.enterContext(patch.object(sys, "path", [str(SOURCE.parent / "tests"), *sys.path]))
        from apkgen import png_bytes
        runtimes = {}
        for name in ("virtua", "box86"):
            spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name + "-launcher.py"))
            module = importlib.util.module_from_spec(spec)
            self.enterContext(patch.dict(sys.modules, {name: module}))
            spec.loader.exec_module(module)
            runtimes[name] = module
        art = self.home / "Virtua"
        win = self.home / "Installed"
        linux = self.home / "linux"
        windows = self.home / "windows"
        for path in (art, win, linux, windows):
            path.mkdir(mode=0o700)
        self.enterContext(patch.multiple(diamond_virtua, _runtime=runtimes.get, DEPLOYMENTS=art))
        self.enterContext(patch.multiple(runtimes["virtua"], CARD=linux, BASES=(), check_card=Mock()))
        self.enterContext(patch.multiple(runtimes["box86"], WINDOWS_CARD=windows, DEPLOYMENTS=win,
                                         WINDOWS_FOLDERS=(), is_windows_package=lambda _: True))
        self.enterContext(patch.object(diamond, "ensure_aurora"))
        send, listener = socket.socketpair(type=socket.SOCK_DGRAM)
        send.settimeout(1)
        self.addCleanup(send.close)
        read, write = os.pipe()
        self.addCleanup(os.close, read)
        env = {diamond.FLAG: "1", diamond_virtua.FLAG: "1", "DIAMOND_TASKS": "1",
               "DIAMOND_LAUNCHER_CONTROL_FD": str(write), "DIAMOND_LAUNCHER_BUTTON_FD": str(listener.detach())}
        self.enterContext(patch.dict(os.environ, env))
        app = Gtk.Application(application_id="org.diamond.TestVirtua", flags=Gio.ApplicationFlags.NON_UNIQUE)
        app.register(None)
        paths = Paths(self.home / "data", self.home / "cache", self.home / "prefix")
        paths.apps_dir().mkdir(parents=True)
        apk = "org.example.reader"
        icon = png_bytes(64, 64)
        paths.apk(apk).touch()
        paths.icon(apk).write_bytes(icon)
        paths.meta(apk).write_text(json.dumps({"package": apk, "label": "Reader"}))
        store = gui.aurora.PACKAGE
        paths.apk(store).touch()
        paths.icon(store).write_bytes(icon)
        paths.meta(store).write_text(json.dumps({"package": store, "label": "Aurora Store"}))
        window = gui.Window(app, paths, None, [], env=env)
        self.addCleanup(window.close)
        window.present()
        panel = window.collection
        self.until(lambda: panel.discovery.watch and apk in panel.tiles and panel.get_mapped())
        self.assertEqual(panel.title.get_text(), "Virtua")
        self.assertTrue(panel.selection_only)
        self.assertEqual(os.read(read, 1), b"S")
        self.assertNotIn("inbox", panel.tiles)
        self.assertNotIn("library", panel.tiles)
        self.assertNotIn("store", panel.tiles)
        self.assertIn(gui.aurora.PACKAGE, panel.tiles)
        self.assertFalse(hasattr(panel, "store"))
        native = art / "power-ReganX-123456789abc"
        native.mkdir()
        (native / ".mixdbg-entry").write_text("Power Game")
        label = native / ".mixdbg-title"
        label.write_text('"Power Game"')
        (native / "icon.png").write_bytes(icon)
        folder = win / "HALO"
        folder.mkdir()
        program = folder / "HALO-CE.exe"
        program.write_bytes(b"MZ")
        program.with_suffix(".ico").write_bytes(
            struct.pack("<HHHBBBBHHII", 0, 1, 1, 64, 64, 0, 0, 1, 32, len(icon), 22) + icon)
        (folder / ".mixdbg-kind").write_bytes(b"windows\n")
        (folder / ".mixdbg-entry").write_text(program.name)
        self.until(lambda: str(native) in panel.tiles and str(program) in panel.tiles and
                   panel.tiles[str(program)][0].icon == icon)
        self.assertEqual(panel.tiles[str(native)][0].name, "Power Game")
        label.write_text('"ReganX"')
        self.until(lambda: panel.tiles[str(native)][0].name == "ReganX")
        self.assertEqual(sum(tile.name == "ReganX" for tile, _ in panel.tiles.values()), 1)
        for key, platform in [(apk, "android"), (str(program), "windows"), (str(native), "")]:
            tile, button = panel.tiles[key]
            image = button.get_child().get_first_child().get_paintable()
            self.assertIsNotNone(image)
            if platform:
                self.assertNotEqual(image, _platform_icon(platform))
            tile.activate()
            self.assertEqual(send.recv(4096), b"G" + key.encode())
            with patch.dict(os.environ, DIAMOND_LAUNCH_LABELS="1"):
                panel.request(key)
                self.assertEqual(send.recv(4096), b"G" + key.encode() + b"\t" + tile.name.encode())
        game = folder / "HALO CE [Portable]" / "haloce.exe"
        game.parent.mkdir()
        game.write_bytes(b"MZ")
        self.until(lambda: str(game) in panel.tiles)
        self.assertIn(str(program), panel.tiles)
        self.assertNotIn("library", panel.tiles)
        panel.tiles[str(game)][0].activate()
        self.assertEqual(send.recv(4096), b"G" + os.fsencode(game))
        (folder / ".mixdbg-entry").unlink()
        self.until(lambda: str(program) not in panel.tiles and str(game) not in panel.tiles)
        self.assertIn(apk, panel.tiles)
        # Use the same button channel as the J36 while a different app is
        # selected in the manager. Y must target the focused store card.
        self.until(lambda: panel.tiles[store][0].icon == paths.icon(store) and not window.jobs)
        self.assertEqual(panel.keys.count(store), 1)
        window.selected = apk
        store_button = panel.tiles[store][1]
        artwork = store_button.get_child().get_first_child().get_paintable()
        self.assertIsNotNone(artwork)
        self.assertNotEqual(artwork, _platform_icon("android"))
        store_button.grab_focus()
        self.assertTrue(panel.settings_icon.get_visible())
        self.assertEqual(panel.controls.get_text(), "Y")
        with patch.object(window, "is_active", return_value=True):
            send.send(b"Y")
            self.until(lambda: not window.showing_collection())
        self.assertEqual(window.selected, store)
        self.assertEqual(window.page, "details")
        self.assertIsNone(panel.confirmation)

    def test_guest_requests_are_atomic_and_do_not_own_the_collection(self):
        from apk_starter.diamond_tiles import Launcher
        panel = Mock()
        request = self.home / "request"
        link = os.link
        def publish(src, dest):
            self.assertEqual(dest, "/tmp/.diamond-open")
            link(src, request)
        with patch.dict(os.environ, DIAMOND_TASKS="1"), patch.object(os, "link", publish):
            for entry in ("org.example.app", "/volumes/SD/windows/Example Game.exe", "/tmp/SD/virtua/Run"):
                self.assertTrue(Launcher.request(panel, entry))
                self.assertTrue(Launcher.request(panel, "another.app"))
                self.assertEqual(request.stat().st_mode & 0o777, 0o600)
                self.assertEqual(request.read_text(), entry)
                request.unlink()
            self.assertTrue(Launcher.request(panel, "bad\nentry"))
            panel.message.assert_called_once()
            self.assertFalse(request.exists())
        with patch.dict(os.environ, DIAMOND_TASKS="0"):
            self.assertFalse(Launcher.request(panel, "org.example.app"))

    def test_virtua_selection_and_guest_return(self):
        from apk_starter.diamond_tiles import Gdk, Launcher, Tile, browse
        self.enterContext(patch.dict(os.environ, DIAMOND_TASKS="0"))
        window = Gtk.Window(default_width=640, default_height=480)
        self.addCleanup(window.close)
        stack = Gtk.Stack(hhomogeneous=False, vhomogeneous=False)
        events, opened = [], []
        panel = Launcher(window, stack, "Virtua", self.home / "layout.json", Mock(), guest_input=events.append)
        window.set_child(stack)
        window.present()
        tiles = [Tile(str(i), "Games", str(i), lambda i=i: opened.append(i)) for i in range(10)]
        panel.populate(tiles, len(tiles))

        def focused(index):
            return window.get_focus() == panel.tiles[str(index)][1]

        def press(key):
            self.assertTrue(panel._key(None, key, 0, 0))
            panel._released(None, key, 0, 0)

        self.until(lambda: panel.width >= 500 and focused(0))
        self.assertFalse(panel.get_can_target())
        first, second = (panel.tiles[str(i)][1] for i in range(2))
        self.assertTrue(first._tick)
        self.assertFalse(second._tick)
        frame = first._frame
        self.until(lambda: first._frame > frame)
        press(Gdk.KEY_Right)
        self.assertTrue(focused(1))
        self.assertFalse(first._tick)
        self.until(lambda: second._frame > 0)
        press(Gdk.KEY_Down)
        self.assertTrue(focused(1 + panel.layout_buttons[0]))
        press(Gdk.KEY_Up)
        self.assertTrue(focused(1))
        press(Gdk.KEY_x)
        self.assertEqual(panel.picked, "1")
        self.assertFalse(hasattr(panel, "edit_bar"))
        self.assertTrue(focused(1))
        self.assertFalse(hasattr(panel, "menu"))
        press(Gdk.KEY_Escape)
        self.assertIsNone(panel.draft)
        self.assertTrue(focused(1))
        press(Gdk.KEY_x)
        self.until(lambda: panel.picked == "1" and focused(1))
        press(Gdk.KEY_Left)
        self.assertTrue(focused(1))
        self.assertEqual(panel.keys[:3], ["1", "0", "2"])
        self.assertEqual(panel.grid.get_layout_manager().get_layout_child(second).get_column_span(), 2)
        press(Gdk.KEY_Return)
        self.assertEqual(opened, [])
        press(Gdk.KEY_Down)
        self.assertEqual(panel.keys[panel.layout_buttons[0]], "1")
        self.assertTrue(focused(1))
        self.assertFalse(panel.layout_file.exists())
        press(Gdk.KEY_x)
        self.assertIsNone(panel.draft)
        self.assertEqual(panel.keys, panel.order)
        self.assertTrue(panel.layout_file.is_file())
        self.assertTrue(focused(1))
        panel.tiles["1"][1].grab_focus()
        press(Gdk.KEY_Return)
        self.assertEqual(opened, [1])
        panel.populate(tiles[::-1], len(tiles))
        self.assertTrue(focused(1))
        panel.width = 300
        panel._layout()
        self.assertTrue(focused(1))

        root = self.home / "virtua"
        (root / "Tools").mkdir(parents=True)
        (root / "Games" / "Puzzle").mkdir(parents=True)
        (root / "Tools" / "Notes").mkdir()
        browse(stack, (root,), lambda *_: (), Mock(), "Empty")
        page = stack.get_visible_child()
        folders = page.get_last_child()
        self.until(lambda: folders.keys and window.get_focus() == folders.buttons[0][0])
        self.assertFalse(folders.get_can_target())
        folders._key(None, Gdk.KEY_Right, 0, 0)
        folders._key(None, Gdk.KEY_Return, 0, 0)
        folders._released(None, Gdk.KEY_Return, 0, 0)
        self.until(lambda: folders.keys == [str(root / "Tools" / "Notes")])
        back = page.get_first_child().get_first_child()
        back.emit("clicked")
        self.until(lambda: len(folders.keys) == 2 and window.get_focus() == folders.buttons[1][0])
        back.emit("clicked")
        self.until(lambda: stack.get_visible_child() == panel and focused(1))

        panel.start("bad", Mock(side_effect=OSError("missing")), Mock())
        self.until(lambda: not panel.starting and focused(1))
        self.assertEqual(events, [])
        finished = threading.Event()
        self.addCleanup(finished.set)
        panel.start("game", Mock(), lambda _: finished.wait() and "")
        self.until(lambda: events == [True] and not window.get_visible())
        self.assertFalse(second._tick)
        finished.set()
        self.until(lambda: events == [True, False] and window.get_visible() and focused(1))
        self.until(lambda: second._tick)
        self.assertEqual(opened, [1])
        press(Gdk.KEY_Escape)
        self.assertFalse(panel.closed.is_set())
        self.assertTrue(window.get_visible())

    def test_android_launch_manage_and_add_from_empty(self):
        from apk_starter import diamond, gui
        from apk_starter.diamond_tiles import Gdk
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
        self.enterContext(patch.object(diamond, "ensure_aurora"))
        self.enterContext(patch.object(gui.dexopt, "ensure_runtime"))
        window = gui.Window(app, paths, None, [], env={diamond.FLAG: "1"})
        self.addCleanup(window.close)
        window.set_default_size(640, 480)
        window.present()
        panel = window.collection
        self.until(lambda: window.showing_collection() and panel.width >= 500 and
                   len(panel.buttons) == len(rows) + 1 and panel.buttons[1][0].get_width() >= 90)
        self.assertGreater(panel.buttons[0][0].get_width(), panel.buttons[1][0].get_width())
        self.assertIsNone(window.search)
        original_button = panel.buttons[1][0]
        window.set_starting(rows[1].package, True)
        self.assertIs(panel.buttons[1][0], original_button)
        self.assertFalse(original_button.get_sensitive())
        window.set_starting(rows[1].package, False)
        self.assertTrue(original_button.get_sensitive())
        with patch.object(gui, "remove_app", return_value=[]) as remove:
            original_button.grab_focus()
            panel._key(None, Gdk.KEY_y, 0, 0)
            self.assertFalse(panel.confirmation.extra.get_active())
            panel.confirmation.cancel.emit("clicked")
            remove.assert_not_called()
            panel._key(None, Gdk.KEY_y, 0, 0)
            panel.confirmation.confirm.emit("clicked")
            self.until(lambda: remove.called and not window.jobs)
            remove.assert_called_once_with(paths, rows[1].package, False, env=window.env)
        self.assertIsNone(panel.confirmation)
        self.assertFalse(hasattr(panel, "edit_bar"))
        with patch.object(window, "start") as start:
            original = panel.keys.copy()
            panel.buttons[5][0].grab_focus()
            self.assertTrue(panel._key(None, Gdk.KEY_x, 0, 0))
            self.assertEqual(panel.picked, original[5])
            panel._key(None, Gdk.KEY_x, 0, 0)  # Repeat cannot drop the tile.
            panel._released(None, Gdk.KEY_x, 0, 0)
            for _ in range(5):
                panel._key(None, Gdk.KEY_Left, 0, 0)
            self.assertEqual(panel.keys, [original[5], *original[:5], original[6]])
            start.assert_not_called()
            panel._key(None, Gdk.KEY_x, 0, 0)
            panel._released(None, Gdk.KEY_x, 0, 0)
            self.assertTrue((paths.data_home / "tiles.json").is_file())
            window.show_rows(rows[1:])
            self.assertEqual(panel.keys, [original[5], *original[1:5], original[6]])
            panel._edit(original[5])
            panel._move(original[4])
            panel._finish(False)
            self.assertEqual(panel.keys[0], original[5])
            window.show_rows(rows)
            panel._edit(original[5])
            panel._move(original[4])
            panel._finish(True)
            self.assertEqual(panel.keys, original)
            panel.buttons[1][0].grab_focus()
            panel._key(None, Gdk.KEY_space, 0, 0)
            panel._released(None, Gdk.KEY_space, 0, 0)
            start.assert_called_once_with(rows[1].package, None)
        store = AppRow(gui.aurora.PACKAGE, "Aurora Store", "1", 1, None, None, None, None, True)
        window.show_rows(rows + [store])
        self.assertEqual(panel.keys.count(store.package), 1)
        tile, button = panel.tiles[store.package]
        self.assertEqual(tile.name, "Aurora Store")
        self.assertIsNone(tile.uninstall)
        self.assertIsNotNone(tile.settings)
        panel.tiles[panel.keys[-2]][1].grab_focus()
        panel._key(None, Gdk.KEY_Right, 0, 0)
        self.assertEqual(window.get_focus(), button)
        panel._key(None, Gdk.KEY_x, 0, 0)
        panel._released(None, Gdk.KEY_x, 0, 0)
        self.assertEqual(panel.picked, store.package)
        panel._key(None, Gdk.KEY_Left, 0, 0)
        panel._key(None, Gdk.KEY_x, 0, 0)
        panel._released(None, Gdk.KEY_x, 0, 0)
        self.assertEqual(panel.keys[-2], store.package)
        self.assertEqual(window.get_focus(), button)
        with patch.object(window, "start") as start:
            panel._key(None, Gdk.KEY_Return, 0, 0)
            panel._released(None, Gdk.KEY_Return, 0, 0)
            start.assert_called_once_with(store.package, None)
        panel._key(None, Gdk.KEY_y, 0, 0)
        self.assertFalse(window.showing_collection())
        self.assertIsNotNone(window.search)
        self.assertEqual(window.selected, store.package)
        self.assertEqual(window.stack.get_child_by_name("list").get_last_child(), window.manager_dock)
        # The J36 sends arrows and Return. Check that a pad can move
        # through the list, settings and every action in the bottom dock.
        def press(key):
            self.assertTrue(window.on_key(None, key, 0, 0))

        window.listbox.get_row_at_index(0).grab_focus()
        press(Gdk.KEY_Down)
        self.assertEqual(window.get_focus(), window.listbox.get_row_at_index(1))
        self.assertEqual(window.selected, window.get_focus().package)
        window.start_button.grab_focus()
        remaining = {w for w in window.manager_dock if isinstance(w, (Gtk.Button, Gtk.MenuButton))}
        self.assertIn(window.add_button, remaining)
        self.assertIn(window.main_button, remaining)
        for _ in range(48):
            press(Gdk.KEY_Right)
            focus = window.get_focus()
            self.assertIsNotNone(focus)
            remaining.discard(focus.get_ancestor(Gtk.MenuButton) or focus)
            if not remaining:
                break
        self.assertFalse(remaining)
        back = window.manager_dock.get_first_child()
        for _ in range(8):
            if window.get_focus() == back:
                break
            press(Gdk.KEY_Left)
        self.assertEqual(window.get_focus(), back)
        press(Gdk.KEY_Return)
        self.until(window.showing_collection)
        self.assertTrue(window.showing_collection())

        window.show_rows([])
        self.assertEqual(panel.keys, [store.package])
        self.assertIs(panel.buttons[0][0], panel.tiles[store.package][1])
        self.assertNotIn("inbox", panel.tiles)
        inbox = self.home / "android"
        app_dir = inbox / "Reader"
        app_dir.mkdir(parents=True)
        parts = [app_dir / "base.apk", app_dir / "config.apk"]
        for part in parts:
            part.touch()
        with patch.multiple(diamond, USB_APKS=inbox, SD_APKS=self.home / "absent",
                            packages=lambda files: [files] if files else []), patch.object(window, "install") as install:
            panel.reload()
            self.until(lambda: str(parts[0]) in panel.tiles)
            install.assert_not_called()
            panel.tiles[str(parts[0])][1].emit("clicked")
            install.assert_not_called()
            window.dialog.respond("ok")
            self.assertTrue(window.showing_collection())
            install.assert_called_once_with(parts)

    def test_windows_binary_icon_replaces_placeholder(self):
        from apk_starter.diamond_icons import windows_icon
        from apk_starter.diamond_tiles import Collection, Tile

        exe = self.home / "Example.exe"
        dib = struct.pack("<IiiHH6I", 40, 32, 64, 1, 4, 0, 0, 0, 0, 0, 0)
        dib += bytes(4) + bytes.fromhex("153aff00") + bytes(14 * 4) + b"\x11" * 512 + bytes(128)
        exe.with_suffix(".ico").write_bytes(
            struct.pack("<HHHBBBBHHII", 0, 1, 1, 32, 32, 0, 0, 1, 4, len(dib), 22) + dib)
        panel = Collection("Windows")
        tile = Tile("Example", "Run", "app", lambda: None, platform="windows", load_icon=lambda: windows_icon(exe))
        panel.show_tiles([tile], "1 app")
        image = panel.tiles["app"][1].get_child().get_first_child()
        placeholder = image.get_paintable()
        self.until(lambda: panel.tiles["app"][0].icon is not None)
        self.assertIsNotNone(image.get_paintable())
        self.assertNotEqual(placeholder, image.get_paintable())

    def test_windows_launch_confirm_install_and_empty_refresh(self):
        spec = importlib.util.spec_from_file_location("launcher", Path(__file__).with_name("box86-launcher.py"))
        launcher = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(launcher)
        apps = [(self.home / "Atlas.exe", "Atlas"),
                (self.home / "Editor.msi", "Editor   ·   Installer")]
        child = Mock(returncode=0, stderr=None)
        child.poll.return_value = 0
        child.wait.return_value = 0
        start = Mock(return_value=child)

        def exercise(app, argv):
            app.register(None)
            app.activate()
            window = app.get_active_window()
            self.addCleanup(window.close)
            window.set_default_size(1024, 600)
            stack = window.get_child()
            panel = stack.get_visible_child()
            self.until(lambda: panel.width >= 500 and len(panel.buttons) == 2)
            panel._edit(panel.keys[1])
            self.assertEqual(panel.picked, panel.keys[1])
            panel._move(panel.keys[0])
            panel._finish(True)
            start.assert_not_called()
            apps.append((self.home / "HALO-CE.exe", "HALO CE   ·   Installed"))
            (self.home / "HALO-CE.exe").touch()
            self.until(lambda: len(panel.buttons) == 3)
            self.assertEqual(panel.keys[0], str(apps[1][0]))
            panel._edit(panel.keys[0])
            panel._move(panel.keys[1])
            panel._finish(True)
            panel.buttons[0][0].emit("clicked")
            self.until(lambda: start.call_count == 1 and panel.is_sensitive() and window.get_visible())
            start.assert_called_once_with(apps[0][0], {}, ANY)
            panel.buttons[1][0].emit("clicked")
            confirm = next(w for w in Gtk.Window.get_toplevels() if isinstance(w, Gtk.MessageDialog))
            self.assertEqual(start.call_count, 1)
            confirm.response(Gtk.ResponseType.ACCEPT)
            self.until(lambda: start.call_count == 2 and panel.is_sensitive() and window.get_visible())
            start.assert_called_with(apps[1][0], {}, ANY)
            apps.clear()
            (self.home / "HALO-CE.exe").unlink()
            self.until(lambda: not panel.keys)
            self.assertNotIn("inbox", panel.tiles)
            setup = self.home / "Another.exe"
            apps.append((setup, "Another"))
            setup.touch()
            self.until(lambda: panel.keys == [str(setup)])
            self.assertEqual(start.call_count, 2)
            panel.buttons[0][0].emit("clicked")
            self.until(lambda: start.call_count == 3 and panel.is_sensitive() and window.get_visible())
            start.assert_called_with(setup, {}, ANY)
            self.assertEqual(stack.get_visible_child(), panel)
            return 0

        with patch.multiple(launcher, WINDOWS_CARD=self.home, WINDOWS_LAUNCHER=sys.executable,
                            configure=Mock(return_value={}), check_mount=Mock(), private_dir=Mock(),
                            WINDOWS_FOLDERS=(self.home / "windows",),
                            windows_catalog=lambda watch: watch(self.home) or apps, start_program=start), \
                patch.object(Gtk.Application, "run", exercise):
            self.assertEqual(launcher.main(), 0)


if __name__ == "__main__":
    unittest.main()
