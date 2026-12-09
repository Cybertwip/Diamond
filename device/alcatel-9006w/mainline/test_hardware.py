# SPDX-License-Identifier: GPL-2.0-only
"""Measured board wiring and regression rejection for actual compiled DT."""
from copy import deepcopy
import os
from pathlib import Path
import struct
import unittest

from captured import parse_fdt, stock_tree
from hardware import BATTERY, VADC, SOUND, PON, capture_hardware, validate_hardware_dtb


def cells(*values):
    return struct.pack(">" + "I" * len(values), *values)


@unittest.skipUnless(os.environ.get("ALCATEL_TEST_STOCK_BOOT"), "set ALCATEL_TEST_STOCK_BOOT for captured hardware")
class CapturedHardware(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.entries = stock_tree(Path(os.environ["ALCATEL_TEST_STOCK_BOOT"]).read_bytes())[2]

    def test_battery_profiles_are_preserved_without_selecting_a_cell(self):
        report = capture_hardware(self.entries)
        self.assertIsNone(report["battery"]["selected_profile"])
        self.assertFalse(report["battery"]["capacity_estimated"])
        self.assertFalse(report["battery"]["writes_charging_registers"])
        self.assertEqual(sorted(p["id_kohm"] for p in report["battery"]["profiles"]), [[21], [75], [100], [200]])

    def test_battery_divider_cannot_be_guessed(self):
        entries = deepcopy(self.entries)
        for entry in entries:
            entry["nodes"][BATTERY]["qcom,rpull-up-kohm"] = cells(47)
        with self.assertRaisesRegex(ValueError, "divider differs"):
            capture_hardware(entries)

    def test_disagreeing_soc_entries_are_rejected(self):
        entries = deepcopy(self.entries)
        entries[-1]["nodes"][VADC + "/chan@31"]["qcom,hw-settle-time"] = cells(0)
        with self.assertRaisesRegex(ValueError, "entries disagree"):
            capture_hardware(entries)

    def test_unrelated_board_audio_is_rejected(self):
        entries = deepcopy(self.entries)
        for entry in entries:
            entry["nodes"][SOUND]["qcom,msm-ext-pa"] = b"quaternary\0"
        with self.assertRaisesRegex(ValueError, "primary MI2S"):
            capture_hardware(entries)

    def test_hardware_long_hold_policy_is_preserved(self):
        report = capture_hardware(self.entries)
        self.assertEqual(report["poweroff"]["hardware_long_hold"],
                         {"s1_ms": 10256, "s2_ms": 2000, "s2_reset_type": 7})
        entries = deepcopy(self.entries)
        for entry in entries:
            entry["nodes"][PON + "/qcom,pon_1"]["qcom,s2-type"] = cells(4)
        with self.assertRaisesRegex(ValueError, "power-key policy"):
            capture_hardware(entries)


@unittest.skipUnless(os.environ.get("ALCATEL_TEST_MAINLINE_DTB"), "set ALCATEL_TEST_MAINLINE_DTB for compiled DT")
class CompiledHardware(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.nodes = parse_fdt(Path(os.environ["ALCATEL_TEST_MAINLINE_DTB"]).read_bytes())

    def validate(self, nodes):
        return validate_hardware_dtb(b"fixture parsed from the actual DTB", lambda _: nodes)

    def compatible(self, nodes, name):
        return next((path, p) for path, p in nodes.items() if name.encode() in p.get("compatible", b"").split(b"\0"))

    def test_actual_dtb_passes(self):
        self.assertTrue(self.validate(self.nodes)["validated"])

    def test_duplicate_wcnss_carveout_is_rejected(self):
        nodes = deepcopy(self.nodes)
        nodes["/reserved-memory/duplicate@8bd00000"] = {"reg": cells(0, 0x8bd00000, 0, 0x600000)}
        with self.assertRaisesRegex(ValueError, "more than once"):
            self.validate(nodes)

    def test_enabled_charging_policy_is_rejected(self):
        nodes = deepcopy(self.nodes)
        _, charger = self.compatible(nodes, "qcom,pm8916-lbc")
        charger["status"] = b"okay\0"
        with self.assertRaisesRegex(ValueError, "policy was enabled"):
            self.validate(nodes)

    def test_wrong_adc_settling_units_are_rejected(self):
        nodes = deepcopy(self.nodes)
        adc, _ = self.compatible(nodes, "qcom,spmi-vadc")
        nodes[adc + "/channel@31"]["qcom,hw-settle-time"] = cells(2)
        with self.assertRaisesRegex(ValueError, "scaling/calibration"):
            self.validate(nodes)

    def test_missing_modem_board_calibration_path_is_rejected(self):
        nodes = deepcopy(self.nodes)
        _, ctrl = self.compatible(nodes, "qcom,wcnss")
        del ctrl["firmware-name"]
        with self.assertRaisesRegex(ValueError, "NV path"):
            self.validate(nodes)

    def test_wrong_orientation_is_rejected(self):
        nodes = deepcopy(self.nodes)
        _, imu = self.compatible(nodes, "invensense,mpu6050")
        imu["mount-matrix"] = b"1\0" * 9
        with self.assertRaisesRegex(ValueError, "mounting matrix"):
            self.validate(nodes)

    def test_media_dsp_and_direct_cpu_cannot_both_own_lpass(self):
        nodes = deepcopy(self.nodes)
        _, prop = self.compatible(nodes, "qcom,apq8016-lpass-cpu")
        prop["status"] = b"okay\0"
        with self.assertRaisesRegex(ValueError, "QDSP6 must own"):
            self.validate(nodes)

    def test_a_prng_cannot_be_relabelled_as_a_trng(self):
        nodes = deepcopy(self.nodes)
        _, prop = self.compatible(nodes, "qcom,prng")
        prop["compatible"] = b"qcom,trng\0"
        with self.assertRaisesRegex(ValueError, "relabeled"):
            self.validate(nodes)

    def test_unverified_microphone_voltage_is_rejected(self):
        nodes = deepcopy(self.nodes)
        _, prop = self.compatible(nodes, "qcom,pm8916-wcd-analog-codec")
        prop["qcom,micbias-lvl"] = cells(2800)
        with self.assertRaisesRegex(ValueError, "micbias wiring"):
            self.validate(nodes)


if __name__ == "__main__":
    unittest.main()
