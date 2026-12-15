# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Check the actual ramdisk contents and reject incompatible helper inputs."""
import gzip
import importlib.util
import os
from pathlib import Path
import stat
import struct
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
spec = importlib.util.spec_from_file_location("runtime_packager", ROOT / "build-initramfs.py")
packager = importlib.util.module_from_spec(spec)
spec.loader.exec_module(packager)


def elf(arch="arm", interp=False, static_pie=False):
    headers = [1] + ([3] if interp else [2] if static_pie else [])
    header_size, ph_size = (52, 32) if arch == "arm" else (64, 56)
    data = bytearray(header_size + ph_size * len(headers))
    data[:6] = b"\x7fELF" + bytes([1 if arch == "arm" else 2, 1])
    struct.pack_into("<HH", data, 16, 3 if static_pie else 2, 40 if arch == "arm" else 183)
    if arch == "arm":
        struct.pack_into("<I", data, 28, header_size)
        struct.pack_into("<HH", data, 42, ph_size, len(headers))
    else:
        struct.pack_into("<Q", data, 32, header_size)
        struct.pack_into("<HH", data, 54, ph_size, len(headers))
    for index, kind in enumerate(headers):
        struct.pack_into("<I", data, header_size + index * ph_size, kind)
    return bytes(data)


def unpack_newc(data):
    """Read produced archive bytes without extracting files or device nodes."""
    entries = {}
    offset = 0
    while offset + 110 <= len(data):
        header = data[offset:offset + 110]
        if header[:6] != b"070701":
            raise AssertionError("invalid generated cpio header")
        fields = [int(header[6 + i * 8:14 + i * 8], 16) for i in range(13)]
        name_size, content_size = fields[11], fields[6]
        name = data[offset + 110:offset + 110 + name_size - 1].decode()
        start = (offset + 110 + name_size + 3) & ~3
        end = start + content_size
        if end > len(data):
            raise AssertionError("generated archive is truncated")
        if name == "TRAILER!!!":
            return entries
        entries[name] = (data[start:end], fields[1])
        offset = (end + 3) & ~3
    raise AssertionError("generated archive lacks trailer")


class RuntimePackagingTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.path = Path(self.temporary.name)
        self.busybox = self.path / "busybox"
        self.busybox.write_bytes(elf())
        self.helper = self.path / "diamond-target"
        self.helper.write_bytes(elf() + b"target-helper-marker")
        self.helper.chmod(0o644)  # Packaging must not require executing it.
        self.output = self.path / "initramfs.cpio.gz"

    def tearDown(self):
        self.temporary.cleanup()

    def command(self, output=None, arch="arm"):
        return [sys.executable, str(ROOT / "build-initramfs.py"),
                "--busybox", str(self.busybox), "--arch", arch,
                "--target-helper", str(self.helper), "--output", str(output or self.output)]

    def test_usb_helper_and_convenience_links_are_always_packaged(self):
        entries = {name: (data, mode) for name, data, mode in packager.archive_entries(self.busybox, None, None)}
        content, mode = entries["sbin/diamond-usb-console"]
        self.assertEqual(content, (ROOT / "runtime/usb-console.sh").read_bytes())
        self.assertEqual(mode, stat.S_IFREG | 0o755)
        self.assertNotIn("sbin/diamond-target", entries)
        self.assertNotIn("sbin/diamond-startup-log", entries)
        for applet in ("rm", "chmod", "mknod", "ln", "mdev", "stty", "cttyhack", "tail"):
            self.assertEqual(entries[f"bin/{applet}"], (b"busybox", stat.S_IFLNK | 0o777))

    def test_cli_packages_unexecuted_helper_with_executable_archive_mode(self):
        result = subprocess.run(self.command(), text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        entries = unpack_newc(gzip.decompress(self.output.read_bytes()))
        self.assertEqual(entries["sbin/diamond-target"], (self.helper.read_bytes(), stat.S_IFREG | 0o755))
        self.assertEqual(entries["sbin/diamond-usb-console"][1], stat.S_IFREG | 0o755)
        self.assertEqual(entries["init"][0], (ROOT / "runtime/init").read_bytes())
        self.assertEqual(self.helper.stat().st_mode & 0o777, 0o644)
        self.assertEqual(entries["dev/console"][1], stat.S_IFCHR | 0o600)

    def test_mdev_policy_preserves_basic_device_access_after_every_scan(self):
        import re
        entries = {name: (data, mode) for name, data, mode in packager.archive_entries(self.busybox, None, None)}
        content, mode = entries["etc/mdev.conf"]
        self.assertEqual(mode, stat.S_IFREG | 0o644)
        rules = [line.split() for line in content.decode().splitlines() if line.strip() and not line.startswith("#")]
        def applied(name):
            return next(((owner, int(permissions, 8)) for pattern, owner, permissions in rules
                         if re.fullmatch(pattern, name)), ("0:0", 0o660))
        for name in ("null", "zero", "random", "urandom", "tty", "ptmx"):
            self.assertEqual(applied(name), ("0:0", 0o666))
        for name in ("console", "kmsg"):
            self.assertEqual(applied(name), ("0:0", 0o600))
        for name in ("input/event0", "mmcblk0", "fb0", "null-other"):
            self.assertEqual(applied(name), ("0:0", 0o660))

    def test_mainline_profile_packages_configfs_adapter_and_explicit_dispatch(self):
        result = subprocess.run(self.command() + ["--usb-stack", "configfs"], text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        entries = unpack_newc(gzip.decompress(self.output.read_bytes()))
        self.assertEqual(entries["etc/diamond-usb-stack"][0], b"configfs\n")
        self.assertEqual(entries["sbin/diamond-usb-console-mainline"],
                         ((ROOT / "runtime/usb-console-mainline.sh").read_bytes(), stat.S_IFREG | 0o755))
        self.assertEqual(entries["sbin/diamond-startup-log"],
                         ((ROOT / "runtime/startup-log.sh").read_bytes(), stat.S_IFREG | 0o755))
        self.assertIn("sbin/diamond-usb-console", entries)
        self.assertIn(b"/etc/diamond-usb-stack", entries["init"][0])
        self.assertIn(b"diamond_usb_helper=/sbin/diamond-usb-console-mainline", entries["init"][0])

    def test_wrong_helper_architecture_fails_without_output(self):
        self.helper.write_bytes(elf("arm64"))
        result = subprocess.run(self.command(), text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("target helper architecture arm64 differs from BusyBox architecture arm", result.stderr)
        self.assertFalse(self.output.exists())

    def test_requested_kernel_architecture_is_also_enforced(self):
        result = subprocess.run(self.command(arch="arm64"), text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("BusyBox architecture arm differs from requested arm64", result.stderr)
        self.assertFalse(self.output.exists())

    def test_dynamic_helper_rejected_but_static_pie_program_header_allowed(self):
        self.helper.write_bytes(elf(interp=True))
        with self.assertRaisesRegex(ValueError, "Target helper has PT_INTERP"):
            packager.archive_entries(self.busybox, None, None, self.helper)
        self.helper.write_bytes(elf(static_pie=True))
        entries = {name: (data, mode) for name, data, mode in packager.archive_entries(self.busybox, None, None, self.helper)}
        self.assertEqual(entries["sbin/diamond-target"][0], self.helper.read_bytes())

    def test_arm64_helper_and_busybox_are_supported(self):
        self.busybox.write_bytes(elf("arm64"))
        self.helper.write_bytes(elf("arm64"))
        result = subprocess.run(self.command(arch="arm64"), text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        entries = unpack_newc(gzip.decompress(self.output.read_bytes()))
        self.assertEqual(packager.require_static_arm(entries["sbin/diamond-target"][0]), "arm64")

    def test_helper_input_aliases_are_preserved(self):
        original = self.helper.read_bytes()
        hardlink, symlink = self.path / "hardlink", self.path / "symlink"
        os.link(self.helper, hardlink)
        symlink.symlink_to(self.helper)
        for output in (self.helper, hardlink, symlink):
            with self.subTest(output=output):
                result = subprocess.run(self.command(output=output), text=True, capture_output=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("aliases an input", result.stderr)
                self.assertEqual(self.helper.read_bytes(), original)

    def test_arm64_boot_pins_the_64_bit_apps_config_and_keeps_static_arm_helpers(self):
        from apps import make_config
        dashboard = self.path / "dashboard"
        dashboard.write_bytes(elf())
        self.busybox.write_bytes(elf() + b"\0" + b"\0".join(x.encode() for x in packager.APPS_APPLETS) + b"\0")
        config = self.path / "apps.conf"
        for arch in ("arm", "arm64"):
            config.write_bytes(make_config({"start_sector": 192, "num_sectors": 131072},
                                           {"filesystem": {"uuid": "cf83b238-bad8-4cb9-9e34-50a7f21cf17b"}},
                                           "a" * 64, "b" * 64, arch))
            entries = {name: data for name, data, mode in packager.archive_entries(
                self.busybox, None, None, self.helper, dashboard, "configfs", config)}
            self.assertIn(f"expected_arch={arch}\n".encode(), entries["sbin/diamond-apps-mount"])
            self.assertEqual(packager.require_static_arm(entries["sbin/diamond-target"]), "arm")
            self.assertEqual(entries["etc/diamond-apps.conf"], config.read_bytes())

    def test_board_only_keeps_storage_without_an_apps_supervisor(self):
        dashboard = self.path / "dashboard"
        dashboard.write_bytes(elf())
        profile = self.path / "storage.conf"
        profile.write_bytes(b"storage=fixture\n")
        self.busybox.write_bytes(elf() + b"\0" + b"\0".join(
            x.encode() for x in packager.STORAGE_APPLETS) + b"\0")
        entries = {name: data for name, data, mode in packager.archive_entries(
            self.busybox, None, None, self.helper, dashboard, "configfs", storage_profile=profile)}
        self.assertIn("sbin/diamond-storage", entries)
        self.assertEqual(entries["etc/diamond/storage-profile.conf"], profile.read_bytes())
        self.assertNotIn("etc/diamond-apps.conf", entries)
        self.assertNotIn("etc/diamond-application-runtime", entries)

    def test_diamond_archive_contains_real_dashboard_supervisor_and_font_notices(self):
        dashboard = self.path / "dashboard"
        dashboard.write_bytes(elf() + b"compiled-dashboard-marker")
        result = subprocess.run(self.command() + ["--dashboard", str(dashboard)], text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        entries = unpack_newc(gzip.decompress(self.output.read_bytes()))
        self.assertEqual(entries["opt/diamond/bin/dashboard"], (dashboard.read_bytes(), stat.S_IFREG | 0o755))
        self.assertEqual(entries["sbin/diamond-session"], ((ROOT / "runtime/diamond-session.sh").read_bytes(), stat.S_IFREG | 0o755))
        self.assertIn(b"/sbin/diamond-session", entries["init"][0])
        self.assertIn("sbin/diamond-usb-console", entries)
        self.assertIn("usr/share/licenses/diamond/LICENSE_DEJAVU", entries)
        self.assertIn("usr/share/licenses/diamond/LICENSE_UNIFONT", entries)
        self.assertNotIn("sbin/diamond-j36-init", entries)

    def test_diamond_requires_matching_static_arm_and_recovery_helper(self):
        dashboard = self.path / "dashboard"
        for binary in (elf("arm64"), elf(interp=True)):
            dashboard.write_bytes(binary)
            with self.assertRaises(ValueError):
                packager.archive_entries(self.busybox, None, None, self.helper, dashboard)
        dashboard.write_bytes(elf())
        with self.assertRaisesRegex(ValueError, "requires the matching diamond-target helper"):
            packager.archive_entries(self.busybox, None, None, None, dashboard)

    def test_diamond_output_alias_does_not_overwrite_the_executable(self):
        dashboard = self.path / "dashboard"
        original = elf() + b"dashboard-input"
        dashboard.write_bytes(original)
        result = subprocess.run(self.command(output=dashboard) + ["--dashboard", str(dashboard)], text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(dashboard.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
