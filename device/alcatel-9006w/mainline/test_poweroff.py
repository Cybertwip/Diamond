# SPDX-License-Identifier: GPL-2.0-only
"""Exercise the real PM8916 shutdown sequence without PMIC or USB access."""
import os
import re
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

HERE = Path(__file__).resolve().parent


class PoweroffSequence(unittest.TestCase):
    def test_revision_order_and_failure_readbacks(self):
        compiler = shutil.which("cc")
        if compiler is None:
            self.skipTest("native C compiler is required")
        with tempfile.TemporaryDirectory() as tmp:
            executable = Path(tmp) / "poweroff-test"
            subprocess.run([compiler, "-std=c11", "-Wall", "-Wextra", "-Werror",
                            "-I", str(HERE), str(HERE / "tests/pm8916_poweroff_harness.c"),
                            "-o", str(executable)], check=True, capture_output=True)
            result = subprocess.run([str(executable)], check=True, capture_output=True, text=True)
            self.assertIn("all I/O failures", result.stdout)


    def test_final_guard_does_not_read_hardware(self):
        source = (HERE / "pm8916-diamond-poweroff.c").read_text()
        guard = source.split("static int diamond_poweroff_guard", 1)[1].split("static ssize_t ready_show", 1)[0]
        self.assertIn("READ_ONCE(poweroff->prepared)", guard)
        self.assertIn("NOTIFY_STOP", guard)
        self.assertNotRegex(guard, r"regmap|diamond_pon_|msleep|usleep")
        self.assertRegex(source, r"devm_register_reboot_notifier\(dev, &poweroff->prepare\)")
        self.assertRegex(source, r"if \(event != SYS_POWER_OFF\)\s+return NOTIFY_DONE;")
        self.assertNotRegex(source, r"devm_register_sys_off_handler\(dev, SYS_OFF_MODE_POWER_OFF_PREPARE")

    def test_pinned_linux_notifies_before_device_shutdown(self):
        path = os.environ.get("ALCATEL_TEST_KERNEL_SOURCE")
        if not path:
            self.skipTest("provide the pinned Linux source checkout for notifier-order verification")
        source = (Path(path) / "kernel/reboot.c").read_text()
        prepare = re.search(r"static void kernel_shutdown_prepare\([^)]*\)\s*\{(.*?)^\}", source,
                            re.MULTILINE | re.DOTALL).group(1)
        self.assertIn("SYS_POWER_OFF", prepare)
        self.assertLess(prepare.index("blocking_notifier_call_chain"), prepare.index("device_shutdown()"))


if __name__ == "__main__":
    unittest.main()
