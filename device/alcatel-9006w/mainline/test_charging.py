# SPDX-License-Identifier: GPL-2.0-only
"""Host-execute the actual charging policy; no PMIC, USB or cell is touched."""
from pathlib import Path
import os
import re
import shutil
import subprocess
import tempfile
import unittest

HERE = Path(__file__).resolve().parent


class ChargingPolicy(unittest.TestCase):
    def test_actual_c_policy_limits_thermal_curve_and_all_register_failure_positions(self):
        compiler = shutil.which("cc")
        if compiler is None:
            self.skipTest("native C compiler is required")
        with tempfile.TemporaryDirectory() as tmp:
            executable = Path(tmp) / "charge-test"
            subprocess.run([compiler, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
                            "-I", str(HERE), str(HERE / "tests/pm8916_charge_harness.c"),
                            "-o", str(executable)], check=True, capture_output=True)
            result = subprocess.run([str(executable)], check=True, capture_output=True, text=True)
            self.assertIn("I/O failure positions", result.stdout)
            self.assertIn("83 exact thermistor points", result.stdout)
            self.assertIn("reported 3171513 uV regression and retained charging guards passed", result.stdout)

    @unittest.skipUnless(os.environ.get("ALCATEL_TEST_VENDOR_ADC"), "set ALCATEL_TEST_VENDOR_ADC for exact GPL table comparison")
    def test_thermistor_points_match_the_captured_scale_function_vendor_source(self):
        original = Path(os.environ["ALCATEL_TEST_VENDOR_ADC"]).read_text()
        block = re.search(r"adcmap_btm_threshold\[\] = \{(.*?)\n\};", original, re.S)[1]
        expected = [tuple(map(int, match)) for match in re.findall(r"\{\s*(-?\d+)\s*,\s*(\d+)\s*\}", block)]
        actual = (HERE / "pm8916-charge-policy.h").read_text()
        block = re.search(r"diamond_batt_therm\[\] = \{(.*?)\n\};", actual, re.S)[1]
        points = [tuple(map(int, match)) for match in re.findall(r"\{\s*(-?\d+)\s*,\s*(\d+)\s*\}", block)]
        self.assertEqual(points, expected)
        self.assertEqual(len(points), 83)


if __name__ == "__main__":
    unittest.main()
