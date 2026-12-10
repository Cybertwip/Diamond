#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Exercise the actual panel C driver with deterministic hardware failures.

The fixture supplies GPIO/regulator/DSI and DRM-core stand-ins; it includes the
complete production driver, not a Python copy of its state machine. No target
is contacted. Captured DCS bytes and compiled DT wiring are covered separately
by test_captured.py; the short command table here tests ordering and failures.
"""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
HEADERS = (
    "linux/backlight.h", "linux/delay.h", "linux/gpio/consumer.h",
    "linux/module.h", "linux/of.h", "linux/regulator/consumer.h",
    "drm/drm_connector.h", "drm/drm_mipi_dsi.h", "drm/drm_modes.h",
    "drm/drm_panel.h", "drm/drm_crtc.h", "drm/drm_vblank.h",
)
DATA = r'''
#define DIAMOND_HX_PANEL_NAME "control-flow fixture"
#define DIAMOND_HX_INIT_DELAY_US 50000
static const struct diamond_hx_command diamond_hx_on[] = {
    { 1, 3, { 0x11 } }, { 1, 4, { 0x29 } },
};
static const struct diamond_hx_command diamond_hx_off[] = {
    { 1, 5, { 0x28 } }, { 1, 6, { 0x10 } },
};
static const struct diamond_hx_reset diamond_hx_reset_sequence[] = {
    { 0, 20 }, { 0, 0 }, { 1, 200 },
};
static const struct drm_display_mode diamond_hx_mode = { 0 };
'''


class PanelPowerDriver(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        compiler = os.environ.get("CC") or shutil.which("cc")
        if not compiler:
            raise unittest.SkipTest("a native C compiler is required")
        cls.temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temporary.cleanup)
        root = Path(cls.temporary.name)
        for name in HEADERS:
            header = root / name
            header.parent.mkdir(parents=True, exist_ok=True)
            header.write_text("/* Declarations are supplied by the fixture. */\n")
        (root / "panel-under-test.c").write_bytes(
            (HERE / "panel-diamond-hx8279a.c").read_bytes())
        (root / "panel-diamond-hx8279a-data.h").write_text(DATA)
        fixture = root / "harness.c"
        fixture.write_bytes((HERE / "tests/panel_power_harness.c").read_bytes())
        cls.executable = root / "harness"
        result = subprocess.run(
            [compiler, "-std=c11", "-Wall", "-Wextra", "-Werror",
             "-Wno-unused-parameter",
             "-I", str(root), str(fixture), "-o", str(cls.executable)],
            text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if result.returncode:
            raise RuntimeError("panel fixture did not compile:\n" + result.stderr)

    def run_case(self, *arguments):
        result = subprocess.run([str(self.executable), *map(str, arguments)],
                                text=True, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE)
        self.assertEqual(result.returncode, 0,
                         f"{arguments}:\n{result.stdout}\n{result.stderr}")

    def test_probe_preserves_levels_and_first_prepare_follows_stock_order(self):
        self.run_case("normal")

    def test_confirmed_boot_panel_is_adopted_without_reset_or_dcs_replay(self):
        self.run_case("live-handoff")

    def test_retained_panel_cannot_release_takeover_guard_without_fresh_frames(self):
        self.run_case("live-no-vblank")
        self.run_case("live-one-vblank")

    def test_inactive_or_unreadable_panel_uses_guarded_cold_start(self):
        for mode in (0, 4, 0x18, 0x3c, 0x5c):
            with self.subTest(mode=mode):
                self.run_case("inactive-handoff", mode)
        self.run_case("handoff-gpio-error")

    def test_cold_start_requires_two_real_frame_boundaries(self):
        self.run_case("cold-enable")
        self.run_case("cold-no-vblank")
        self.run_case("cold-one-vblank")

    def test_failed_backlight_guard_cannot_start_panel_initialization(self):
        self.run_case("backlight-failure")

    def test_probe_failure_never_drives_bootloader_gpios(self):
        for descriptor in range(4):
            with self.subTest(descriptor=descriptor):
                self.run_case("probe-failure", descriptor)

    def test_regulator_enable_failure_does_not_start_gpio_sequence(self):
        self.run_case("regulator-enable-failure")

    def test_each_prepare_gpio_failure_performs_reverse_cleanup(self):
        for transition in range(1, 7):
            with self.subTest(transition=transition):
                self.run_case("prepare-gpio-failure", transition)

    def test_each_dcs_on_failure_performs_reverse_cleanup(self):
        for command in (1, 2):
            with self.subTest(command=command):
                self.run_case("prepare-dcs-failure", command)

    def test_dcs_off_failure_cannot_skip_physical_cleanup(self):
        self.run_case("unprepare-dcs-failure")

    def test_failed_gpio_cleanup_retries_before_next_prepare(self):
        for transition in range(1, 5):
            with self.subTest(transition=transition):
                self.run_case("cleanup-gpio-retry", transition)

    def test_failed_regulator_cleanup_retries_without_unbalanced_references(self):
        self.run_case("cleanup-regulator-retry")

    def test_remove_retries_failed_prepare_cleanup_despite_core_unprepared(self):
        self.run_case("failed-prepare-remove")

    def test_shutdown_preserves_original_error_and_retries_failed_cleanup(self):
        self.run_case("failed-prepare-shutdown")

    def test_teardown_of_only_probed_panel_preserves_bootloader_levels(self):
        self.run_case("probe-only-remove")
        self.run_case("probe-only-shutdown")


if __name__ == "__main__":
    unittest.main()
