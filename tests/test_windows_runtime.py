"""Focused host checks for the shared Windows debug gate and stager."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
COMMON = ROOT / "device/common"
spec = importlib.util.spec_from_file_location("stage_wine32", COMMON / "stage-wine32.py")
wine = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wine)


class WindowsBuildConfig(unittest.TestCase):
    def test_shell_and_python_builder_setting_cli(self):
        cases = (
            ({}, "1", 0),
            ({"DIAMOND_WIN32": "0"}, "0", 0),
            ({"DIAMOND_WINE32": "0"}, "0", 0),
            ({"DIAMOND_WIN32": "0", "DIAMOND_WINE32": "1"}, "0", 0),
            ({"DIAMOND_WIN32": "", "DIAMOND_WINE32": "1"}, "", 1),
        )
        for values, expected, code in cases:
            env = {k:v for k,v in os.environ.items() if k not in ("DIAMOND_WIN32", "DIAMOND_WINE32")}
            result = subprocess.run(["python3", str(COMMON/"win32_config.py")], env=env | values,
                                    text=True, capture_output=True, check=False)
            with self.subTest(values=values):
                self.assertEqual(result.returncode, code)
                self.assertEqual(result.stdout.strip(), expected)


def pe32():
    data = bytearray(512)
    data[:2] = b"MZ"
    struct.pack_into("<I", data, 0x3C, 0x80)
    data[0x80:0x84] = b"PE\0\0"
    struct.pack_into("<HHIIIHH", data, 0x84, 0x14C, 1, 0, 0, 0, 224, 2)
    struct.pack_into("<H", data, 0x98, 0x10B)
    struct.pack_into("<I", data, 0x98 + 16, 4096)
    struct.pack_into("<H", data, 0x98 + 68, 3)
    struct.pack_into("<I", data, 0x98 + 92, 16)
    return data


class WindowsRuntimeAdapter(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("cc"):
            raise unittest.SkipTest("host C compiler required")
        cls.tmp = tempfile.TemporaryDirectory(prefix="diamond-windows-gate-")
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.base = Path(cls.tmp.name)
        cls.check = cls.base / "check"
        cls.exe = cls.base / "Hello.exe"
        source = cls.base / "check.c"
        source.write_text(r'''
#define _GNU_SOURCE
#include "debug-windows.h"
int main(int argc, char **argv) {
    if (argc != 3) return 100;
    int f = open(argv[2], O_RDONLY|O_CLOEXEC|O_NOFOLLOW);
    if (f < 0) return 101;
    switch (argv[1][0]) {
        case 'p': return diamond_debug_windows_pe32(f) ? 1 : 0;
        case 'w': return diamond_debug_windows_preflight(f) ? 2 : 0;
        case 'x':
            if (diamond_debug_windows_exec(f, "../Hello.exe", NULL) == 0) return 102;
            return errno == EPERM || errno == EINVAL ? 3 : 103;
        default: return 104;
    }
}
''')
        subprocess.run(["cc", "-std=c99", "-Wall", "-Wextra", "-Werror", "-I", str(COMMON),
                        str(source), "-o", str(cls.check)], check=True)

    def invoke(self, mode, content):
        self.exe.write_bytes(content)
        return subprocess.run([self.check, mode, self.exe], capture_output=True, text=True)

    def test_native_pe32_accepted_but_managed_other_abi_and_bad_types_rejected(self):
        self.assertEqual(self.invoke("peek", pe32()).returncode, 0)
        for offset, pack, value in ((0x84, "<H", 0x8664), (0x98, "<H", 0x20B),
                                    (0x96, "<H", 0x2002), (0x98 + 68, "<H", 1),
                                    (0x98 + 208, "<I", 512), (0x3C, "<I", 0xFFFFFFFF),
                                    (0x98 + 92, "<I", 17)):
            with self.subTest(offset=offset, value=value):
                altered = pe32()
                struct.pack_into(pack, altered, offset, value)
                self.assertEqual(self.invoke("peek", altered).returncode, 1)
        self.assertEqual(self.invoke("peek", pe32()[:0x98]).returncode, 1)

    @unittest.skipIf(all(Path(path).exists() for path in (
        "/usr/bin/box86", "/usr/lib/wine/wine", "/usr/lib/wine/wineserver32")),
        "Wine and Box86 are already installed in this test root")
    def test_wine_missing_is_not_a_working_guest(self):
        result = self.invoke("wine", pe32())
        self.assertEqual(result.returncode, 2)
        self.assertIn("Windows runtime unavailable", result.stderr)

    def test_exec_rejects_an_unpinned_path_before_guest_execution(self):
        self.assertEqual(self.invoke("x", pe32()).returncode, 3)


class WineStager(unittest.TestCase):
    def test_compressed_guest_and_mount_directories_reused_across_builds(self):
        calls = []

        def package_tool(command):
            calls.append(command[0])
            if command[0] == "dpkg-deb":
                for name in wine.TREES:
                    directory = Path(command[-1]) / name
                    directory.mkdir(parents=True)
                    (directory / "fixture").write_bytes(b"guest")
            else:
                self.assertEqual(command[0], "mksquashfs")
                self.assertEqual(command[command.index("-processors") + 1], "12")
                Path(command[2]).write_bytes(b"packed")

        with tempfile.TemporaryDirectory() as tmp, patch.object(wine.shutil, "which", return_value="mksquashfs"), \
                patch.object(wine, "elf"), patch.object(wine, "verify_guest", return_value=1), \
                patch.object(wine, "packages", return_value=[("wine.deb", {"package": "wine32"})]), \
                patch.object(wine, "call", side_effect=package_tool):
            base = Path(tmp).resolve()
            for name in ("cold", "warm"):
                destination = base / name
                destination.mkdir()
                wine.stage(destination, base / "cache", squashfs=True, jobs=12)
                packed = destination / wine.SQUASHFS
                storage = json.loads((destination / wine.RECEIPT).read_text())["storage"]
                self.assertEqual(storage["sha256"], wine.sha256(packed))
                self.assertEqual(packed.read_bytes(), b"packed")
                for tree in wine.TREES:
                    self.assertEqual(list((destination / tree).iterdir()), [])
            self.assertEqual(calls, ["dpkg-deb", "mksquashfs"])

    def test_closure_copy_never_link_aliases_into_native_libraries(self):
        with tempfile.TemporaryDirectory(prefix="diamond-wine-copy-") as tmp:
            base = Path(tmp)
            raw = base / "raw"
            out = base / "out"
            for name in wine.TREES:
                (raw / name).mkdir(parents=True)
            guest = raw / "usr/lib/i386-linux-gnu"
            (guest / "liba.so.1").write_bytes(b"guest")
            (guest / "liba.so").symlink_to("liba.so.1")
            (raw / "usr/lib/libnative.so").write_bytes(b"native")
            (guest / "alias.so").symlink_to("../libnative.so")
            (guest / "missing.so").symlink_to("not-present")
            wine.copy_guest(raw, out)
            guest = out / "usr/lib/i386-linux-gnu"
            self.assertEqual((guest / "liba.so").read_bytes(), b"guest")
            self.assertFalse((guest / "alias.so").is_symlink())
            self.assertFalse((guest / "missing.so").is_symlink())
            self.assertFalse((out / "usr/lib/libnative.so").exists())

    def test_wrong_arch_elf_rejected_before_package_resolution(self):
        with tempfile.TemporaryDirectory(prefix="diamond-wine-abi-") as tmp:
            base = Path(tmp)
            box = base / "usr/bin/box86"
            box.parent.mkdir(parents=True)
            shutil.copyfile(os.path.realpath("/bin/sh"), box)
            with self.assertRaisesRegex(ValueError, "Wrong executable architecture"):
                wine.elf(box, 40)


if __name__ == "__main__":
    unittest.main()
