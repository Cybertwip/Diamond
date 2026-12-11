# SPDX-License-Identifier: GPL-2.0-only
"""Measured board wiring and regression rejection for actual compiled DT."""
from copy import deepcopy
import os
import re
from pathlib import Path
import struct
import unittest

from captured import parse_fdt, stock_tree
from hardware import BATTERY, PMIC, VADC, SOUND, PON, KIONIX, capture_hardware, validate_hardware_dtb, validate_media_audio_routes


def cells(*values):
    return struct.pack(">" + "I" * len(values), *values)


class MediaAudioRoutes(unittest.TestCase):
    def setUp(self):
        text = Path(__file__).with_name("msm8916-alcatel-pixi7.dts").read_text()
        block = text.split("audio-routing =", 1)[1].split(";", 1)[0]
        self.names = re.findall(r'"([^"]+)"', block)

    def encoded(self, names):
        return b"\0".join(n.encode("ascii") for n in names) + b"\0"

    def test_production_routes(self):
        validate_media_audio_routes(self.encoded(self.names))

    def test_all_legacy_bias_sink_directions_are_rejected(self):
        for i in range(0, len(self.names), 2):
            if self.names[i + 1].startswith("MIC BIAS "):
                names = self.names.copy()
                names[i:i+2] = names[i:i+2][::-1]
                with self.subTest(mic=self.names[i]), self.assertRaisesRegex(ValueError, "bias supply"):
                    validate_media_audio_routes(self.encoded(names))

    def test_missing_signal_route_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "routes differ"):
            validate_media_audio_routes(self.encoded(self.names[:-2]))

    def test_missing_bias_route_is_rejected(self):
        i = self.names.index("Handset Mic")
        with self.assertRaisesRegex(ValueError, "routes differ"):
            validate_media_audio_routes(self.encoded(self.names[:i] + self.names[i+2:]))


