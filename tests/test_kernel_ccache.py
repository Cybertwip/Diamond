# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
import importlib.util
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[1]
HELPER = REPO / "device/common/kernel_ccache.py"
SPEC = importlib.util.spec_from_file_location("diamond_kernel_ccache", HELPER)
cache = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(cache)


class KernelCacheTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="diamond cache ")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.tools = self.root / "toolchain"
        self.tools.mkdir()
        self.cc1 = self.tools / "cc1"
        self.cc1.write_bytes(b"cc1 identity")
        self.cc1.chmod(0o755)
        self.assembler = self.tools / "as"
        self.assembler.write_bytes(b"assembler identity")
        self.assembler.chmod(0o755)
        self.arm = self.compiler("arm-linux-gnueabihf")
        self.arm64 = self.compiler("aarch64-linux-gnu")
        self.cache_exe = self.script("ccache", '''#!/bin/sh
if [ "$1" = "--version" ]; then echo "ccache version 4.11.2"; exit 0; fi
printf '%s\n' "$CCACHE_DIR" >> "$DIAMOND_TEST_CACHE_CALLS"
exec "$@"
''')
        self.log = self.root / "cache-calls"
        # Removing the fixture must also hide any system-wide ccache.
        for command in ("cp", "make"):
            (self.tools / command).symlink_to(shutil.which(command))
        self.environment = {
            "PATH": str(self.tools),
            "DIAMOND_SHARED_BUILD_CACHE": str(self.root / "share"),
            "CCACHE_DIR": str(self.root / "legacy"),
            "DIAMOND_TEST_CACHE_CALLS": str(self.log),
            "CCACHE_BASEDIR": "/",
            "CCACHE_SLOPPINESS": "system_headers",
            "CCACHE_REMOTE_STORAGE": "https://example.invalid/",
            "CCACHE_NOHASHDIR": "1",
            "CCACHE_HARDLINK": "1",
        }

    def script(self, name, body):
        path = self.tools / name
        path.write_text(body)
        path.chmod(0o755)
        return path

    def compiler(self, target):
        return self.script(target + "-gcc", f"""#!/bin/sh
case "$1" in
    -dumpmachine) printf '%s\\n' {shlex.quote(target)} ;;
    -print-prog-name=cc1) printf '%s\\n' {shlex.quote(str(self.cc1))} ;;
    -print-prog-name=as) printf '%s\\n' {shlex.quote(str(self.assembler))} ;;
    -o) cp "$4" "$2" ;;
    *) exit 12 ;;
esac
""")

    def config(self, arch="arm", compiler=None, environment=None):
        return cache.configure(arch, str(compiler or self.arm), self.environment if environment is None else environment)

    def test_shared_root_precedes_legacy_path_and_architectures_do_not_mix(self):
        options, env, _ = self.config()
        _, env64, _ = self.config("arm64", self.arm64)
        self.assertIn("/share/kernel-ccache/arm-arm-linux-gnueabihf-", env["CCACHE_DIR"])
        self.assertIn("/share/kernel-ccache/arm64-aarch64-linux-gnu-", env64["CCACHE_DIR"])
        self.assertNotEqual(env["CCACHE_DIR"], env64["CCACHE_DIR"])
        self.assertTrue(options[0].startswith("CC="))
        self.assertEqual(options, self.config()[0])
        self.assertFalse((self.root / "legacy").exists())
        variables, mismatch_env, note = self.config("arm", self.arm64)
        self.assertNotIn("ccache", variables[0])
        self.assertNotIn("CCACHE_DIR", mismatch_env)
        self.assertIn("does not match", note)

    def test_hashes_real_driver_frontend_and_assembler_contents(self):
        _, a, _ = self.config()
        for path in (self.arm, self.cc1, self.assembler):
            old = path.stat()
            path.write_bytes(path.read_bytes() + b"\n# revised")
            os.utime(path, ns=(old.st_atime_ns, old.st_mtime_ns))
            _, b, _ = self.config()
            self.assertNotEqual(a["CCACHE_DIR"], b["CCACHE_DIR"])
            a = b

    def test_policy_does_not_inherit_header_path_or_remote_relaxations(self):
        _, env, _ = self.config()
        self.assertEqual(env["CCACHE_COMPILERCHECK"], "content")
        self.assertEqual(env["CCACHE_NODIRECT"], "1")
        self.assertEqual(env["CCACHE_NODEPEND"], "1")
        self.assertEqual(env["CCACHE_HASHDIR"], "1")
        self.assertEqual(env["CCACHE_NOHARDLINK"], "1")
        self.assertEqual(env["CCACHE_CONFIGPATH"], os.devnull)
        for name in ("CCACHE_BASEDIR", "CCACHE_SLOPPINESS", "CCACHE_REMOTE_STORAGE",
                     "CCACHE_NOHASHDIR", "CCACHE_HARDLINK"):
            self.assertNotIn(name, env)

    def test_missing_opt_out_and_untrusted_directories_fall_back(self):
        variables, env, note = self.config(environment={**self.environment, "DIAMOND_KERNEL_CCACHE": "0"})
        self.assertEqual(variables, [f"CC={shlex.quote(str(self.arm))}"])
        self.assertNotIn("CCACHE_DIR", env)
        self.assertIn("disabled", note)
        share = self.root / "share"
        share.mkdir()
        namespace = share / "kernel-ccache"
        namespace.mkdir()
        namespace.chmod(0o777)
        variables, env, note = self.config()
        self.assertEqual(variables, [f"CC={shlex.quote(str(self.arm))}"])
        self.assertNotIn("CCACHE_DIR", env)
        self.assertIn("owner-controlled", note)
        self.cache_exe.unlink()
        variables, env, note = self.config()
        self.assertEqual(variables, [f"CC={shlex.quote(str(self.arm))}"])
        self.assertNotIn("CCACHE_DIR", env)
        self.assertIn("unavailable", note)

    def test_resolving_cross_compiler_skips_debian_masquerade_symlink(self):
        wrappers = self.root / "masquerade"
        wrappers.mkdir()
        (wrappers / self.arm.name).symlink_to(self.cache_exe)
        env = {**self.environment, "PATH": str(wrappers) + os.pathsep + self.environment["PATH"]}
        self.assertEqual(cache.locate_compiler(self.arm.name, env), str(self.arm))
        self.assertEqual(cache.locate_compiler(str(self.arm), env), str(self.arm))

    def test_real_make_entry_point_keeps_same_cache_but_isolates_outputs(self):
        makefile = self.root / "Makefile"
        makefile.write_text('all:\n\t$(CC) -o "$(O)/compiled.o" -c "$(SRC)"\n')
        for board in ("pixi7", "j36"):
            source = self.root / (board + ".c")
            source.write_text(board + "\n")
            out = self.root / board
            out.mkdir()
            result = subprocess.run([sys.executable, str(HELPER), "--arch", "arm", "--compiler", self.arm.name,
                                     "--", "make", "-f", str(makefile), f"O={out}", f"SRC={source}"],
                                    env=self.environment, check=True, text=True, capture_output=True)
            self.assertIn("local cache", result.stderr)
            self.assertEqual((out / "compiled.o").read_text(), board + "\n")
        used = self.log.read_text().splitlines()
        self.assertEqual(len(used), 2)
        self.assertEqual(used[0], used[1])
        self.assertEqual(len(list(Path(used[0]).iterdir())), 0)

    def test_cli_falls_back_without_ccache(self):
        self.cache_exe.unlink()
        source = self.root / "input.c"
        source.write_text("source\n")
        out = self.root / "output.o"
        makefile = self.root / "Makefile"
        makefile.write_text('all:\n\t$(CC) -o "$(OUT)" -c "$(SRC)"\n')
        result = subprocess.run([sys.executable, str(HELPER), "--arch", "arm", "--compiler", self.arm.name,
                                 "--", "make", "-f", str(makefile), f"OUT={out}", f"SRC={source}"],
                                env=self.environment, text=True, capture_output=True, check=True)
        self.assertIn("unavailable", result.stderr)
        self.assertEqual(out.read_text(), "source\n")
        self.assertFalse(self.log.exists())


