#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Exercise production handoff checks with an actually compiled board DT.

ALCATEL_TEST_HANDOFF_DTB points to a separately compiled current board DTB.
Negative cases mutate that parsed tree; no hardware or shared kernel changes.
"""
from copy import deepcopy
import os
from pathlib import Path
import struct
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from captured import parse_fdt
from display_handoff import validate_display_handoff_cmdline, validate_display_handoff_dtb


def cell(*values):
    return struct.pack(">" + "I" * len(values), *values)


class HandoffCommandLine(unittest.TestCase):
    def test_default_needs_no_extra_argument(self):
        report = validate_display_handoff_cmdline("quiet console=tty0")
        self.assertEqual(report["fw_devlink"], "rpm")
        self.assertFalse(report["explicit"])

    def test_managed_modes_quotes_and_last_value_match_kernel_behavior(self):
        for source, expected in (("fw_devlink=on", "on"), ("fw_devlink=rpm", "rpm"),
                                 ('fw_devlink="on"', "on"), ('"fw_devlink=rpm"', "rpm"),
                                 ("fw-devlink=on", "on"),
                                 ("fw_devlink=off fw_devlink=on", "on"),
                                 ("fw_devlink=permissive fw_devlink=rpm", "rpm")):
            with self.subTest(source=source):
                result = validate_display_handoff_cmdline(source)
                self.assertEqual(result["fw_devlink"], expected)
                self.assertTrue(result["explicit"])

    def test_unmanaged_modes_fail_including_kernel_whitespace_and_quotes(self):
        for source in ("fw_devlink=off", "fw_devlink=permissive", 'fw_devlink="off"',
                       '"fw-devlink=off"', "quiet\tfw_devlink=off", "quiet\nfw_devlink=off",
                       "fw_devlink=on fw_devlink=off", "fw_devlink=rpm\vfw_devlink=permissive"):
            with self.subTest(source=source), self.assertRaisesRegex(ValueError, "supplier ordering"):
                validate_display_handoff_cmdline(source)

    def test_init_arguments_and_other_names_cannot_change_kernel_mode(self):
        for source in ("-- fw_devlink=off", "fw_devlink=on -- fw_devlink=off",
                       "other_fw_devlink=off", "fw_devlink.strict=0", "'fw_devlink=off'",
                       'note="value fw_devlink=off"'):
            with self.subTest(source=source):
                self.assertTrue(validate_display_handoff_cmdline(source)["validated"])

    def test_invalid_explicit_modes_or_ambiguous_syntax_are_reported(self):
        for source in ("fw_devlink", "fw_devlink=", "fw_devlink=unknown", "fw_devlink='off'",
                       'fw_devlink="off', "quiet\0fw_devlink=off"):
            with self.subTest(source=source), self.assertRaises(ValueError):
                validate_display_handoff_cmdline(source)


@unittest.skipUnless(os.environ.get("ALCATEL_TEST_HANDOFF_DTB"), "set ALCATEL_TEST_HANDOFF_DTB")
class HandoffDeviceTree(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.blob = Path(os.environ["ALCATEL_TEST_HANDOFF_DTB"]).read_bytes()
        cls.original = parse_fdt(cls.blob)
        cls.report = validate_display_handoff_dtb(cls.blob, parse_fdt)

    def setUp(self):
        self.nodes = deepcopy(self.original)
        self.mdss = self.nodes[self.report["mdss"]]
        self.backlight = self.nodes[self.report["backlight"]]

    def validate(self):
        return validate_display_handoff_dtb(self.blob, lambda _: self.nodes)

    def test_current_compiled_board_has_an_independent_bound_backlight_supplier(self):
        report = self.validate()
        self.assertTrue(report["validated"])
        self.assertGreater(len(report["supplier_nodes_checked"]), 4)
        self.assertNotIn(report["mdss"], report["supplier_nodes_checked"])
        self.assertFalse(report["hardware_flash_tested"])

    def test_missing_or_different_mdss_backlight_supplier_fails(self):
        for value in (None, cell(0), cell(0x7fffffff)):
            with self.subTest(value=value):
                self.mdss.pop("backlight", None)
                if value is not None:
                    self.mdss["backlight"] = value
                with self.assertRaisesRegex(ValueError, "backlight"):
                    self.validate()
        self.nodes["/different-backlight"] = {"phandle": cell(0x7fffffff)}
        with self.assertRaisesRegex(ValueError, "same backlight"):
            self.validate()

    def test_automatic_child_population_or_parent_iommu_invalidates_early_order(self):
        for prop, value in (("compatible", b"qcom,mdss\0simple-bus\0"),
                            ("iommus", cell(1, 0)), ("reg", cell(0x1a00000, 0x2000))):
            with self.subTest(prop=prop):
                old = self.mdss.get(prop)
                self.mdss[prop] = value
                with self.assertRaisesRegex(ValueError, "driver-populated"):
                    self.validate()
                if old is None:
                    self.mdss.pop(prop)
                else:
                    self.mdss[prop] = old

    def test_display_descendant_in_backlight_supplier_chain_is_rejected(self):
        for path in (self.report["mdss"], self.report["mdp"], self.report["panel"]):
            with self.subTest(path=path):
                self.nodes = deepcopy(self.original)
                self.nodes[path]["phandle"] = cell(0x7fffffff)
                self.nodes[self.report["backlight"]]["power-supply"] = cell(0x7fffffff)
                with self.assertRaisesRegex(ValueError, "dependency reaches"):
                    self.validate()

    def test_disabled_backlight_or_ancestor_cannot_pass(self):
        for path in (self.report["backlight"], "/soc@0", self.report["mdss"]):
            with self.subTest(path=path):
                self.nodes = deepcopy(self.original)
                self.nodes[path]["status"] = b"disabled\0"
                with self.assertRaisesRegex(ValueError, "disabled"):
                    self.validate()

    def test_malformed_or_unresolved_supplier_specifiers_are_rejected(self):
        for value in (b"\x01", cell(0x7fffffff), self.backlight["pwms"][:-4]):
            with self.subTest(value=value):
                self.backlight["pwms"] = value
                with self.assertRaises(ValueError):
                    self.validate()

    def test_other_board_cannot_reuse_the_guard_contract(self):
        self.nodes["/"]["compatible"] = b"other,board\0qcom,msm8916\0"
        with self.assertRaisesRegex(ValueError, "exact Alcatel"):
            self.validate()

    def test_mdp_moved_outside_mdss_cannot_pass(self):
        self.nodes["/mdp"] = self.nodes.pop(self.report["mdp"])
        with self.assertRaisesRegex(ValueError, "MDP must be created"):
            self.validate()


if __name__ == "__main__":
    unittest.main()
