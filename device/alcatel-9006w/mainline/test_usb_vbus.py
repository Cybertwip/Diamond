#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Resolve controller/PHY VBUS phandles in compiled DTs; no hardware access.

ALCATEL_TEST_DTC selects a native dtc. ALCATEL_TEST_MAINLINE_DTB optionally
selects the actual compiled board DT for the same production validation.
"""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("diamond_usb_vbus_build", HERE / "build.py")
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)


def board_block(source: str, marker: str) -> str:
    start = source.index(marker)
    opening = source.index("{", start)
    depth, end = 1, opening + 1
    while depth:
        depth += (source[end] == "{") - (source[end] == "}")
        end += 1
    return source[start:end] + ";\n"


class USBVBUSDTTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dtc = os.environ.get("ALCATEL_TEST_DTC") or shutil.which("dtc")
        if not cls.dtc:
            raise unittest.SkipTest("set ALCATEL_TEST_DTC or install dtc")

    def compile(self, *, controller_extcon="<&pm8916_usbin>",
                phy_extcon="<&pm8916_usbin>", provider_status="okay",
                pmic_status="okay", controller_status="okay", phy_status="okay",
                provider_compatible="qcom,pm8941-misc", provider_reg="0x1300",
                provider_irq="usb_vbus", pmic_compatible="qcom,pm8916",
                pmic_reg="0 0", dr_mode="peripheral", phys="<&usb_hs_phy>",
                overlay="") -> bytes:
        controller_property = ("extcon = " + controller_extcon + ";") if controller_extcon else ""
        phy_property = ("extcon = " + phy_extcon + ";") if phy_extcon else ""
        # Force a provider phandle even when both consumer references are
        # removed, so the negative case tests missing extcon specifically.
        source = f'''/dts-v1/;
/ {{
    #address-cells = <1>; #size-cells = <1>;
    test-provider = <&pm8916_usbin>;
    test-phy = <&usb_hs_phy>;
    soc@0 {{
        #address-cells = <1>; #size-cells = <1>; ranges;
        pmic@0 {{
            compatible = "{pmic_compatible}", "qcom,spmi-pmic";
            reg = <{pmic_reg}>; status = "{pmic_status}";
            #address-cells = <1>; #size-cells = <0>;
            pm8916_usbin: usb-detect@1300 {{
                compatible = "{provider_compatible}"; reg = <{provider_reg}>;
                interrupt-names = "{provider_irq}"; status = "{provider_status}";
            }};
            unrelated: unrelated@1400 {{ compatible = "test,unrelated"; reg = <0x1400>; }};
        }};
        usb: usb@78d9000 {{
            compatible = "qcom,ci-hdrc"; reg = <0x78d9000 0x200>;
            status = "{controller_status}"; dr_mode = "{dr_mode}";
            phys = {phys}; {controller_property}
            ulpi {{
                usb_hs_phy: phy {{
                    compatible = "qcom,usb-hs-phy-msm8916", "qcom,usb-hs-phy";
                    #phy-cells = <0>; status = "{phy_status}"; {phy_property}
                }};
            }};
        }};
    }};
}};
{overlay}
'''
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dts, dtb = root / "vbus.dts", root / "vbus.dtb"
            dts.write_text(source)
            subprocess.run([self.dtc, "-q", "-I", "dts", "-O", "dtb", "-o", str(dtb), str(dts)],
                           check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            return dtb.read_bytes()

    def test_production_overlay_connects_both_consumers_to_the_enabled_provider(self):
        source = (HERE / "msm8916-alcatel-pixi7.dts").read_text()
        overlay = "".join(board_block(source, marker)
                          for marker in ("&usb {", "&usb_hs_phy {", "&pm8916_usbin {"))
        blob = self.compile(controller_extcon="", phy_extcon="", provider_status="disabled",
                            controller_status="disabled", dr_mode="otg", overlay=overlay)
        report = builder.validate_usb_vbus_dtb(blob)
        self.assertTrue(report["controller_and_phy_share_vbus"])
        self.assertTrue(report["provider_enabled"])
        self.assertEqual(report["provider_reg"], 0x1300)
        self.assertEqual(report["controller_mode"], "peripheral")
        self.assertFalse(report["hardware_enumeration_verified"])

    def test_missing_either_consumer_reference_fails(self):
        for name in ("controller_extcon", "phy_extcon"):
            with self.subTest(consumer=name), self.assertRaisesRegex(ValueError, "phandle: extcon"):
                builder.validate_usb_vbus_dtb(self.compile(**{name: ""}))

    def test_wrong_resolved_or_unresolved_reference_fails(self):
        for name in ("controller_extcon", "phy_extcon"):
            for value in ("<&unrelated>", "<0x123456>"):
                with self.subTest(consumer=name, value=value), self.assertRaisesRegex(ValueError, "same PM8916"):
                    builder.validate_usb_vbus_dtb(self.compile(**{name: value}))

    def test_same_wrong_supplier_for_both_consumers_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "same PM8916"):
            builder.validate_usb_vbus_dtb(self.compile(controller_extcon="<&unrelated>",
                                                       phy_extcon="<&unrelated>"))

    def test_vbus_property_must_be_exactly_one_valid_phandle(self):
        for value in ("<0>", "<0xffffffff>", "<&pm8916_usbin &unrelated>"):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "one valid phandle"):
                builder.validate_usb_vbus_dtb(self.compile(controller_extcon=value))

    def test_disabled_provider_ancestor_or_consumer_is_rejected(self):
        for name in ("provider_status", "pmic_status", "controller_status", "phy_status"):
            with self.subTest(node=name), self.assertRaisesRegex(ValueError, "path is disabled"):
                builder.validate_usb_vbus_dtb(self.compile(**{name: "disabled"}))

    def test_enabled_unrelated_extcon_cannot_replace_the_observed_pmic_input(self):
        with self.assertRaisesRegex(ValueError, "exactly one qcom,pm8941-misc"):
            builder.validate_usb_vbus_dtb(self.compile(provider_compatible="test,extcon"))
        for change in ({"provider_reg": "0x1400"}, {"provider_irq": "usb_id"},
                       {"pmic_compatible": "qcom,other-pmic"}, {"pmic_reg": "1 0"}):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "observed PM8916 USB input"):
                builder.validate_usb_vbus_dtb(self.compile(**change))

    def test_controller_role_and_connected_phy_are_preserved(self):
        with self.assertRaisesRegex(ValueError, "retain peripheral mode"):
            builder.validate_usb_vbus_dtb(self.compile(dr_mode="otg"))
        with self.assertRaisesRegex(ValueError, "reference its MSM8916 ULPI PHY"):
            builder.validate_usb_vbus_dtb(self.compile(phys="<&unrelated>"))

    @unittest.skipUnless(os.environ.get("ALCATEL_TEST_MAINLINE_DTB"),
                         "set ALCATEL_TEST_MAINLINE_DTB for the actual compiled board")
    def test_actual_compiled_board_vbus_connections(self):
        report = builder.validate_usb_vbus_dtb(Path(os.environ["ALCATEL_TEST_MAINLINE_DTB"]).read_bytes())
        self.assertTrue(report["controller_and_phy_share_vbus"])
        self.assertTrue(report["provider_enabled"])
        self.assertEqual(report["provider_compatible"], "qcom,pm8941-misc")


if __name__ == "__main__":
    unittest.main()
