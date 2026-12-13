# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Opt-in execution checks for a source-built ARM64 Box64 with Box32."""
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import unittest


@unittest.skipUnless(os.environ.get("DIAMOND_TEST_BOX64"), "requires a runnable ARM64 Box64")
class Box64ExecutionTests(unittest.TestCase):
    def test_exit_stops_both_guest_widths(self):
        runner = shlex.split(os.environ["DIAMOND_TEST_BOX64"])
        # No guest libc or multilib toolchain required. The interpreter must
        # return the exit status without fetching an instruction after exit.
        programs = (
            (32, "elf_i386", "mov $37, %ebx\nmov $1, %eax\nint $0x80"),
            (64, "elf_x86_64", "mov $37, %edi\nmov $60, %eax\nsyscall"),
        )
        with tempfile.TemporaryDirectory() as tmp:
            for bits, machine, program in programs:
                obj, guest = Path(tmp) / "exit.o", Path(tmp) / machine
                subprocess.run(["x86_64-linux-gnu-as", f"--{bits}", "-o", obj],
                               input=f".text\n.globl _start\n_start:\n{program}\n", text=True, check=True)
                subprocess.run(["x86_64-linux-gnu-ld", "-m", machine, "-o", guest, obj], check=True)
                for mode in ("0", "1"):
                    with self.subTest(bits=bits, dynarec=mode):
                        env = dict(os.environ, HOME=tmp, BOX64_NORCFILES="1", BOX64_DYNACACHE="0",
                                   BOX64_DYNAREC=mode)
                        result = subprocess.run([*runner, guest], env=env, capture_output=True, timeout=30)
                        self.assertEqual(result.returncode, 37, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
