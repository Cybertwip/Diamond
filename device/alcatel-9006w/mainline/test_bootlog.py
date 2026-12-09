#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Offline checks for the kernel-owned BOOT-tail console. No device I/O."""
from __future__ import annotations

import importlib.util
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("diamond_bootlog_build", HERE / "build.py")
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)


class BootLogKernelTests(unittest.TestCase):
    def test_compiled_production_identity_accepts_extended_mmc_partition(self):
        """Execute the actual driver gates against Linux block-device fixtures."""
        compiler = shutil.which("cc")
        if not compiler:
            self.skipTest("native C compiler required")
        source = (HERE / "diamond-bootlog.c").read_text()
        functions = source[source.index("static bool diamond_bootlog_is_emmc("):
                           source.index("static int diamond_bootlog_attach(")]
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            (directory / "bootlog-identity-production.h").write_text(functions)
            executable = directory / "bootlog-identity-check"
            subprocess.run([compiler, "-std=c11", "-D_POSIX_C_SOURCE=200809L", "-O2",
                            "-Wall", "-Wextra", "-Werror", "-I", str(directory),
                            str(HERE / "tests/bootlog_identity_harness.c"),
                            "-o", str(executable)], check=True)
            result = subprocess.run([str(executable)], check=True, capture_output=True, text=True)
            self.assertIn("extended and legacy MMC BOOT accepted; 17 identity mismatches rejected", result.stdout)

    def test_compiled_production_validation_helpers(self):
        compiler = shutil.which("cc")
        if not compiler:
            self.skipTest("native C compiler required")
        with tempfile.TemporaryDirectory() as directory:
            executable = Path(directory) / "bootlog-check"
            subprocess.run([compiler, "-std=c11", "-D_POSIX_C_SOURCE=200809L", "-O2",
                            "-Wall", "-Wextra", "-Werror", "-I", str(HERE),
                            str(HERE / "tests/bootlog_validation_harness.c"), "-o", str(executable)], check=True)
            result = subprocess.run([str(executable)], check=True, capture_output=True, text=True)
            self.assertIn("1024 tail boundaries passed", result.stdout)

    def test_bootlog_requires_console_only_upstream_frontend(self):
        options = builder.settings((HERE / "pixi7.config").read_text())
        for name in ("PSTORE", "PSTORE_CONSOLE", "PSTORE_ZONE", "DIAMOND_BOOTLOG", "PRINTK_TIME"):
            self.assertEqual(options.get("CONFIG_" + name), "y")
        for name in ("PSTORE_BLK", "PSTORE_PMSG", "PSTORE_FTRACE", "PSTORE_RAM"):
            self.assertEqual(options.get("CONFIG_" + name), "n")

    def test_early_pstore_patch_keeps_other_profiles_late(self):
        patch = (HERE / "pstore-init-early.patch").read_text()
        self.assertIn("+#ifdef CONFIG_DIAMOND_BOOTLOG", patch)
        self.assertIn("+fs_initcall(pstore_init);\n+#else\n late_initcall(pstore_init);\n+#endif", patch)
        self.assertIn("fs_initcall_sync(diamond_bootlog_init)", (HERE / "diamond-bootlog.c").read_text())

    def test_kernel_writes_have_no_unbounded_path_or_panic_handler(self):
        source = (HERE / "diamond-bootlog.c").read_text()
        self.assertNotIn("module_param", source)
        self.assertNotIn(".panic_write =", source)
        self.assertEqual(source.count("kernel_write("), 1)
        write = source.split("static ssize_t diamond_bootlog_write(", 1)[1].split("static struct pstore_zone_info", 1)[0]
        self.assertLess(write.index("diamond_bootlog_bounds"), write.index("kernel_write("))
        self.assertLess(write.index("diamond_bootlog_can_io"), write.index("kernel_write("))
        self.assertIn("pos = DIAMOND_BOOTLOG_TAIL_OFFSET + offset", write)
        self.assertIn("BLK_OPEN_RESTRICT_WRITES", source)
        self.assertIn("file->f_iocb_flags = iocb_flags(file)", source)
        self.assertLess(source.index("file->f_iocb_flags = iocb_flags(file)"),
                        source.index("boot_file = file"))
        init = source.split("static int __init diamond_bootlog_init", 1)[1]
        self.assertNotIn("diamond_bootlog_attach()", init)
        self.assertIn("schedule_delayed_work(&bootlog_work, 0)", init)


if __name__ == "__main__":
    unittest.main()
