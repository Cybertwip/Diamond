#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Run the actual early backlight guard and patched upstream KMS init.

ALCATEL_TEST_KERNEL_SOURCE supplies the resolved kernel C file. Only its
temporary copy is patched. No kernel source or physical device is modified.
"""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from test_drm_dma_domain import block, builder

HERE = Path(__file__).resolve().parent
KMS = "drivers/gpu/drm/msm/disp/mdp5/mdp5_kms.c"
PATCH = "drm-takeover-backlight.patch"


class TakeoverBacklight(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = os.environ.get("ALCATEL_TEST_KERNEL_SOURCE")
        cc = os.environ.get("CC") or shutil.which("cc")
        if not source or not cc:
            raise unittest.SkipTest("set ALCATEL_TEST_KERNEL_SOURCE and provide a C compiler")
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.root = Path(cls.temp.name)
        target = cls.root / KMS
        target.parent.mkdir(parents=True)
        target.write_bytes((Path(source) / KMS).read_bytes())
        before = target.read_bytes()
        builder.install_kernel_patch(cls.root, PATCH, "takeover guard", preflight_only=True)
        assert before == target.read_bytes()
        cls.receipt = builder.install_kernel_patch(cls.root, PATCH, "takeover guard")
        production = block((HERE / "diamond-pixi7-splash.c").read_text(),
                           "int diamond_pixi7_splash_guard(")
        production += block(target.read_text(), "static int mdp5_kms_init(")
        (cls.root / "takeover-production.h").write_text(production)
        cls.executable = cls.root / "takeover-test"
        result = subprocess.run([cc, "-std=c11", "-Wall", "-Wextra", "-Werror",
                                 "-Wno-unused-parameter", "-I", str(cls.root),
                                 str(HERE / "tests/takeover_backlight_harness.c"),
                                 "-o", str(cls.executable)], capture_output=True, text=True)
        if result.returncode:
            raise RuntimeError(result.stderr)

    def run_case(self, name):
        result = subprocess.run([str(self.executable), name], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_guard_runs_before_any_mdp_initialization_or_timing_write(self):
        self.run_case("normal")

    def test_other_board_does_not_touch_backlight_or_change_init(self):
        self.run_case("other-board")

    def test_missing_disabled_unbound_backlight_never_starts_mdp(self):
        for name in ("no-panel", "disabled-panel", "no-phandle", "unbound"):
            with self.subTest(name=name):
                self.run_case(name)

    def test_failed_backlight_guard_leaves_old_stream_untouched(self):
        self.run_case("backlight-error")

    def test_mdp_init_failure_does_not_release_guard(self):
        self.run_case("mdp-error")

    def test_patch_reapplication_is_idempotent_and_owned(self):
        before = (self.root / KMS).read_bytes()
        again = builder.install_kernel_patch(self.root, PATCH, "takeover guard")
        self.assertEqual(again, self.receipt)
        self.assertEqual((self.root / KMS).read_bytes(), before)
        self.assertEqual([item["path"] for item in again["files"]], [KMS])


if __name__ == "__main__":
    unittest.main()
