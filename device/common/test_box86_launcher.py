# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
import errno
import importlib.util
import os
from pathlib import Path
import struct
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

spec = importlib.util.spec_from_file_location("box86_launcher", Path(__file__).with_name("box86-launcher.py"))
launcher = importlib.util.module_from_spec(spec)
with patch.object(sys, "path", [str(Path(__file__).resolve().parents[2] / "apps/apk-starter/src"), *sys.path]):
    spec.loader.exec_module(launcher)


class Box86Environment(unittest.TestCase):
    def test_extracted_programs_are_independent_live_tiles_in_the_same_lease(self):
        from apk_starter.diamond_library import Watch
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            view, card = base / "Installed", base / "profile"
            card.mkdir()
            folder = view / "HALO"
            folder.mkdir(parents=True)
            setup = folder / "HALO-CE.exe"
            (folder / ".mixdbg-kind").write_bytes(b"windows\n")
            (folder / ".mixdbg-entry").write_text(setup.name)
            setup.touch()
            self.enterContext(patch.multiple(launcher, DEPLOYMENTS=view, WINDOWS_FOLDERS=(), WINDOWS_CARD=card,
                                              check_mount=Mock(), prepare_prefix=Mock(), is_windows_package=lambda p: True))
            self.enterContext(patch.object(launcher, "checked_packages", lambda d, paths: paths))
            watch = Watch()
            self.assertEqual(list(launcher.windows_catalog(watch)), [(setup, "HALO-CE   ·   Installed")])
            extracted = folder / "HALO CE [Portable]"
            (extracted / "Watson").mkdir(parents=True)
            programs = [extracted / s for s in ("haloce.exe", "haloceded.exe", "haloupdate.exe", "Uninstal.exe",
                                                "chktrust.exe", "Watson/dw15.exe", "AddOn.msi")]
            for path in programs:
                path.touch()
            (extracted / "loose.dll").touch()
            (extracted / "alias.exe").symlink_to(setup)
            (extracted / "outside").symlink_to(base)
            self.assertTrue(watch.changed())
            watch = Watch()
            found = dict(launcher.windows_catalog(watch))
            self.assertCountEqual(found, [setup, *programs])
            self.assertIn("Installer", found[programs[-1]])
            self.assertIn("USB package", found[setup])
            self.assertFalse(watch.changed())
            programs[5].unlink()
            self.assertTrue(watch.changed())
            self.assertNotIn(programs[5], dict(launcher.windows_catalog()))
            with patch.object(Path, "read_text", autospec=True,
                              side_effect=lambda p, **kw: "" if p == Path("/proc/self/mountinfo") else p.read_bytes().decode()), \
                    patch.object(launcher.subprocess, "Popen") as spawn:
                for invalid in (programs[5], extracted / "alias.exe", extracted / "outside/Installed/HALO/HALO-CE.exe"):
                    with self.assertRaises(RuntimeError):
                        launcher.start_program(invalid, {})
                spawn.assert_not_called()
                for path, verb in [(programs[0], "--run"), (programs[-1], "--install")]:
                    process = launcher.start_program(path, {}, supervised=True)
                    os.close(process.diamond_package_fd)
                    spawn.assert_called_with([launcher.WINDOWS_LAUNCHER, verb, path.name],
                                             cwd=extracted, env={}, stderr=launcher.subprocess.PIPE)
                panel = Mock()
                with patch.dict(os.environ, DIAMOND_WINDOWS_MANAGEMENT="1"):
                    launcher.uninstall(programs[1], panel, Mock(), Mock())
                    panel.confirm_removal.call_args.args[2]()
                    panel.remove_program.call_args.args[0]()
                panel.uninstall_package.assert_not_called()
                self.assertFalse(programs[1].exists())
                self.assertTrue(setup.exists() and programs[0].exists())

    def test_shortcuts_label_only_validated_programs_and_track_changes(self):
        from apk_starter.diamond_library import Watch
        with tempfile.TemporaryDirectory() as tmp:
            card = Path(tmp).resolve()
            drive = launcher.prefix_dir(card / "wine") / "drive_c"
            program = drive / "Program Files/Game/Play.exe"
            program.parent.mkdir(parents=True)
            program.touch()
            self.enterContext(patch.multiple(launcher, WINDOWS_CARD=card, WINDOWS_FOLDERS=(),
                                             DEPLOYMENTS=card / "Installed", is_windows_package=lambda p: True))
            header = bytes.fromhex("4c000000 01140200 0000 0000 c000 000000000046")
            def string(text):
                data = text.encode("utf-16le")
                return struct.pack("<H", len(data) // 2) + data
            def link(flags, data):
                return header + struct.pack("<I", flags) + bytes(52) + data
            watch = Watch()
            self.assertEqual(list(launcher.windows_catalog(watch)), [(program, "Play   ·   Installed")])
            desktop = drive / "users/player/Desktop"
            desktop.mkdir(parents=True)
            shortcut = desktop / "My Game.lnk"
            shortcut.write_bytes(link(0xac, string("Description") +
                                      string(r"..\..\..\PROGRAM FILES\Game\play.exe") + string("--do-not-run")))
            (desktop / "Malformed.lnk").write_bytes(link(3, b"\xff\xff"))
            (desktop / "External.lnk").write_bytes(link(0x88, string(r"\\server\Play.exe")))
            (desktop / "Missing.lnk").write_bytes(link(0x88, string(r"C:\Missing.exe")))
            self.assertTrue(watch.changed())
            watch = Watch()
            self.assertEqual(list(launcher.windows_catalog(watch)), [(program, "My Game   ·   Shortcut")])
            shortcut.unlink()
            self.assertTrue(watch.changed())
            menu = drive / "ProgramData/Microsoft/Windows/Start Menu/Programs/Tools"
            menu.mkdir(parents=True)
            local = "C:\\Program Files\\Game\\Play.exe\x00".encode("utf-16le")
            block = struct.pack("<9I", 36 + len(local), 36, 1, 0, 0, 0, 0, 36, 0) + local
            (menu / "Installed Game.LNK").write_bytes(link(3, b"\x02\x00\x00\x00" + block))
            (menu / "Second alias.lnk").write_bytes(link(8, b"\x00\x00"))
            self.assertEqual(list(launcher.windows_catalog()), [(program, "Installed Game   ·   Shortcut")])
            program.unlink()
            self.assertEqual(list(launcher.windows_catalog()), [])

    def test_live_windows_deployment_exposes_only_the_published_exe(self):
        from apk_starter.diamond_library import Watch
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            card, view = base / "profile", base / "Installed"
            card.mkdir()
            view.mkdir()
            # A fast staging and rename can otherwise share the same filesystem tick.
            os.utime(view, ns=(1_000_000_000, 1_000_000_000))
            with patch.multiple(launcher, DEPLOYMENTS=view, WINDOWS_FOLDERS=(), WINDOWS_CARD=card), \
                    patch.object(launcher, "is_windows_package", return_value=True):
                watch = Watch()
                self.assertEqual(list(launcher.windows_catalog(watch)), [])
                stage = view / ".new"
                (stage / "data").mkdir(parents=True)
                (stage / ".mixdbg-kind").write_bytes(b"windows\n")
                (stage / ".mixdbg-entry").write_bytes(b"data/HALO-CE.exe")
                (stage / "data/HALO-CE.exe").touch()
                # The supervisor hard-links the immutable USB original into Wine's view.
                (base / "helper.exe").touch()
                os.link(base / "helper.exe", stage / "helper.exe")
                self.assertFalse(list(launcher.windows_catalog()))
                folder = stage.rename(view / "HALO")
                self.assertTrue(watch.changed())
                exe = folder / "data/HALO-CE.exe"
                self.assertEqual(list(launcher.windows_catalog()), [(exe, "HALO-CE   ·   Installed")])
                with patch.object(launcher, "check_mount"), patch.object(Path, "read_text", autospec=True,
                        side_effect=lambda p, **kw: "" if p == Path("/proc/self/mountinfo") else p.read_bytes().decode()), \
                        patch.object(launcher, "prepare_prefix"), patch.object(launcher.subprocess, "Popen") as spawn:
                    with self.assertRaises(RuntimeError):
                        launcher.start_program(folder / "helper.exe", {})
                    process = launcher.start_program(exe, {})
                    os.close(process.diamond_package_fd)
                    spawn.assert_called_once_with([launcher.WINDOWS_LAUNCHER, "--run", exe.name],
                                                  cwd=exe.parent, env={}, stderr=launcher.subprocess.PIPE)
                (folder / ".mixdbg-kind").write_bytes(b"apk\n")
                self.assertFalse(list(launcher.windows_catalog()))
                (folder / ".mixdbg-kind").write_bytes(b"windows\n")
                for entry in ["../HALO/helper.exe", "/other.exe", "link.exe"]:
                    (folder / ".mixdbg-entry").write_text(entry)
                    if entry == "link.exe":
                        (folder / entry).symlink_to(exe)
                    self.assertFalse(list(launcher.windows_catalog()))

    @patch.object(launcher, "is_windows_package", return_value=True)
    def test_uninstall_stays_in_the_selected_wine_program(self, package):
        with tempfile.TemporaryDirectory() as tmp:
            card = Path(tmp).resolve()
            drive = launcher.prefix_dir(card / "wine") / "drive_c"
            root = drive / "Program Files"
            app = root / "Notes/Notes.exe"
            app.parent.mkdir(parents=True)
            app.touch()
            save = app.with_suffix(".sav")
            save.write_text("preserve")
            other = root / "Other/Other.exe"
            other.parent.mkdir()
            other.touch()
            (other.parent / "uninstall.exe").touch()
            inbox = card / "public"
            inbox.mkdir()
            setup = inbox / "Notes.msi"
            setup.touch()
            mount = f"23 10 179:1 /.diamond-windows {card} rw,nodev,nosuid - ext4 /dev/mmcblk1p1 rw"
            with patch.multiple(launcher, WINDOWS_CARD=card, WINDOWS_FOLDERS=(inbox,)), \
                    patch.object(Path, "read_text", return_value=mount):
                self.assertEqual(launcher.removal_target(setup)[1:], (None, None))
                helper = app.parent / "unins000.exe"
                helper.touch()
                item, profile, uninstaller = launcher.removal_target(app)
                self.assertEqual((profile, uninstaller.path), ("wine", helper))
                helper.unlink()
                item, profile, uninstaller = launcher.removal_target(app)
                self.assertIsNone(uninstaller)
                item.unlink()
                self.assertFalse(app.exists())
                self.assertTrue(other.exists() and setup.exists())
                self.assertEqual(save.read_bytes(), b"preserve")
                with self.assertRaises(RuntimeError):
                    launcher.removal_target(drive / "windows/wineboot.exe")

    def test_catalog_batches_native_checks_and_keeps_result_order(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(launcher.subprocess, "run") as check:
            root = Path(tmp)
            files = [root / f"app{i:03}.exe" for i in range(130)]
            for path in files:
                path.touch()
            (root / "not:valid.exe").touch()
            check.side_effect = [launcher.subprocess.CompletedProcess([], 0, mask)
                                 for mask in (b"1" + 126 * b"0" + b"1", b"01")]
            self.assertEqual(launcher.catalog(root), [files[0], files[127], files[129]])
            self.assertEqual(check.call_count, 2)
            self.assertEqual(check.call_args.args[0], [launcher.WINDOWS_LAUNCHER, "--check-many",
                                                       "app128.exe", "app129.exe"])

    def test_deferred_windows_gpu_result_is_only_applied_to_guest(self):
        for data in (b"egl2", b"", b"egl2\nBAD=0", b"other"):
            reader, writer = os.pipe()
            os.write(writer, data)
            os.close(writer)
            with patch.dict(os.environ, DIAMOND_WINDOWS_GL_FD=str(reader)):
                channel = launcher.graphics_channel()
                self.assertNotIn("DIAMOND_WINDOWS_GL_FD", os.environ)
                self.assertFalse(os.get_inheritable(reader))
                guest = {}
                launcher.finish_graphics(channel, guest)
                launcher.finish_graphics(channel, guest)
                self.assertTrue(channel.closed)
                self.assertEqual(guest, dict(VGL_DISPLAY="egl2", DIAMOND_WINDOWS_EGL="1",
                                             DIAMOND_LIMA_GLX="1") if data == b"egl2" else {})

    def test_display_title_preserves_package_identity_and_the_existing_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            program = root / "My_Program.exe"
            program.write_bytes(b"MZ")
            with patch.object(launcher, "windows_sources", return_value=[(root, "wine")]), \
                    patch.object(launcher, "is_windows_package", return_value=True):
                self.assertEqual(list(launcher.windows_catalog()), [(program, "My Program   ·   Installed")])
                with patch.object(launcher, "windows_title", return_value="Example [Portable]"):
                    self.assertEqual(list(launcher.windows_catalog()), [(program, "Example   ·   Installed")])
                with patch.object(launcher, "windows_title", return_value="Portable Reader"):
                    self.assertEqual(launcher.display_title(program, program.name), "Portable Reader")

    def test_installer_inboxes_use_sd_volume_paths(self):
        self.assertEqual(launcher.WINDOWS_FOLDERS, (Path("/volumes/SD/windows"),
                                                    Path("/volumes/DIAMOND/windows")))

    def test_wine_and_launcher_use_the_same_private_card_home(self):
        card = launcher.WINDOWS_CARD
        self.assertEqual(card, Path("/home/diamond-app"))
        header = Path(__file__).with_name("debug-windows.h").read_text()
        self.assertIn(f'#define DIAMOND_WIN_HOME "{card}"', header)
        with patch.object(launcher, "check_mount") as check, patch.object(launcher, "private_dir"), \
             patch.object(os, "getuid", return_value=65534), patch.dict(os.environ), \
             patch.object(Path, "read_text", return_value="mountinfo"):
            env = launcher.configure()
        check.assert_called_once_with(card, "mountinfo")
        for key in ("HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME"):
            self.assertEqual(Path(env[key]).parent, card)
        for box64, name in ((False, "prefix"), (True, "prefix64")):
            with patch.object(launcher, "BOX64", box64):
                self.assertEqual(launcher.prefix_dir(card / launcher.SHARED_HOME), card / "wine" / name)

    @staticmethod
    def populate(prefix):
        (prefix / "drive_c").mkdir(exist_ok=True)
        windows = prefix / "drive_c/windows"
        (windows / "system32").mkdir(parents=True, exist_ok=True)
        for name in ("explorer.exe", "system32/winex11.drv", "system32/user32.dll"):
            (windows / name).write_bytes(b"MZ")
        for name in ("system.reg", "user.reg"):
            (prefix / name).write_text("WINE REGISTRY Version 2")

    def test_prefix_bootstrap_precedes_launch_and_is_reused(self):
        for box64 in (False, True):
            with tempfile.TemporaryDirectory() as tmp, patch.object(launcher, "BOX64", box64):
                card = Path(tmp).resolve()
                mount = f"23 10 179:1 /.diamond-windows {card} rw,nodev,nosuid - ext4 /dev/mmcblk1p1 rw"
                expected = card / "wine" / ("prefix64" if box64 else "prefix")
                def setup(command, **opts):
                    self.assertEqual(command, [launcher.WINDOWS_LAUNCHER, "--run", "wineboot.exe"])
                    self.assertEqual(opts["env"]["WINEPREFIX"], str(expected))
                    self.assertEqual(expected.stat().st_mode & 0o777, 0o700)
                    self.populate(expected)
                    return launcher.subprocess.CompletedProcess(command, 0)
                with patch.object(Path, "read_text", return_value=mount), patch.object(
                        launcher.subprocess, "run", side_effect=setup) as boot:
                    for _ in range(2):
                        guest = {}
                        launcher.prepare_prefix(card, guest, None, lambda _: None)
                        self.assertEqual(guest["DIAMOND_DEBUG_APP_ID"], "wine")
                    boot.assert_called_once()

    def test_supervised_ready_launch_uses_one_native_process_and_no_catalog_scan(self):
        for box64 in (False, True):
            with tempfile.TemporaryDirectory() as tmp, patch.object(launcher, "BOX64", box64):
                card = Path(tmp).resolve()
                home = card / "wine"
                home.mkdir(mode=0o700)
                prefix = launcher.prefix_dir(home)
                prefix.mkdir(mode=0o700)
                self.populate(prefix)
                game = prefix / "drive_c" / "Games" / "Test" / "Play.exe"
                game.parent.mkdir(parents=True)
                game.touch()
                mount = f"23 10 179:1 /.diamond-windows {card} rw,nodev,nosuid - ext4 /dev/mmcblk1p1 rw"
                with patch.object(launcher, "WINDOWS_CARD", card), patch.object(Path, "read_text", return_value=mount), \
                        patch.object(launcher, "real_directory", wraps=launcher.real_directory) as checked, \
                        patch.object(Path, "iterdir", side_effect=AssertionError("catalog scan")), \
                        patch.object(launcher.subprocess, "run", side_effect=AssertionError("duplicate preflight")), \
                        patch.object(launcher.subprocess, "Popen") as spawn:
                    read, write = os.pipe()
                    with os.fdopen(write, "wb") as out:
                        out.write(b"egl3")
                    env = {"DIAMOND_REQUIRE_GPU": "1"}
                    with os.fdopen(read, "rb") as gpu:
                        launcher.start_program(game, env, supervised=True, graphics=gpu)
                    checked.assert_called_once_with(prefix / "drive_c/windows/system32")
                    spawn.assert_called_once()
                    args, kwargs = spawn.call_args
                    self.assertEqual(args[0], [launcher.WINDOWS_LAUNCHER, "--run", "Play.exe"])
                    self.assertEqual(kwargs["cwd"], game.parent)
                    self.assertEqual(kwargs["env"]["WINEPREFIX"], str(prefix))
                    self.assertEqual(kwargs["env"]["VGL_DISPLAY"], "egl3")
                    self.assertEqual(kwargs["env"]["DIAMOND_WINDOWS_EGL"], "1")
                    self.assertNotIn("VGL_DISPLAY", env)
                    read, write = os.pipe()
                    os.close(write)
                    with os.fdopen(read, "rb") as gpu, self.assertRaisesRegex(RuntimeError, "GPU"):
                        launcher.start_program(game, env, supervised=True, graphics=gpu)
                    spawn.assert_called_once()

    def test_ready_desktop_still_checks_registry_and_directory_links(self):
        for box64 in (False, True):
            with tempfile.TemporaryDirectory() as tmp, patch.object(launcher, "BOX64", box64), \
                    patch.object(launcher.subprocess, "run", side_effect=AssertionError("unexpected wineboot")):
                card = Path(tmp).resolve()
                home = card / ("sd-" + "b"*32)
                home.mkdir(mode=0o700)
                prefix = launcher.prefix_dir(home)
                prefix.mkdir(mode=0o700)
                self.populate(prefix)
                mount = f"23 10 179:1 /.diamond-windows {card} rw,nodev,nosuid - ext4 /dev/mmcblk1p1 rw"
                with patch.object(Path, "read_text", return_value=mount):
                    launcher.prepare_prefix(card, {}, home.name, self.fail)
                    (prefix / "system.reg").write_bytes(b"")
                    with self.assertRaisesRegex(RuntimeError, "incomplete"):
                        launcher.prepare_prefix(card, {}, home.name, self.fail)
                    (prefix / "system.reg").write_bytes(b"WINE REGISTRY Version 2")
                    (prefix / "drive_c").rename(prefix / "moved")
                    (prefix / "drive_c").symlink_to(prefix / "moved")
                    with self.assertRaisesRegex(RuntimeError, "incomplete"):
                        launcher.prepare_prefix(card, {}, home.name, self.fail)

    def test_warm_selection_stays_within_catalog_roots(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(launcher, "WINDOWS_CARD", Path(tmp).resolve()):
            card = launcher.WINDOWS_CARD
            drive = launcher.prefix_dir(card / "wine") / "drive_c"
            (drive / "users").mkdir(parents=True)
            for path in ("Games/Game/play.exe", "Program Files/App/run.exe",
                         "users/player/AppData/Local/Programs/Tool/run.exe"):
                self.assertEqual(launcher.installed_profile(drive / path), "wine")
            for path in ("file.exe", "WiNdOwS/Sys/use.exe", "users/player/Documents/a.exe",
                         "users/player/AppData/Local/Temp/setup.exe", "Temp/prog.exe",
                         ".hidden/f.exe", "Games/../Windows/f.exe", "ProgramData/a.exe"):
                with self.subTest(path=path), self.assertRaises(RuntimeError):
                    launcher.installed_profile(drive / path)
            with self.assertRaises(RuntimeError):
                launcher.installed_profile(card / "other/prefix/drive_c/Games/run.exe")

    def test_cold_selection_checked_before_wineboot(self):
        with tempfile.TemporaryDirectory() as tmp:
            card = Path(tmp).resolve()
            inbox = card / "inbox"
            inbox.mkdir()
            game = inbox / "Setup.exe"
            game.write_bytes(b"not an executable")
            with patch.multiple(launcher, WINDOWS_CARD=card, WINDOWS_FOLDERS=(inbox,)), \
                    patch.object(launcher.subprocess, "run") as check, patch.object(launcher.subprocess, "Popen") as spawn:
                check.return_value.returncode = 1
                with self.assertRaisesRegex(RuntimeError, "Cannot open"):
                    launcher.start_program(game, {}, supervised=True)
                check.assert_called_once_with([launcher.WINDOWS_LAUNCHER, "--check", game.name], cwd=inbox)
                spawn.assert_not_called()

    def test_incomplete_desktop_updates_the_same_prefix_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            card = Path(tmp).resolve()
            home = card / "wine"
            prefix = launcher.prefix_dir(home)
            home.mkdir(mode=0o700)
            prefix.mkdir(mode=0o700)
            self.populate(prefix)
            driver = prefix / "drive_c/windows/system32/winex11.drv"
            driver.unlink()
            save = prefix / "drive_c/demo.sav"
            save.write_bytes(b"keep")
            mount = f"23 10 179:1 /.diamond-windows {card} rw,nodev,nosuid - ext4 /dev/mmcblk1p1 rw"
            def update(command, **opts):
                self.assertEqual(command, [launcher.WINDOWS_LAUNCHER, "--update-prefix", "wineboot.exe"])
                self.assertEqual(opts["env"]["WINEPREFIX"], str(prefix))
                self.assertTrue(str(opts["cwd"]).startswith("/usr/lib/"))
                driver.write_bytes(b"MZ")
                return launcher.subprocess.CompletedProcess(command, 0)
            with patch.object(Path, "read_text", return_value=mount), patch.object(
                    launcher.subprocess, "run", side_effect=update) as boot:
                launcher.prepare_prefix(card, {}, None, lambda _: None)
                launcher.prepare_prefix(card, {}, None, self.fail)
                boot.assert_called_once()
                self.assertEqual(save.read_bytes(), b"keep")
                driver.write_bytes(b"")
                boot.side_effect = None
                boot.return_value.returncode = 0
                modules = card / "modules"
                modules.mkdir()
                with patch.object(launcher, "wine_modules", return_value=modules), self.assertRaisesRegex(
                        RuntimeError, "winex11.drv"):
                    launcher.prepare_prefix(card, {}, None, lambda _: None)

    def test_successful_wineboot_can_still_leave_desktop_files_incomplete(self):
        for box64 in (False, True):
            with tempfile.TemporaryDirectory() as tmp, patch.object(launcher, "BOX64", box64):
                card = Path(tmp).resolve()
                home = card / "wine"
                prefix = launcher.prefix_dir(home)
                home.mkdir(mode=0o700)
                prefix.mkdir(mode=0o700)
                self.populate(prefix)
                windows = prefix / "drive_c/windows"
                modules = card / "modules"
                modules.mkdir()
                for name in ("explorer.exe", "winex11.drv"):
                    (modules / name).write_bytes(b"MZ" + name.encode())
                (windows / "explorer.exe").unlink()
                (windows / "system32/winex11.drv").write_bytes(b"")
                (windows / "system32/user32.dll").write_bytes(b"keep")
                mount = f"23 10 179:1 /.diamond-windows {card} rw,nodev,nosuid - ext4 /dev/mmcblk1p1 rw"
                with patch.object(Path, "read_text", return_value=mount), patch.object(
                        launcher, "wine_modules", return_value=modules), patch.object(
                        launcher.subprocess, "run") as boot:
                    boot.return_value.returncode = 0
                    launcher.prepare_prefix(card, {}, None, lambda _: None)
                    launcher.prepare_prefix(card, {}, None, self.fail)
                    boot.assert_called_once()
                self.assertEqual((windows / "explorer.exe").read_bytes(), b"MZexplorer.exe")
                self.assertEqual((windows / "system32/winex11.drv").read_bytes(), b"MZwinex11.drv")
                self.assertEqual((windows / "system32/user32.dll").read_bytes(), b"keep")
                self.assertEqual((prefix / "user.reg").read_bytes(), b"WINE REGISTRY Version 2")
                self.assertFalse(list(windows.rglob(".diamond-*")))

    def test_desktop_repair_refuses_links_and_cleans_up_failed_copies(self):
        with tempfile.TemporaryDirectory() as tmp:
            prefix = Path(tmp).resolve()
            self.populate(prefix)
            module = prefix / "explorer.exe"
            module.write_bytes(b"MZtest")
            dest = prefix / "drive_c/windows/explorer.exe"
            dest.unlink()
            dest.symlink_to(module)
            with self.assertRaisesRegex(RuntimeError, "Unsafe"):
                launcher.restore_desktop(prefix, prefix)
            self.assertEqual(module.read_bytes(), b"MZtest")
            dest.unlink()
            with patch.object(launcher.os, "fsync", side_effect=OSError(errno.ENOSPC, "full")), self.assertRaises(OSError):
                launcher.restore_desktop(prefix, prefix)
            self.assertFalse(dest.exists())
            self.assertFalse(list(prefix.rglob(".diamond-*")))

    def test_initial_registry_can_finish_after_wineboot(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(launcher.subprocess, "run") as boot:
            card = Path(tmp).resolve()
            mount = f"23 10 179:1 /.diamond-windows {card} rw,nodev,nosuid - ext4 /dev/mmcblk1p1 rw"
            prefix = launcher.prefix_dir(card / "wine")
            def setup(command, **opts):
                (prefix / "drive_c").mkdir()
                return launcher.subprocess.CompletedProcess(command, 0)
            boot.side_effect = setup
            with patch.object(Path, "read_text", return_value=mount), patch.object(
                    launcher.time, "sleep", side_effect=lambda _: self.populate(prefix)) as wait:
                launcher.prepare_prefix(card, {}, None, lambda _: None)
                launcher.prepare_prefix(card, {}, None, self.fail)
                wait.assert_called_once()
                boot.assert_called_once()

    def test_no_local_fallback_or_success_on_failed_wineboot(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(launcher.subprocess, "run") as boot:
            card = Path(tmp).resolve()
            with patch.object(Path, "read_text", return_value=""), self.assertRaises(RuntimeError):
                launcher.prepare_prefix(card, {}, None, self.fail)
            self.assertEqual(list(card.iterdir()), [])
            boot.assert_not_called()
            mount = f"23 10 179:1 /.diamond-windows {card} rw,nodev,nosuid - ext4 /dev/mmcblk1p1 rw"
            with patch.object(Path, "read_text", return_value=mount):
                for code in (1, 0):
                    boot.return_value.returncode = code
                    with self.assertRaisesRegex(RuntimeError, "setup"):
                        launcher.prepare_prefix(card, {}, None, lambda _: None)

    def test_single_existing_prefix_is_adopted_without_duplication(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(launcher.subprocess, "run") as boot:
            card = Path(tmp).resolve()
            legacy = card / ("sd-" + "a"*32)
            prefix = launcher.prefix_dir(legacy)
            legacy.mkdir(mode=0o700)
            prefix.mkdir(mode=0o700)
            self.populate(prefix)
            mount = f"23 10 179:1 /.diamond-windows {card} rw,nodev,nosuid - ext4 /dev/mmcblk1p1 rw"
            with patch.object(Path, "read_text", return_value=mount):
                guest = {}
                launcher.prepare_prefix(card, guest, None, self.fail)
                self.assertEqual(guest["WINEPREFIX"], str(prefix))
            self.assertFalse((card / "wine").exists())
            boot.assert_not_called()

    def test_prepare_errors_classify_storage_and_memory_without_exposing_paths(self):
        for number, reason in [(errno.EPIPE, "pipe"), (errno.ENOSPC, "full"), (errno.ENOMEM, "memory"),
                               (errno.ENOTCONN, "io"), (errno.EIO, "io"), (errno.EROFS, "io")]:
            code, message = launcher.preparation_error(OSError(number, "private filename"))
            self.assertEqual(code, "prepare-" + reason)
            self.assertNotIn("private filename", message)
        self.assertEqual(launcher.preparation_error(ValueError("Invalid archive.")),
                         ("prepare-error", "Invalid archive."))

    @patch("apk_starter.diamond_mount.approved_device")
    def test_only_approved_fuse_mount_can_back_each_profile(self, approved):
        card = launcher.WINDOWS_CARD
        line = (f"23 10 0:14 /.diamond-windows {card} rw,nodev,nosuid - fuse.ext4 "
                "/dev/mmcblk1 rw,user_id=0,group_id=0,default_permissions,allow_other")
        approved.return_value = False
        with self.assertRaises(RuntimeError):
            launcher.check_mount(card, line)
        approved.return_value = True
        launcher.check_mount(card, line)
        approved.assert_called_with("0:14")
        for bad in (line.replace("rw,nodev", "ro,nodev"), line.replace("nodev,", ""),
                    line.replace("/.diamond-windows", "/.diamond-android")):
            with self.assertRaises(RuntimeError):
                launcher.check_mount(card, bad)

    def test_mount_requires_dedicated_writable_profile(self):
        card = launcher.WINDOWS_CARD
        valid = f"23 10 179:1 /.diamond-windows {card} rw,nodev,nosuid - ext4 /dev/mmcblk1p1 rw"
        launcher.check_mount(card, valid)
        for invalid in ("", valid.replace("/.diamond-windows", "/.diamond-android"),
                        valid.replace("ext4", "tmpfs"), valid.replace("rw,nodev", "ro,nodev"),
                        valid.replace("nodev,", ""), valid + "\n" + valid):
            with self.assertRaises(RuntimeError):
                launcher.check_mount(card, invalid)

    def test_windows_catalog_uses_native_check_only_for_exe_files(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(launcher.subprocess, "run") as check:
            root = Path(tmp) / "apps"
            folder = root / "Card game"
            folder.mkdir(parents=True)
            exe = folder / "Play.EXE"
            exe.write_bytes(b"MZ")
            (folder / "helper.dll").write_bytes(b"MZ")
            (folder / ".hidden.exe").write_bytes(b"MZ")
            (folder / "alias.exe").symlink_to(exe)
            (root / "loose.exe").write_bytes(b"MZ")
            (root / "alias").symlink_to(folder)
            check.return_value.returncode = 0
            self.assertEqual(launcher.catalog(root), [root / "loose.exe", exe])
            check.assert_any_call([launcher.WINDOWS_LAUNCHER, "--check", "loose.exe"], cwd=root)
            check.assert_any_call(
                ["/usr/bin/diamond-windows", "--check", exe.name], cwd=folder)
            check.return_value.returncode = 1
            self.assertEqual(launcher.catalog(root), [])
            check.reset_mock()
            self.assertEqual(launcher.catalog(root / "alias"), [])
            check.assert_not_called()

    def test_windows_launch_rechecks_file_and_shares_prefix(self):
        with tempfile.TemporaryDirectory() as tmp:
            card = Path(tmp).resolve() / "state"
            root = card.parent / "DIAMOND/windows"
            card.mkdir()
            mount = f"23 10 179:1 /.diamond-windows {card} rw,nodev,nosuid - ext4 /dev/mmcblk1p1 rw"
            with patch.object(launcher, "WINDOWS_FOLDERS", (root,)), patch.object(launcher, "WINDOWS_CARD", card), patch.object(
                    Path, "read_text", return_value=mount) as mounts, patch.object(
                    launcher.subprocess, "run") as check, patch.object(
                    launcher.subprocess, "Popen") as spawn:
                check.return_value.returncode = 0
                ids = []
                env = {"DISPLAY": ":1"}
                (card / "wine").mkdir(mode=0o700)
                prefix = launcher.prefix_dir(card / "wine")
                prefix.mkdir(mode=0o700)
                self.populate(prefix)
                for game in ("one", "two", "one"):
                    folder = root / game
                    folder.mkdir(parents=True, exist_ok=True)
                    exe = folder / "Start Here.exe"
                    exe.write_bytes(b"MZ")
                    launcher.start_program(exe, env)
                    check.assert_called_with(
                        [launcher.WINDOWS_LAUNCHER, "--check", exe.name], cwd=folder)
                    args, kwargs = spawn.call_args
                    self.assertEqual(args, ([launcher.WINDOWS_LAUNCHER, "--run", exe.name],))
                    self.assertEqual(kwargs["cwd"], folder)
                    self.assertFalse(kwargs.get("shell"))
                    ids.append(kwargs["env"]["DIAMOND_DEBUG_APP_ID"])
                self.assertEqual(ids, ["wine"] * 3)
                self.assertNotIn("DIAMOND_DEBUG_APP_ID", env)
                spawn.reset_mock()
                check.return_value.returncode = 1
                with self.assertRaises(RuntimeError):
                    launcher.start_program(exe, env)
                check.return_value.returncode = 0
                (root / "alias").symlink_to(folder)
                with self.assertRaises(RuntimeError):
                    launcher.start_program(root / "alias" / exe.name, env)
                mounts.return_value = mount.replace(".diamond-windows", ".diamond-box86")
                with self.assertRaises(RuntimeError):
                    launcher.start_program(exe, env)
                spawn.assert_not_called()

    def test_exe_runs_directly_even_with_an_archive_and_batch_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            package = base / "Installer.exe"
            package.write_bytes(b"MZ" + bytes(96) + b"7z\xbc\xaf\x27\x1c")
            (base / "Windowed Mode.bat").write_bytes(b"Installer.exe -window")
            with patch.multiple(launcher, WINDOWS_CARD=base, WINDOWS_FOLDERS=(base,)), \
                    patch.object(Path, "read_text", return_value=""), patch.object(launcher, "check_mount"), \
                    patch.object(launcher, "prepare_prefix"), \
                    patch.object(launcher, "is_windows_package", return_value=True), \
                    patch.object(launcher.subprocess, "Popen") as spawn:
                self.assertEqual(list(launcher.windows_catalog()), [(package, "Installer")])
                launcher.start_program(package, {})
                spawn.assert_called_once_with([launcher.WINDOWS_LAUNCHER, "--run", package.name],
                                              cwd=base, env={}, stderr=launcher.subprocess.PIPE)

    def test_installed_tile_points_to_program_even_without_original_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            card, inbox = base / "state", base / "windows"
            inbox.mkdir()
            setup = inbox / "HALO-CE.exe"
            setup.touch()
            done = card / "packages" / ("portable-" + "a" * 32) / "Game files"
            done.mkdir(parents=True)
            app = done / "haloce.exe"
            app.touch()
            pending = done.parents[1] / ".unpacking-abc"
            pending.mkdir()
            (pending / "partial.exe").touch()
            new = launcher.prefix_dir(card / "wine") / "drive_c/Games/Example/Play.exe"
            new.parent.mkdir(parents=True)
            new.touch()
            with patch.multiple(launcher, WINDOWS_CARD=card, WINDOWS_FOLDERS=(inbox,)), \
                    patch.object(Path, "read_text", return_value=""), patch.object(launcher, "check_mount"), \
                    patch.object(launcher, "prepare_prefix"), \
                    patch.object(launcher, "is_windows_package", return_value=True), \
                    patch.object(launcher.subprocess, "Popen") as spawn:
                expected = [(app, "haloce   ·   Installed"), (new, "Play   ·   Installed")]
                self.assertCountEqual(launcher.windows_catalog(), [*expected, (setup, "HALO-CE")])
                setup.unlink()
                self.assertCountEqual(launcher.windows_catalog(), expected)
                launcher.start_program(app, {})
                spawn.assert_called_once_with([launcher.WINDOWS_LAUNCHER, "--run", app.name],
                                              cwd=done, env={}, stderr=launcher.subprocess.PIPE)

    def test_graphics_detail_is_fixed_and_does_not_expose_paths(self):
        for message, label in (
            (b"err:d3d:Failed to initialize device, hr 0x8876017c.", "video-memory"),
            (b"Failed to create a WGL context.", "gl-context"),
            (b"Failed to initialize GL caps for adapter 0x123.", "gl-adapter"),
            (b"Failed to initialize pixel shader, hr 0x1.", "shader"),
            (b"LIBGL: FPE Custom Vertex shader compile failed: 0:102", "shader"),
            (b"LIBGL: FPE Custom Program link failed: missing varying", "shader"),
            (b"Failed to initialize swapchain, hr 0x1.", "swapchain"),
            (b"D3DERR_NOTAVAILABLE", "d3d-unavailable"),
            (b"Failed to initialize device, hr 0x8876086c.", "d3d-invalid"),
            (b"Failed to initialize device, hr 0x1.", "d3d-device"),
            (b"err:d3d: unknown", None),
        ):
            self.assertEqual(launcher.graphics_detail(b"/private/path " + message), label)

    def test_live_graphics_event_is_bounded_and_private_before_exit(self):
        from io import StringIO
        read, write = os.pipe()
        with os.fdopen(write, "wb", buffering=0) as writer, os.fdopen(read, "rb") as reader, \
                patch.object(sys, "stderr", new_callable=StringIO) as events:
            diagnostics = launcher.Diagnostics(reader)
            deadline = time.monotonic() + 3
            writer.write(b"secret-file: Failed to initialize wine")
            while not diagnostics.tail and time.monotonic() < deadline:
                time.sleep(.01)
            writer.write(b"d3d\n" + b"err:d3d: private\n"*1024)
            while not events.getvalue() and time.monotonic() < deadline:
                time.sleep(.01)
            self.assertFalse(diagnostics.finished.is_set())
            writer.close()
            self.assertTrue(diagnostics.finished.wait(2))
            self.assertEqual(events.getvalue().strip(), "diamond-windows: live-graphics")

    def test_media_probe_failure_is_reported_once_without_guest_paths(self):
        from io import StringIO
        read, write = os.pipe()
        with os.fdopen(write, "wb") as writer:
            writer.write(b"Error: relocating Plt symbols in elf winegstreamer.so\n"
                         b"/private/file failed to delay load winegstreamer.dll\n"
                         b"err:d3d: failed to create a Direct3D device")
        with patch.object(sys, "stderr", new_callable=StringIO) as events:
            diagnostics = launcher.Diagnostics(os.fdopen(read, "rb"))
            self.assertTrue(diagnostics.finished.wait(2))
            self.assertEqual(events.getvalue().split(), ["diamond-windows:", "live-media",
                                                        "diamond-windows:", "live-graphics",
                                                        "diamond-windows:", "live-d3d-device"])

    def test_crash_returns_to_tiles_but_reports_the_signal_to_debug(self):
        from io import StringIO
        read, write = os.pipe()
        with os.fdopen(write, "wb") as writer:
            writer.write(b"Error loading needed lib /private/file")
        with patch.object(launcher.subprocess, "Popen") as process, \
                patch.object(sys, "stderr", new_callable=StringIO) as events:
            process.wait.return_value = -11
            process.stderr = os.fdopen(read, "rb")
            self.assertIn("crashed", launcher.wait_for_program(process, False))
            process.wait.assert_called_once_with()
            self.assertEqual(events.getvalue().split(), ["diamond-windows:", "running",
                                                        "diamond-windows:", "live-library",
                                                        "diamond-windows:", "crash", "-11"])
        for code, output in [(-11, b""), (-6, b""), (139, b""), (1, b"SIGSEGV")]:
            self.assertTrue(launcher.windows_failure(code, output))
        self.assertIn("crashed", launcher.windows_failure(-11, b"", True))

    def test_waiter_keeps_the_same_child_and_reports_its_last_error(self):
        proc = launcher.subprocess.Popen([sys.executable, "-c",
            "import sys; sys.stderr.write('x'*64000+'Failed to initialize wined3d'); sys.exit(1)"],
            stderr=launcher.subprocess.PIPE)
        self.assertIn("3D graphics", launcher.wait_for_program(proc, False))
        self.assertEqual(proc.returncode, 1)
        self.assertTrue(proc.stderr.closed)

    def test_return_does_not_wait_for_lingering_wine_service_or_close_next_app(self):
        import subprocess
        with subprocess.Popen([sys.executable, "-c", "pass"], stderr=subprocess.PIPE) as first:
            read, write = os.pipe()
            first.stderr.close()
            first.stderr = os.fdopen(read, "rb")
            with os.fdopen(write, "wb"), subprocess.Popen(
                    [sys.executable, "-c", "import time; time.sleep(5)"]) as other:
                try:
                    start = time.monotonic()
                    self.assertEqual(launcher.wait_for_program(first, False), "Application closed")
                    self.assertLess(time.monotonic() - start, 1.0)
                    self.assertIsNone(other.poll())
                    self.assertEqual(first.returncode, 0)
                finally:
                    other.terminate()

    def test_msi_flat_and_nested_keep_companions_and_installed_apps(self):
        for box64 in (False, True):
            with self.subTest(box64=box64), tempfile.TemporaryDirectory() as tmp:
                base = Path(tmp).resolve()
                card = base / "state"
                card.mkdir()
                usb, sd = base / "DIAMOND/windows", base / "SD/windows"
                usb.mkdir(parents=True)
                nested = sd / "Tools" / "Installer files"
                nested.mkdir(parents=True)
                flat = usb / "Setup.MSI"
                setup = nested / "My Setup.msi"
                flat.touch()
                setup.touch()
                (nested / "Data.cab").touch()
                (nested / "alias.msi").symlink_to(setup)
                mount = f"23 10 179:1 /.diamond-windows {card} rw,nodev,nosuid - ext4 /dev/mmcblk1p1 rw"
                with patch.object(launcher, "WINDOWS_FOLDERS", (usb, sd)), \
                        patch.object(launcher, "WINDOWS_CARD", card), patch.object(launcher, "BOX64", box64), \
                        patch.object(Path, "read_text", return_value=mount), \
                        patch.object(launcher.subprocess, "run") as check, \
                        patch.object(launcher.subprocess, "Popen") as spawn:
                    check.return_value.returncode = 0
                    self.assertEqual(list(launcher.windows_catalog()), [
                        (flat, "Setup   ·   Installer"),
                        (setup, "My Setup   ·   Installer")])
                    spawn.assert_not_called()
                    profiles = []
                    (card / "wine").mkdir(mode=0o700)
                    prefix = launcher.prefix_dir(card / "wine")
                    prefix.mkdir(mode=0o700)
                    self.populate(prefix)
                    for package in (flat, setup):
                        launcher.start_program(package, {})
                        args, opts = spawn.call_args
                        self.assertEqual(args, ([launcher.WINDOWS_LAUNCHER, "--install", package.name],))
                        self.assertEqual(opts["cwd"], package.parent)
                        profiles.append(opts["env"]["DIAMOND_DEBUG_APP_ID"])
                        package.unlink()
                    self.assertEqual(profiles, ["wine", "wine"])
                    drive = card / profiles[1] / ("prefix64" if box64 else "prefix") / "drive_c"
                    installed = drive / "Program Files/Example/Run.exe"
                    installed.parent.mkdir(parents=True)
                    installed.touch()
                    (installed.parent / "uninstall.exe").touch()
                    (installed.parent / "extra.msi").touch()
                    self.assertEqual(list(launcher.windows_catalog()), [(installed, "Run   ·   Installed")])
                    launcher.start_program(installed, {})
                    args, opts = spawn.call_args
                    self.assertEqual(args, ([launcher.WINDOWS_LAUNCHER, "--run", installed.name],))
                    self.assertEqual(opts["env"]["DIAMOND_DEBUG_APP_ID"], profiles[1])
                    check.return_value.returncode = 1
                    flat.touch()
                    with self.assertRaises(RuntimeError):
                        launcher.start_program(flat, {})
                    self.assertEqual(spawn.call_count, 3)

    def test_windows_catalog_ignores_native_executables(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(launcher.subprocess, "run") as checker:
            root = Path(tmp)
            (root / "program").write_bytes(b"\x7fELF" + bytes(48))
            self.assertEqual(launcher.catalog(root), [])
            checker.assert_not_called()

    def test_auto_discovery_tracks_nested_and_new_folders_without_rechecking_each_tick(self):
        from apk_starter.diamond_library import Watch
        with tempfile.TemporaryDirectory() as tmp, patch.object(launcher.subprocess, "run") as checker:
            root = Path(tmp).resolve()
            windows = root / "windows"
            nested = windows / "Tools" / "Reader"
            nested.mkdir(parents=True)
            card = root / "card"
            card.mkdir()
            # ext4 can timestamp mkdir and the first entry in the same clock
            # tick. Model folders that existed before the discovery pass.
            for folder in (nested, card):
                os.utime(folder, (1, 1))
            with patch.multiple(launcher, WINDOWS_FOLDERS=(windows,), WINDOWS_CARD=card):
                watch = Watch()
                self.assertEqual(list(launcher.windows_catalog(watch)), [])
                self.assertFalse(watch.changed())
                (nested / "Launch.exe").touch()
                self.assertTrue(watch.changed())
                checker.return_value.returncode = 0
                watch = Watch()
                self.assertEqual(list(launcher.windows_catalog(watch))[0][0], nested / "Launch.exe")
                self.assertFalse(watch.changed())
                checker.assert_called_once()
                (nested / "Launch.exe").write_bytes(b"MZ")
                self.assertTrue(watch.changed())
                watch = Watch()
                list(launcher.windows_catalog(watch))
                (card / ("sd-" + "e" * 32)).mkdir()
                self.assertTrue(watch.changed())

    def test_diagnostics_are_bounded_and_explain_only_known_errors(self):
        for line, reason in [(b"err:x11drv:X11DRV_CreateWindow", "display"),
                             (b"err:winediag:nodrv_CreateWindow The explorer process failed to start.", "desktop"),
                             (b"err:winediag:nodrv_CreateWindow The graphics driver is missing.", "display-driver"),
                             (b"err:x11drv: failed to open display", "x11"),
                             (b"x11drv: Can't open display: :0\nnodrv_CreateWindow The explorer process failed to start.", "x11"),
                             (b"err:x11drv: failed to set display mode", "display-mode"),
                             (b"err:wgl: could not initialize GLX", "opengl"),
                             (b"err:d3d: failed to create a Direct3D device", "graphics"),
                             (b"err:d3d: STATUS_CONFLICTING_ADDRESSES", "address-space")]:
            output = b"/private/name Error loading needed lib libXcomposite.so.1\n" + line
            self.assertEqual(launcher.failure_reason(1, output), reason)
            self.assertNotIn("/private", launcher.windows_failure(1, output))
        for line, text in ((b"WINE: c0000135", "library"),
                           (b"wine client error:0: recvmsg: Connection reset by peer", "Wine server"),
                           (b"No space left on device", "full"), (b"Permission denied", "access"),
                           (b"Cannot allocate memory", "memory"), (b"Failed to initialize wined3d", "3D graphics"),
                           (b"005a:err:wgl:could not initialize GLX", "3D graphics"),
                           (b"Bad EXE format", "Incompatible"), (b"unknown", "status 1")):
            message = launcher.windows_failure(1, b"guest output " + line)
            self.assertIn(text, message)
            self.assertNotIn("guest output", message)
        self.assertIn("Installer", launcher.windows_failure(1, b"", True))
        read, write = os.pipe()
        with os.fdopen(write, "wb", buffering=0) as writer, os.fdopen(read, "rb") as reader:
            diagnostics = launcher.Diagnostics(reader)
            writer.write(b"x" * 49000 + b"WINE SIGSEGV")
            limit = time.monotonic() + 3
            while not diagnostics.tail.endswith(b"SIGSEGV") and time.monotonic() < limit:
                time.sleep(.01)
            self.assertTrue(diagnostics.tail.endswith(b"SIGSEGV"))
            self.assertLessEqual(len(diagnostics.tail), 16384)
            # A helper still holds its descriptor. Do not wait for it to exit.
            diagnostics.finished.set()
            while not reader.closed and time.monotonic() < limit:
                time.sleep(.01)
            self.assertTrue(reader.closed)


if __name__ == "__main__":
    unittest.main()
