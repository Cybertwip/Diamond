# SPDX-License-Identifier: GPL-2.0-only
"""GPU capture and compiled-board checks, without opening a render node."""
from copy import deepcopy
import os
from pathlib import Path
import struct
import unittest

from gpu import GPU_DEVFREQ_REQUIRED, capture_gpu, validate_gpu_config, validate_gpu_dtb


class GPUConfiguration(unittest.TestCase):
    def test_builtin_devfreq_governor_and_cooling_are_required(self):
        config = {name: "y" for name in GPU_DEVFREQ_REQUIRED}
        self.assertTrue(validate_gpu_config(config)["validated"])
        for name in GPU_DEVFREQ_REQUIRED:
            for value in (None, "n", "m"):
                with self.subTest(option=name, value=value):
                    broken = dict(config)
                    if value is None:
                        del broken[name]
                    else:
                        broken[name] = value
                    with self.assertRaisesRegex(ValueError, name):
                        validate_gpu_config(broken)


@unittest.skipUnless(os.environ.get("ALCATEL_TEST_STOCK_BOOT"), "requires supplied stock boot")
class CapturedGPU(unittest.TestCase):
    def test_actual_stock_is_a306_with_captured_clock_ceiling(self):
        from captured import stock_tree
        entries = stock_tree(Path(os.environ["ALCATEL_TEST_STOCK_BOOT"]).read_bytes())[2]
        report = capture_gpu(entries)
        self.assertEqual(report["family"], "Adreno 306")
        self.assertEqual(max(report["captured_clock_hz"]), 400000000)
        self.assertEqual(report["power"]["stock_vdd_kind"], "OXILI GDSC")
        wrong = deepcopy(entries)
        wrong[0]["nodes"][report["stock_node"]]["qcom,chipid"] = struct.pack(">I", 0x03030000)
        with self.assertRaises(ValueError):
            capture_gpu(wrong)
        wrong = deepcopy(entries)
        wrong[0]["nodes"][report["power"]["stock_vdd_node"]]["regulator-name"] = b"8916_l17\0"
        with self.assertRaisesRegex(ValueError, "OXILI GDSC"):
            capture_gpu(wrong)


@unittest.skipUnless(os.environ.get("ALCATEL_TEST_MAINLINE_DTB"), "requires compiled board DT")
class CompiledGPU(unittest.TestCase):
    def setUp(self):
        from captured import parse_fdt
        self.blob = Path(os.environ["ALCATEL_TEST_MAINLINE_DTB"]).read_bytes()
        self.nodes = parse_fdt(self.blob)
        self.report = validate_gpu_dtb(self.blob, parse_fdt)

    def test_actual_compiled_gpu_has_scanout_iommu_and_bounded_operating_points(self):
        self.assertTrue(self.report["validated"])
        self.assertEqual(self.report["opp_hz"], [19200000, 400000000])
        self.assertFalse(self.report["hardware_context_and_display_tested"])

    def test_disabled_gpu_or_parent_cannot_satisfy_build_gate(self):
        path = self.report["gpu_node"]
        for disabled in (path, path.rpartition("/")[0]):
            nodes = deepcopy(self.nodes)
            nodes[disabled]["status"] = b"disabled\0"
            with self.subTest(path=disabled), self.assertRaisesRegex(ValueError, "disabled"):
                validate_gpu_dtb(self.blob, lambda _: nodes)

    def test_missing_iommu_or_excess_frequency_cannot_satisfy_build_gate(self):
        nodes = deepcopy(self.nodes)
        del nodes[self.report["gpu_node"]]["iommus"]
        with self.assertRaisesRegex(ValueError, "IOMMU"):
            validate_gpu_dtb(self.blob, lambda _: nodes)
        nodes = deepcopy(self.nodes)
        handle = nodes[self.report["gpu_node"]]["operating-points-v2"]
        table = next(path for path, props in nodes.items() if props.get("phandle") == handle)
        for path, props in nodes.items():
            if path.startswith(table + "/") and props.get("opp-hz") == struct.pack(">Q", 400000000):
                props["opp-hz"] = struct.pack(">Q", 533000000)
        with self.assertRaisesRegex(ValueError, "400 MHz"):
            validate_gpu_dtb(self.blob, lambda _: nodes)

    def test_gpu_requires_the_captured_gdsc_without_invented_voltage_rails(self):
        for mutation in ("missing", "domain", "named_regulator", "opp_voltage"):
            with self.subTest(mutation=mutation):
                nodes = deepcopy(self.nodes)
                gpu = nodes[self.report["gpu_node"]]
                if mutation == "missing":
                    del gpu["power-domains"]
                elif mutation == "domain":
                    gpu["power-domains"] = gpu["power-domains"][:4] + struct.pack(">I", 2)
                elif mutation == "named_regulator":
                    gpu["vddcx-supply"] = gpu["power-domains"][:4]
                else:
                    table = next(path for path, props in nodes.items()
                                 if props.get("phandle") == gpu["operating-points-v2"])
                    nodes[table + "/opp-400000000"]["opp-microvolt"] = struct.pack(">I", 1200000)
                with self.assertRaisesRegex(ValueError, "GDSC|voltages"):
                    validate_gpu_dtb(self.blob, lambda _: nodes)


if __name__ == "__main__":
    unittest.main()
