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
MDSS = "drivers/gpu/drm/msm/msm_mdss.c"
BINDING = "Documentation/devicetree/bindings/display/msm/qcom,mdss.yaml"
SOURCES = (KMS, MDSS, BINDING)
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
        cls.kernel = Path(source)
        cls.cc = cc
        cls.original = {name: subprocess.check_output(
            ["git", "-C", source, "show", "HEAD:" + name], text=True) for name in SOURCES}
        for name, data in cls.original.items():
            target = cls.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(data)
        legacy = cls.root / "legacy"
        for name, data in cls.original.items():
            target = legacy / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(data)
        subprocess.run(["git", "-C", str(legacy), "apply",
                        str(HERE / "tests/fixtures/drm-takeover-backlight-r22.3.1.patch")], check=True)
        cls.legacy = {name: (legacy / name).read_text() for name in SOURCES}
        cls.legacy_executable = cls.compile_fixture("legacy-test", cls.legacy)
        before = {name: (cls.root / name).read_bytes() for name in SOURCES}
        builder.install_kernel_patch(cls.root, PATCH, "takeover guard", preflight_only=True)
        assert before == {name: (cls.root / name).read_bytes() for name in SOURCES}
        cls.receipt = builder.install_kernel_patch(cls.root, PATCH, "takeover guard")
        cls.patched = {name: (cls.root / name).read_text() for name in SOURCES}
        cls.executable = cls.compile_fixture("fixed-test", cls.patched)

    @classmethod
    def compile_fixture(cls, name, files):
        directory = cls.root / name
        directory.mkdir()
        production = block((HERE / "diamond-pixi7-splash.c").read_text(),
                           "int diamond_pixi7_splash_guard(")
        production += block(files[KMS], "static int mdp5_kms_init(")
        production += block(files[MDSS], "static int mdss_probe(")
        (directory / "takeover-production.h").write_text(production)
        executable = directory / "check"
        result = subprocess.run([cls.cc, "-std=c11", "-Wall", "-Wextra", "-Werror",
                                 "-Wno-unused-parameter", "-I", str(directory),
                                 str(HERE / "tests/takeover_backlight_harness.c"),
                                 "-o", str(executable)], capture_output=True, text=True)
        if result.returncode:
            raise RuntimeError(result.stderr)
        return executable

    def run_case(self, name, executable=None):
        result = subprocess.run([str(executable or self.executable), name], capture_output=True, text=True)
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
        self.assertEqual({item["path"] for item in again["files"]}, set(SOURCES))

    def test_r22_3_1_enters_mdss_reset_and_child_dma_while_still_lit(self):
        self.run_case("mdss-legacy", self.legacy_executable)

    def test_mdss_guard_precedes_reset_child_population_and_automatic_dma(self):
        self.run_case("mdss-normal")

    def test_mdss_errors_preserve_old_stream_before_reset_and_hold_guard_after_reset(self):
        for name in ("no-panel", "disabled-panel", "no-phandle", "unbound", "no-supplier",
                     "wrong-supplier", "backlight-error", "init-error", "populate-error", "retry"):
            with self.subTest(name=name):
                self.run_case("mdss-" + name)

    def test_mdss_guard_does_not_change_other_board_or_device(self):
        self.run_case("mdss-other-board")
        self.run_case("other-device")

    def test_exact_upstream_supplier_check_precedes_pm_and_child_dma_setup(self):
        # These are upstream call-order prerequisites of the driver-local fix.
        # If a moving kernel changes them, require review instead of assuming
        # that a later probe callback can still guard its child DMA setup.
        dd = block((self.kernel / "drivers/base/dd.c").read_text(), "static int really_probe(")
        self.assertLess(dd.index("device_links_check_suppliers(dev)"), dd.index("dev->bus->dma_configure(dev)"))
        self.assertLess(dd.index("device_links_check_suppliers(dev)"), dd.index("call_driver_probe(dev, drv)"))
        platform = block((self.kernel / "drivers/base/platform.c").read_text(), "static int platform_probe(")
        self.assertLess(platform.index("dev_pm_domain_attach(_dev, true)"), platform.index("drv->probe(dev)"))
        properties = (self.kernel / "drivers/of/property.c").read_text()
        self.assertIn('DEFINE_SIMPLE_PROP(backlight, "backlight", NULL)', properties)
        self.assertIn(".parse_prop = parse_backlight", properties)
        core = (self.kernel / "drivers/base/core.c").read_text()
        self.assertIn("static u32 fw_devlink_flags = FW_DEVLINK_FLAGS_RPM;", core)
        of_platform = (self.kernel / "drivers/of/platform.c").read_text()
        default_matches = of_platform.split("of_default_bus_match_table[] =", 1)[1].split("};", 1)[0]
        self.assertNotIn('"qcom,mdss"', default_matches)

    def test_recognized_r22_3_1_migration_matches_clean_and_repeats(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, data in self.legacy.items():
                target = root / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(data)
            before = {name: (root / name).read_text() for name in SOURCES}
            builder.install_kernel_patch(root, PATCH, "takeover guard", preflight_only=True)
            self.assertEqual(before, {name: (root / name).read_text() for name in SOURCES})
            builder.install_kernel_patch(root, PATCH, "takeover guard")
            self.assertEqual(self.patched, {name: (root / name).read_text() for name in SOURCES})
            builder.install_kernel_patch(root, PATCH, "takeover guard")
            self.assertEqual(self.patched, {name: (root / name).read_text() for name in SOURCES})


if __name__ == "__main__":
    unittest.main()
