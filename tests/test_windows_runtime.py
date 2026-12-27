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


def pe64():
    data = pe32()
    struct.pack_into("<H", data, 0x84, 0x8664)
    struct.pack_into("<H", data, 0x94, 240)
    struct.pack_into("<H", data, 0x98, 0x20B)
    struct.pack_into("<I", data, 0x98 + 92, 0)
    struct.pack_into("<I", data, 0x98 + 108, 16)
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
    if (argv[1][0] == 'd') return strcmp(DIAMOND_WIN_DLL_PATH, argv[2]) != 0;
    if (argv[1][0] == 'g') {
        unsetenv("DIAMOND_WINDOWS_GLES");
        unsetenv("DIAMOND_WINDOWS_EGL");
        setenv("LIBGL_ALWAYS_SOFTWARE","1",1);
        setenv("GALLIUM_DRIVER","llvmpipe",1);
        setenv("BOX86_LIBGL","/tmp/untrusted",1);
        if (diamond_win_graphics()) return 105;
        const char *overrides=getenv("WINEDLLOVERRIDES");
        return getenv("LIBGL_ALWAYS_SOFTWARE") || getenv("GALLIUM_DRIVER") ||
            getenv("BOX86_LIBGL") || !overrides || !strstr(overrides,"opengl32,wined3d,winevulkan=");
    }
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

        cls.wow = cls.base / "wow"
        subprocess.run(["cc", "-std=c99", "-Wall", "-Wextra", "-Werror", "-DDIAMOND_BOX64",
                        "-I", str(COMMON), str(source), "-o", str(cls.wow)], check=True)

    def test_native_dll_directories_match_wine_guest_layout(self):
        for adapter, directories in (
            (self.check, [r"Z:\usr\lib\i386-linux-gnu\wine\i386-windows"]),
            (self.wow, [r"Z:\usr\lib\x86_64-linux-gnu\wine\x86_64-windows",
                        r"Z:\usr\lib\x86_64-linux-gnu\wine\i386-windows"]),
        ):
            subprocess.run([adapter, "dirs", ";".join(directories)], check=True)

    def test_catalog_runs_the_selected_exe_without_injecting_switches(self):
        # Capture the catalog's call at the Wine boundary. No guest is run.
        source = self.base / "catalog.c"
        source.write_text(r'''
#define _GNU_SOURCE
#define _FILE_OFFSET_BITS 64
#define DIAMOND_WINDOWS_CATALOG 1
#include "debug-windows.h"
static void capture(int fd, const char *leaf, char *const *args) {
    if (fd < 0 || diamond_debug_windows_pe32(fd)) exit(90);
    puts(diamond_win_dll_overrides(leaf));
    puts(leaf);
    if (args) while (*args) puts(*args++);
    exit(0);
}
#define diamond_win_runtime_preflight() 0
#define diamond_debug_windows_exec capture
#include "windows-launch.c"
''')
        self.exe.write_bytes(pe32())
        for flag in ([], ["-DDIAMOND_BOX64"]):
            catalog = self.base / "catalog"
            subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", *flag,
                            "-I", str(COMMON), str(source), "-o", str(catalog)], check=True)
            for name in (self.exe.name, "HaloCE.EXE"):
                (self.base / name).write_bytes(pe32())
                output = subprocess.check_output([catalog, "--run", name], cwd=self.base, text=True)
                self.assertEqual(output.splitlines()[1:], [name])
                self.assertEqual(subprocess.run([catalog, "--run-windowed", name],
                                                cwd=self.base).returncode, 2)
            self.assertEqual(subprocess.run([catalog, "--run", self.exe.name, "-extra"],
                                            cwd=self.base).returncode, 2)

    def test_unprobed_display_cannot_fall_back_to_software(self):
        for runner in (self.check, self.wow):
            subprocess.run([runner, "graphics", "-"], check=True)

    def test_wow64_accepts_both_pe_widths_and_checks_optional_header(self):
        def check(data):
            self.exe.write_bytes(data)
            return subprocess.run([self.wow, "peek", self.exe]).returncode
        self.assertEqual(check(pe32()), 0)
        self.assertEqual(check(pe64()), 0)
        self.assertEqual(self.invoke("peek", pe64()).returncode, 1)
        for offset, fmt, value in ((0x84, "<H", 0x14c), (0x84, "<H", 0xaa64),
                                   (0x98, "<H", 0x10b), (0x94, "<H", 111),
                                   (0x98 + 108, "<I", 17), (0x98 + 224, "<I", 512)):
            data = pe64()
            struct.pack_into(fmt, data, offset, value)
            with self.subTest(offset=offset, value=value):
                self.assertEqual(check(data), 1)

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
    def test_wow64_i386_download_selects_only_authenticated_libwine(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            archive = work / "archives/libwine_i386.deb"
            request = "libwine=" + wine.WINE_VERSION
            def apt(command, capture=False, *, cwd=None):
                fields = f"Package: libwine\nVersion: {wine.WINE_VERSION}\nArchitecture: i386\n"
                if command[0] == "apt-cache":
                    return fields + f"SHA256: {wine.hashlib.sha256(b'fixture').hexdigest()}\n"
                if command[0] == "dpkg-deb":
                    return fields
                self.assertIn("APT::Architecture=i386", command)
                if command[-1] == "update":
                    return
                self.assertEqual(command[-2:], ["download", request])
                self.assertEqual(cwd, archive.parent)
                archive.write_bytes(b"fixture")
            with patch.object(wine, "call", side_effect=apt):
                files = wine.packages(work, pe_only=True)
                self.assertEqual([p for p, _ in files], [archive])
                archive.write_bytes(b"changed")
                with self.assertRaisesRegex(RuntimeError, "authenticated Debian index"):
                    wine.packages(work, pe_only=True)

    def test_wow64_uses_only_amd64_unix_and_both_pe_trees(self):
        def executable(cpu):
            data = bytearray(64)
            data[:7] = b"\x7fELF\x02\x01\x01"
            struct.pack_into("<HH", data, 16, 3, cpu)
            return data

        def resolved(work, arch="i386", *, pe_only=False):
            self.assertEqual(pe_only, arch == "i386")
            return [(arch, {"architecture": arch, "package": "libwine", "version": wine.WINE_VERSION})]

        def put(path, data):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)

        packed = []
        def package_tool(command, capture=False):
            if command[0] == "readelf":
                return ""
            if command[0] == "mksquashfs":
                guest = Path(command[1])
                self.assertFalse((guest / "usr/lib/i386-linux-gnu").exists())
                self.assertFalse((guest / wine.WOW64_ROOT / "i386-unix").exists())
                self.assertEqual(command[command.index("-processors") + 1], "12")
                packed.append(wine.verify_guest(guest, wow64=True))
                dll = guest / wine.WOW64_ROOT / "i386-windows/ntdll.dll"
                original = dll.read_bytes()
                dll.write_bytes(pe64())
                with self.assertRaisesRegex(ValueError, "PE architecture"):
                    wine.verify_guest(guest, wow64=True)
                dll.write_bytes(original)
                Path(command[2]).write_bytes(b"packed guest")
                return
            self.assertEqual(command[0], "dpkg-deb")
            root = Path(command[-1])
            if command[-2] == "amd64":
                payload = pe64()
                directory = root / wine.WOW64_ROOT / "x86_64-windows"
                for name in ("usr/lib/wine/wine64", "usr/lib/wine/wineserver64",
                             wine.WOW64_ROOT + "/x86_64-unix/ntdll.so"):
                    put(root / name, executable(62))
                for name in ("wow64.dll", "wow64cpu.dll", "wow64win.dll"):
                    put(directory / name, payload)
                put(root / "usr/share/wine/wine.inf", b"wine")
                put(root / "usr/i686-w64-mingw32/lib/zlib1.dll", pe32())
                put(root / "usr/x86_64-w64-mingw32/lib/zlib1.dll", pe64())
            else:
                payload = pe32()
                directory = root / "usr/lib/i386-linux-gnu/wine/i386-windows"
                put(directory.parent / "i386-unix/ntdll.so", b"exclude")
            for name in ("ntdll.dll", "kernel32.dll", "kernelbase.dll", "wineboot.exe", "cmd.exe",
                         "msiexec.exe", "msi.dll"):
                put(directory / name, payload)

        with tempfile.TemporaryDirectory() as tmp, patch.object(wine, "packages", side_effect=resolved), \
                patch.object(wine, "call", side_effect=package_tool):
            base = Path(tmp).resolve()
            for name in ("first", "reused"):
                dest = base / name
                put(dest / "usr/bin/box64", executable(183))
                wine.stage_wow64(dest, base / "cache", 12)
                receipt = json.loads((dest / wine.WOW64_RECEIPT).read_text())
                self.assertEqual(receipt["pe_architectures"], ["i386", "amd64"])
                self.assertEqual(receipt["storage"]["sha256"], wine.sha256(dest / wine.WOW64_SQUASHFS))
                for tree in wine.WOW64_TREES:
                    self.assertEqual(list((dest / tree).iterdir()), [])
            self.assertEqual(packed, [3])

    def test_strip_only_wine_builtins_and_check_the_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            module = directory / "kernel32.dll"
            data = pe32()
            data[64:80] = b"Wine builtin DLL"
            module.write_bytes(data + b"symbols")
            (directory / "zlib1.dll").write_bytes(pe32())
            (directory / "link.dll").symlink_to(module)
            self.assertEqual(wine.strip_wine32_builtins(directory, None), 0)

            def strip(command):
                self.assertEqual(command, ["strip", "--strip-unneeded", "--preserve-dates", str(module)])
                module.write_bytes(data)

            with patch.object(wine, "call", side_effect=strip):
                self.assertEqual(wine.strip_wine32_builtins(directory, "strip"), 7)
            with patch.object(wine, "call", side_effect=lambda _: module.write_bytes(pe32())):
                with self.assertRaisesRegex(ValueError, "Wine builtin"):
                    wine.strip_wine32_builtins(directory, "strip")

    @patch.object(wine, "pe_strip_tool", return_value=None)
    def test_compressed_guest_and_mount_directories_reused_across_builds(self, _strip):
        calls = []

        def package_tool(command):
            calls.append(command[0])
            if command[0] == "dpkg-deb":
                for name in wine.TREES:
                    directory = Path(command[-1]) / name
                    directory.mkdir(parents=True)
                    (directory / "fixture").write_bytes(b"guest")
                raw = Path(command[-1])
                (raw / "usr/lib/wine/wineserver").write_text("exec wineserver32")
                (raw / "usr/lib/i386-linux-gnu/wine/i386-windows").mkdir(parents=True)
                dll = raw / "usr/i686-w64-mingw32/lib/zlib1.dll"
                dll.parent.mkdir(parents=True)
                dll.write_bytes(pe32())
            else:
                self.assertEqual(command[0], "mksquashfs")
                self.assertEqual(command[command.index("-processors") + 1], "12")
                guest = Path(command[1])
                self.assertEqual((guest / "usr/lib/i386-linux-gnu/wine/i386-windows/zlib1.dll").read_bytes(), pe32())
                server = guest / "usr/lib/wine/wineserver"
                self.assertIn('exec /usr/bin/box86 /usr/lib/wine/wineserver32 -p8 "$@"', server.read_text())
                self.assertTrue(server.stat().st_mode & 0o111)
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

    def test_trusted_zlib_permissions_are_independent_of_worker_umask(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dll = root / "usr/i686-w64-mingw32/lib/zlib1.dll"
            dll.parent.mkdir(parents=True)
            dll.write_bytes(pe32())
            mask = os.umask(0o002)
            try:
                self.assertEqual(wine.install_zlib(root, root, "i686")[0], 1)
                staged = root / "zlib1.dll"
                self.assertEqual(staged.stat().st_mode & 0o777, 0o644)
                staged.chmod(0o664)
                self.assertEqual(wine.install_zlib(root, root, "i686")[0], 0)
                self.assertEqual(staged.stat().st_mode & 0o777, 0o644)
            finally:
                os.umask(mask)

    def test_box86_requires_the_i386_zlib_module(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dll = root / "usr/i686-w64-mingw32/lib/zlib1.dll"
            dll.parent.mkdir(parents=True)
            dll.write_bytes(pe64())
            with self.assertRaisesRegex(ValueError, "Wrong Wine PE"):
                wine.install_zlib(root, root, "i686")
            dll.unlink()
            with self.assertRaisesRegex(ValueError, "Missing Debian"):
                wine.install_zlib(root, root, "i686")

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