@unittest.skipUnless(shutil.which("ccache") and shutil.which("gcc") and shutil.which("make"),
                     "requires the real ccache, GCC and GNU Make")
class RealKernelCacheSmoke(unittest.TestCase):
    def test_two_independent_outputs_share_identical_bytes_but_changed_header_misses(self):
        with tempfile.TemporaryDirectory(prefix="diamond actual ccache ") as directory:
            root = Path(directory)
            environment = {**os.environ, "DIAMOND_SHARED_BUILD_CACHE": str(root / "share"),
                           "DIAMOND_KERNEL_CCACHE": "1", "CCACHE_DISABLE": "0"}
            compiler = cache.locate_compiler("gcc", environment)
            variables, clean, note = cache.configure("x86", compiler, environment)
            self.assertIn("CCACHE_DIR", clean, note)
            source = root / "input.c"
            source.write_text('#include "input.h"\nint value(void) { return VALUE; }\n')
            header = root / "input.h"
            header.write_text("#define VALUE 1\n")
            makefile = root / "Makefile"
            makefile.write_text('all:\n\t$(CC) -o "compiled.o" -c "$(SRC)"\n')
            contents = []
            for name in ("first", "reuse", "changed"):
                output = root / name
                output.mkdir()
                if name == "changed":
                    header.write_text("#define VALUE 2\n")
                subprocess.run([sys.executable, str(HELPER), "--arch", "x86", "--compiler", "gcc",
                                "--", "make", "-f", str(makefile), f"SRC={source}"],
                               cwd=output, env=environment, check=True, capture_output=True)
                contents.append((output / "compiled.o").read_bytes())
            self.assertEqual(contents[0], contents[1])
            self.assertNotEqual(contents[0], contents[2])
            stats = dict(line.split("\t", 1) for line in subprocess.check_output(["ccache", "--print-stats"],
                                                                                   env=clean, text=True).splitlines())
            self.assertEqual(int(stats["preprocessed_cache_hit"]), 1)
            self.assertEqual(int(stats["cache_miss"]), 2)


if __name__ == "__main__":
    unittest.main()
