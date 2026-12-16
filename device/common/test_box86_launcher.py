# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
import errno
import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("box86_launcher", Path(__file__).with_name("box86-launcher.py"))
launcher = importlib.util.module_from_spec(spec)
with patch.object(sys, "path", [str(Path(__file__).resolve().parents[2] / "apps/apk-starter/src"), *sys.path]):
    spec.loader.exec_module(launcher)


class Box86Environment(unittest.TestCase):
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

    def test_windows_launch_rechecks_file_and_isolates_prefixes(self):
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
                self.assertRegex(ids[0], r"^sd-[0-9a-f]{32}$")
                self.assertEqual(ids[0], ids[2])
                self.assertNotEqual(ids[0], ids[1])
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
                    for package in (flat, setup):
                        launcher.start_program(package, {})
                        args, opts = spawn.call_args
                        self.assertEqual(args, ([launcher.WINDOWS_LAUNCHER, "--install", package.name],))
                        self.assertEqual(opts["cwd"], package.parent)
                        profiles.append(opts["env"]["DIAMOND_DEBUG_APP_ID"])
                        package.unlink()
                    self.assertNotEqual(*profiles)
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
        for line, text in ((b"WINE: c0000135", "library"), (b"SIGSEGV", "crashed"),
                           (b"wine client error:0: recvmsg: Connection reset by peer", "Wine server"),
                           (b"No space left on device", "full"), (b"Permission denied", "access"),
                           (b"Cannot allocate memory", "memory"), (b"Failed to initialize wined3d", "3D graphics"),
                           (b"Bad EXE format", "Incompatible"), (b"unknown", "status 1")):
            message = launcher.windows_failure(1, b"guest output " + line)
            self.assertIn(text, message)
            self.assertNotIn("guest output", message)
        self.assertIn("crashed", launcher.windows_failure(-11, b""))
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
