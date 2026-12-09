# SPDX-License-Identifier: GPL-2.0-only
"""Exercise captured keys, actual DT, EDL policy and boot-held PMIC state."""
from copy import deepcopy
import importlib.util
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile
import unittest

from boot_keys import (capture_boot_recovery, validate_boot_recovery_dtb,
                       STOCK_KEYS, STOCK_PON, STOCK_RESTART)
from captured import parse_fdt, stock_tree

HERE = Path(__file__).resolve().parent


def cells(*values):
    return struct.pack(">" + "I" * len(values), *values)


@unittest.skipUnless(os.environ.get("ALCATEL_TEST_STOCK_BOOT"), "set ALCATEL_TEST_STOCK_BOOT for actual capture")
class CapturedBootKeys(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.entries = stock_tree(Path(os.environ["ALCATEL_TEST_STOCK_BOOT"]).read_bytes())[2]

    def test_actual_capture_has_both_physical_keys_and_fallback_resource(self):
        report = capture_boot_recovery(self.entries)
        self.assertEqual(report["volume_up"]["gpio"], 107)
        self.assertEqual(report["volume_down"]["pmic_input"], "RESIN")
        self.assertEqual(report["edl"]["captured_tcsr_address"], 0x0193d100)
        self.assertFalse(report["hardware_roundtrip_verified"])

    def mutate_all(self, path, key, value):
        entries = deepcopy(self.entries)
        for entry in entries:
            entry["nodes"][path][key] = value
        return entries

    def test_other_boards_gpio_or_polarity_are_rejected(self):
        pin = self.entries[0]["nodes"][STOCK_KEYS + "/vol_up"]["gpios"]
        controller = struct.unpack_from(">I", pin)[0]
        for replacement in (cells(controller, 108, 1), cells(controller, 107, 0)):
            with self.assertRaisesRegex(ValueError, "Volume Up"):
                capture_boot_recovery(self.mutate_all(STOCK_KEYS + "/vol_up", "gpios", replacement))

    def test_volume_down_cannot_be_inferred_from_camera_gpio(self):
        with self.assertRaisesRegex(ValueError, "Volume Down"):
            capture_boot_recovery(self.mutate_all(STOCK_PON + "/qcom,pon_2", "linux,code", cells(528)))

    def test_wrong_tcsr_address_rejected(self):
        with self.assertRaisesRegex(ValueError, "restart resource"):
            capture_boot_recovery(self.mutate_all(STOCK_RESTART, "reg", cells(0x4ab000, 4, 0x193d104, 4)))

    def test_all_qcdt_entries_must_agree(self):
        entries = deepcopy(self.entries)
        entries[-1]["nodes"][STOCK_KEYS + "/vol_up"]["debounce-interval"] = cells(10)
        with self.assertRaisesRegex(ValueError, "entries disagree"):
            capture_boot_recovery(entries)


@unittest.skipUnless(os.environ.get("ALCATEL_TEST_MAINLINE_DTB"), "set ALCATEL_TEST_MAINLINE_DTB for actual compiled DT")
class CompiledBootKeys(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.nodes = parse_fdt(Path(os.environ["ALCATEL_TEST_MAINLINE_DTB"]).read_bytes())

    def validate(self, nodes):
        return validate_boot_recovery_dtb(b"parsed actual compiled DT", lambda _: nodes)

    def test_actual_dtb_and_trusted_input_contract(self):
        report = self.validate(self.nodes)
        self.assertTrue(report["validated"])
        self.assertEqual(report["volume_up_name"], "Diamond Pixi7 volume keys")
        self.assertEqual(report["volume_down_phys"], "pm8941_resin/input0")

    def test_disabled_resin_cannot_publish_a_boot_key_contract(self):
        nodes = deepcopy(self.nodes)
        nodes["/soc@0/spmi@200f000/pmic@0/pon@800/resin"]["status"] = b"disabled\0"
        with self.assertRaisesRegex(ValueError, "disabled"):
            self.validate(nodes)

    def test_spurious_input_or_gpio_cannot_substitute_for_volume_up(self):
        nodes = deepcopy(self.nodes)
        nodes["/gpio-keys"]["label"] = b"Goodix Touchscreen\0"
        with self.assertRaisesRegex(ValueError, "input contract"):
            self.validate(nodes)

    def test_upstream_tcsr_binding_must_still_match_capture(self):
        nodes = deepcopy(self.nodes)
        scm = next(p for p in nodes.values() if b"qcom,scm-msm8916\0" in p.get("compatible", b""))
        phandle = struct.unpack_from(">I", scm["qcom,dload-mode"])[0]
        scm["qcom,dload-mode"] = cells(phandle, 0x6104)
        with self.assertRaisesRegex(ValueError, "captured TCSR"):
            self.validate(nodes)


class NativeRecoverySequences(unittest.TestCase):
    def compile_run(self, source, include=None):
        cc = shutil.which("cc")
        if cc is None:
            self.skipTest("native C compiler required")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "test.c").write_text(source)
            cmd = [cc, "-std=c11", "-Wall", "-Wextra", "-Werror"]
            if include:
                cmd.extend(["-I", str(include)])
            subprocess.run(cmd + [str(root / "test.c"), "-o", str(root / "test")], check=True, capture_output=True)
            return subprocess.check_output([str(root / "test")], text=True)

    def test_real_edl_policy_checks_supported_path_and_propagates_failure(self):
        result = self.compile_run((HERE / "tests/msm8916_edl_harness.c").read_text(), HERE)
        self.assertIn("all call failures passed", result)

    def test_real_resin_open_reads_held_state_without_synthesizing_a_press(self):
        patch = (HERE / "pm8941-initial-key-state.patch").read_text()
        added = "\n".join(line[1:] for line in patch.splitlines() if line.startswith(("+", " ")) and not line.startswith("+++"))
        start = added.index("static int pm8941_pwrkey_open(")
        end = added.index("\n}\n", start) + 3
        function = added[start:end]
        source = r'''
#include <assert.h>
#include <errno.h>
#include <stdio.h>
#define PON_RT_STS 0x10
struct input_dev { void *private; };
struct key_data { unsigned int status_bit; };
struct pm8941_pwrkey { int irq, code; void *regmap; unsigned int baseaddr, last_status; struct key_data *data; };
static int irq_off, reads, reports, syncs, read_error, reported;
static unsigned int hardware_status;
static void *input_get_drvdata(struct input_dev *input) { return input->private; }
static void disable_irq(int irq) { assert(irq == 5 && !irq_off); irq_off = 1; }
static void enable_irq(int irq) { assert(irq == 5 && irq_off); irq_off = 0; }
static int regmap_read(void *map, unsigned int address, unsigned int *status) {
    assert(map && irq_off && address == 0x810); reads++; *status = hardware_status; return read_error;
}
static void input_report_key(struct input_dev *input, int code, int value) {
    assert(input && irq_off && code == 114); reports++; reported = value;
}
static void input_sync(struct input_dev *input) { assert(input && irq_off); syncs++; }
''' + function + r'''
int main(void) {
    struct key_data data = { 2 };
    struct pm8941_pwrkey key = { .irq = 5, .code = 114, .regmap = &key, .baseaddr = 0x800, .data = &data };
    struct input_dev input = { &key };
    hardware_status = 2;
    assert(pm8941_pwrkey_open(&input) == 0 && reported == 1 && reports == 1 && syncs == 1 && key.last_status == 2 && !irq_off);
    hardware_status = 1; /* Other PMIC key held, RESIN released. */
    assert(pm8941_pwrkey_open(&input) == 0 && reported == 0 && reports == 2 && syncs == 2 && key.last_status == 0 && !irq_off);
    hardware_status = 0;
    assert(pm8941_pwrkey_open(&input) == 0 && reported == 0 && reports == 3 && syncs == 3 && !irq_off);
    read_error = -EIO;
    assert(pm8941_pwrkey_open(&input) == -EIO && reports == 3 && syncs == 3 && reads == 4 && !irq_off);
    puts("actual held/released PMIC state, no synthetic press, read failure and IRQ restoration passed");
}
'''
        self.assertIn("IRQ restoration passed", self.compile_run(source))
        self.assertIn('of_machine_is_compatible("alcatel,9006w")', added)
        self.assertIn('of_device_is_compatible(pdev->dev.of_node, "qcom,pm8941-resin")', added)


@unittest.skipUnless(os.environ.get("ALCATEL_TEST_KERNEL_SOURCE"), "set ALCATEL_TEST_KERNEL_SOURCE for upstream patch checks")
class EdlPatchUpgrade(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.paths = re.findall(r"^\+\+\+ b/(.+)$", (HERE / "edl.patch").read_text(), re.M)
        for path in self.paths:
            data = subprocess.check_output(["git", "-C", os.environ["ALCATEL_TEST_KERNEL_SOURCE"], "show", "HEAD:" + path])
            output = self.root / path
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_bytes(data)
        spec = importlib.util.spec_from_file_location("edl_kernel_builder", HERE / "build.py")
        self.builder = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.builder)

    def tearDown(self):
        self.temp.cleanup()

    def snapshot(self):
        return {path: (self.root / path).read_bytes() for path in self.paths}

    def legacy(self):
        subprocess.run(["git", "-C", str(self.root), "apply", str(HERE / "edl.patch")], check=True)
        subprocess.run(["git", "-C", str(self.root), "apply", "--reverse", str(HERE / "edl-v1-to-v2.patch")], check=True)

    def test_fresh_install_and_repeated_install_are_identical(self):
        before = self.snapshot()
        self.builder.install_kernel_patch(self.root, "edl.patch", "EDL", preflight_only=True)
        self.assertEqual(before, self.snapshot())
        self.builder.install_edl_patch(self.root)
        installed = self.snapshot()
        self.builder.install_edl_patch(self.root)
        self.assertEqual(installed, self.snapshot())

    def test_r21_upgrade_is_preflighted_and_idempotent(self):
        self.legacy()
        before = self.snapshot()
        self.builder.install_kernel_patch(self.root, "edl.patch", "EDL", preflight_only=True)
        self.assertEqual(before, self.snapshot())
        self.builder.install_edl_patch(self.root)
        installed = self.snapshot()
        self.assertNotEqual(before, installed)
        self.builder.install_edl_patch(self.root)
        self.assertEqual(installed, self.snapshot())

    def test_conflicting_previous_source_is_preserved_before_any_migration(self):
        self.legacy()
        path = self.root / "drivers/power/reset/msm-poweroff.c"
        path.write_text(path.read_text().replace("restart->edl_prepare.priority = 128", "restart->edl_prepare.priority = 129"))
        before = self.snapshot()
        with self.assertRaisesRegex(ValueError, "preserved"):
            self.builder.install_kernel_patch(self.root, "edl.patch", "EDL", preflight_only=True)
        self.assertEqual(before, self.snapshot())


if __name__ == "__main__":
    unittest.main()
