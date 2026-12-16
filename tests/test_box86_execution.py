# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Run Wine's ARMhf Box86 libc calls without a full Wine installation."""
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import unittest


@unittest.skipUnless(os.environ.get("DIAMOND_TEST_BOX86"), "requires a runnable ARMhf Box86")
class Box86ExecutionTests(unittest.TestCase):
    def test_wine_address_range_and_registry_values(self):
        # Link against the names exported by trixie's i386 libc. Only Box86's
        # native libc wrapper will be present when the tiny guest runs.
        stubs = """
        int __isoc23_sscanf(void) { return -1; }
        unsigned long __isoc23_strtoul(void) { return 0; }
        """
        program = r"""
        extern int __isoc23_sscanf(const char *, const char *, ...);
        extern unsigned long __isoc23_strtoul(const char *, char **, int);

        void _start(void) {
            unsigned long first = 0, last = 0;
            char *end = 0;
            int count = __isoc23_sscanf("000400000-000800000", "%lx-%lx", &first, &last);
            int result = 1;
            if (count == 2 && first == 0x400000 && last == 0x800000) {
                unsigned long dword = __isoc23_strtoul("f000001a;", &end, 16);
                result = (dword == 0xf000001aUL && end && *end == ';') ? 37 : 2;
            }
            __asm__ volatile ("int $0x80" : : "a" (1), "b" (result));
        }
        """
        self.run_guest("wine-calls", stubs, program)

    def test_wine_anonymous_maps_leave_room_for_fixed_address_programs(self):
        # Box86 recognizes Wine by the loader's basename. Emulate an ordinary
        # startup allocation followed by a 27.25 MiB fixed guest arena. Never
        # use MAP_FIXED here: replacing an existing mapping hides the conflict.
        stubs = "void *mmap(void) { return (void *)-1; } int munmap(void) { return -1; }"
        program = r"""
        extern void *mmap(void *, unsigned long, int, int, int, int);
        extern int munmap(void *, unsigned long);
        void _start(void) {
            /* Some ARM test runners already have a stack at 1 GiB. Find
               the first available arena at or above it before testing. */
            unsigned long size = 0x01b40000;
            void *base = mmap((void *)0x40000000, size, 3, 0x22, -1, 0);
            int available = base != (void *)-1 && munmap(base, size) == 0;
            void *temp = mmap(0, 0x10000, 3, 0x22, -1, 0);
            void *arena = mmap(base, size, 3, 0x22, -1, 0);
            int result = available && temp != (void *)-1 && arena == base ? 37 : 1;
            __asm__ volatile ("int $0x80" : : "a" (1), "b" (result));
        }
        """
        self.run_guest("wine", stubs, program)

    def run_guest(self, name, stubs, program):
        runner = shlex.split(os.environ["DIAMOND_TEST_BOX86"])
        cc = ["x86_64-linux-gnu-gcc", "-m32", "-nostdlib", "-fno-stack-protector"]
        with tempfile.TemporaryDirectory() as tmp:
            lib, exe = Path(tmp) / "libc.so.6", Path(tmp) / name
            subprocess.run([*cc, "-shared", "-Wl,-soname,libc.so.6", "-o", lib, "-x", "c", "-"],
                           input=stubs, text=True, check=True)
            subprocess.run([*cc, "-fno-pie", "-no-pie", "-o", exe, "-x", "c", "-", "-x", "none", lib],
                           input=program, text=True, check=True)
            lib.unlink()
            for mode in ("0", "1"):
                with self.subTest(dynarec=mode):
                    env = dict(os.environ, HOME=tmp, BOX86_NORCFILES="1", BOX86_DYNAREC=mode)
                    result = subprocess.run([*runner, exe], env=env, capture_output=True, timeout=30)
                    self.assertEqual(result.returncode, 37, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
