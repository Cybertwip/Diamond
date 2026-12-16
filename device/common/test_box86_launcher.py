# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("box86_launcher", Path(__file__).with_name("box86-launcher.py"))
launcher = importlib.util.module_from_spec(spec)
with patch.object(sys, "path", [str(Path(__file__).resolve().parents[2] / "apps/apk-starter/src"), *sys.path]):
    spec.loader.exec_module(launcher)


class Box86Environment(unittest.TestCase):
    @patch("apk_starter.diamond_mount.approved_device")
    def test_only_approved_fuse_mount_can_back_each_profile(self, approved):
        for card, profile in ((launcher.CARD, "box86"), (launcher.WINDOWS_CARD, "windows")):
            line = (f"23 10 0:14 /.diamond-{profile} {card} rw,nodev,nosuid - fuse.ext4 "
                    "/dev/mmcblk1 rw,user_id=0,group_id=0,default_permissions,allow_other")
            approved.return_value = False
            with self.assertRaises(RuntimeError):
                launcher.check_mount(card, line)
            approved.return_value = True
            launcher.check_mount(card, line)
            approved.assert_called_with("0:14")
            for bad in (line.replace("rw,nodev", "ro,nodev"), line.replace("nodev,", ""),
                        line.replace(f"/.diamond-{profile}", "/.diamond-android")):
                with self.assertRaises(RuntimeError):
                    launcher.check_mount(card, bad)

    def test_mount_requires_dedicated_writable_profile(self):
        card = launcher.CARD
        valid = f"23 10 179:1 /.diamond-box86 {card} rw,nodev,nosuid - ext4 /dev/mmcblk1p1 rw"
        launcher.check_mount(card, valid)
        for invalid in ("", valid.replace("/.diamond-box86", "/.diamond-android"),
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
            self.assertEqual(launcher.catalog(root, windows=True), [root / "loose.exe", exe])
            check.assert_any_call([launcher.WINDOWS_LAUNCHER, "--check", "loose.exe"], cwd=root)
            check.assert_any_call(
                ["/usr/bin/diamond-windows", "--check", exe.name], cwd=folder)
            check.return_value.returncode = 1
            self.assertEqual(launcher.catalog(root, windows=True), [])
            check.reset_mock()
            self.assertEqual(launcher.catalog(root / "alias", windows=True), [])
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
                    launcher.start_program(exe, env, windows=True)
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
                    launcher.start_program(exe, env, windows=True)
                check.return_value.returncode = 0
                (root / "alias").symlink_to(folder)
                with self.assertRaises(RuntimeError):
                    launcher.start_program(root / "alias" / exe.name, env, windows=True)
                mounts.return_value = mount.replace(".diamond-windows", ".diamond-box86")
                with self.assertRaises(RuntimeError):
                    launcher.start_program(exe, env, windows=True)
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
                        launcher.start_program(package, {}, windows=True)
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
                    launcher.start_program(installed, {}, windows=True)
                    args, opts = spawn.call_args
                    self.assertEqual(args, ([launcher.WINDOWS_LAUNCHER, "--run", installed.name],))
                    self.assertEqual(opts["env"]["DIAMOND_DEBUG_APP_ID"], profiles[1])
                    check.return_value.returncode = 1
                    flat.touch()
                    with self.assertRaises(RuntimeError):
                        launcher.start_program(flat, {}, windows=True)
                    self.assertEqual(spawn.call_count, 3)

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