@unittest.skipUnless(os.environ.get("ALCATEL_TEST_STOCK_BOOT"), "set ALCATEL_TEST_STOCK_BOOT for captured hardware")
class CapturedHardware(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.entries = stock_tree(Path(os.environ["ALCATEL_TEST_STOCK_BOOT"]).read_bytes())[2]

    def test_battery_profiles_are_preserved_without_selecting_a_cell(self):
        report = capture_hardware(self.entries)
        self.assertIsNone(report["battery"]["selected_profile"])
        self.assertFalse(report["battery"]["capacity_estimated"])
        self.assertTrue(report["battery"]["writes_charging_registers"])
        self.assertEqual(report["battery"]["eligible_charging_profile"], "tcp032b2_3240mah")
        self.assertFalse(report["battery"]["native_policy"]["physical_charging_verified"])
        self.assertFalse(report["battery"]["native_policy"]["usb_input_current_measured_or_proven"])
        self.assertEqual(sorted(p["id_kohm"] for p in report["battery"]["profiles"]), [[21], [75], [100], [200]])

    def test_battery_divider_cannot_be_guessed(self):
        entries = deepcopy(self.entries)
        for entry in entries:
            entry["nodes"][BATTERY]["qcom,rpull-up-kohm"] = cells(47)
        with self.assertRaisesRegex(ValueError, "divider differs"):
            capture_hardware(entries)

    def test_stock_thermistor_scale_calibration_and_settling_are_required(self):
        for key, value in (("qcom,scale-function", cells(0)),
                           ("qcom,calibration-type", b"absolute\0"),
                           ("qcom,hw-settle-time", cells(0)),
                           ("qcom,pre-div-channel-scaling", cells(1))):
            with self.subTest(property=key):
                entries = deepcopy(self.entries)
                for entry in entries:
                    entry["nodes"][VADC + "/chan@30"][key] = value
                with self.assertRaisesRegex(ValueError, "ADC channel differs"):
                    capture_hardware(entries)

    def test_all_captured_charger_limits_and_thermal_protections_are_required(self):
        limits = capture_hardware(self.entries)["battery"]["stock_charger_limits"]
        for key, value in limits.items():
            with self.subTest(property=key):
                entries = deepcopy(self.entries)
                for entry in entries:
                    entry["nodes"][PMIC + "/qcom,charger"][key] = cells(value + 1)
                with self.assertRaisesRegex(ValueError, "charger safety/thermal policy"):
                    capture_hardware(entries)
        for key in ("qcom,btc-disabled", "qcom,charging-disabled", "qcom,float-charge",
                    "qcom,use-external-charger"):
            with self.subTest(property=key):
                entries = deepcopy(self.entries)
                for entry in entries:
                    entry["nodes"][PMIC + "/qcom,charger"][key] = b""
                with self.assertRaisesRegex(ValueError, "charger safety/thermal policy"):
                    capture_hardware(entries)

    def test_fitted_cell_id_and_voltage_boundaries_cannot_be_guessed(self):
        for key, value in (("qcom,batt-id-kohm", 75), ("qcom,fcc-mah", 4600),
                           ("qcom,max-voltage-uv", 4350000), ("qcom,v-cutoff-uv", 3000000),
                           ("qcom,chg-term-ua", 250000)):
            with self.subTest(property=key):
                entries = deepcopy(self.entries)
                for entry in entries:
                    entry["nodes"][BATTERY + "/qcom,scud-4v2-3240mAh-data"][key] = cells(value)
                with self.assertRaisesRegex(ValueError, "TCP032B2 charging profile differs"):
                    capture_hardware(entries)

    def test_kionix_candidate_and_its_stock_axis_mapping_are_preserved(self):
        report = capture_hardware(self.entries)["orientation"]["alternative"]
        self.assertEqual(report["compatible"], "kionix,kxtj21009")
        self.assertEqual(report["stock_compatible"], "kionix,kxtj9")
        self.assertEqual(report["supported_who_am_i"], [9])
        self.assertEqual(report["i2c_address"], 0x0e)
        self.assertEqual(report["accelerometer_mount_matrix"], [0, 1, 0, 1, 0, 0, 0, 0, -1])
        entries = deepcopy(self.entries)
        for entry in entries:
            entry["nodes"][KIONIX]["kionix,axis-map-x"] = cells(0)
        with self.assertRaisesRegex(ValueError, "Kionix wiring/orientation"):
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

    def test_enabled_generic_charging_policy_is_rejected(self):
        nodes = deepcopy(self.nodes)
        _, charger = self.compatible(nodes, "qcom,pm8916-lbc")
        charger["status"] = b"okay\0"
        with self.assertRaisesRegex(ValueError, "policy was enabled"):
            self.validate(nodes)

    def test_wrong_or_missing_captured_charging_profile_is_rejected(self):
        for profile in (None, b"palladium_1500mah\0"):
            nodes = deepcopy(self.nodes)
            _, monitor = self.compatible(nodes, "alcatel,9006w-pm8916-power-monitor")
            if profile is None:
                del monitor["alcatel,charging-profile"]
            else:
                monitor["alcatel,charging-profile"] = profile
            with self.assertRaisesRegex(ValueError, "compiled charging profile"):
                self.validate(nodes)

    def test_missing_thermistor_or_its_reference_is_rejected(self):
        for mutation in ("channel", "reference", "name", "calibration"):
            nodes = deepcopy(self.nodes)
            adc, _ = self.compatible(nodes, "qcom,spmi-vadc")
            _, monitor = self.compatible(nodes, "alcatel,9006w-pm8916-power-monitor")
            if mutation == "channel":
                del nodes[adc + "/channel@30"]
            elif mutation == "reference":
                monitor["io-channels"] = monitor["io-channels"][:-8]
            elif mutation == "name":
                monitor["io-channel-names"] = b"vbat\0battery-id\0"
            else:
                del nodes[adc + "/channel@30"]["qcom,ratiometric"]
            with self.assertRaisesRegex(ValueError, "ADC"):
                self.validate(nodes)

    def test_adc_channel_selection_averaging_and_settling_remain_capture_bound(self):
        for channel in ("6", "30", "31"):
            for key in ("reg", "qcom,decimation", "qcom,avg-samples", "qcom,hw-settle-time"):
                with self.subTest(channel=channel, property=key):
                    nodes = deepcopy(self.nodes)
                    adc, _ = self.compatible(nodes, "qcom,spmi-vadc")
                    nodes[adc + "/channel@" + channel][key] = cells(1234)
                    with self.assertRaisesRegex(ValueError, "ADC scaling/calibration"):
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

    def test_wrong_kionix_supply_and_axis_mapping_are_rejected(self):
        for mutation in ("supply", "matrix"):
            nodes = deepcopy(self.nodes)
            _, sensor = self.compatible(nodes, "kionix,kxtj21009")
            if mutation == "matrix":
                sensor["mount-matrix"] = b"1\0" * 9
            else:
                sensor["vddio-supply"] = sensor["vdd-supply"]
            with self.assertRaisesRegex(ValueError, "Kionix"):
                self.validate(nodes)

    def test_generic_kxtj9_alias_cannot_replace_the_measured_kxtj2(self):
        nodes = deepcopy(self.nodes)
        _, sensor = self.compatible(nodes, "kionix,kxtj21009")
        sensor["compatible"] = b"kionix,kxtj9\0"
        with self.assertRaisesRegex(ValueError, "kionix,kxtj21009"):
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
