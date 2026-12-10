# SPDX-License-Identifier: GPL-2.0-only
"""Stock GT967 instruction facts, compiled-DT policy and upstream transform."""
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile
import unittest

from touch import capture_touch_mount, verify_stock_touch_kernel, validate_touch_dtb


def cell(value):
    return struct.pack(">I", value)


def fixture():
    return {"/soc/i2c/touchscreen@5d": {
        "compatible": b"goodix,gt967\0", "reg": cell(0x5d),
        "touchscreen-size-x": cell(1024), "touchscreen-size-y": cell(600),
        "touchscreen-inverted-x": b"", "touchscreen-swapped-x-y": b""},
        "/soc/i2c": {"status": b"okay\0"}}


class TouchPolicy(unittest.TestCase):
    def test_native_evdev_is_portrait_after_the_kernel_mounting_transform(self):
        report = validate_touch_dtb(b"fixture", lambda _: fixture())
        self.assertEqual(report["evdev_x_range"], [0, 599])
        self.assertEqual(report["evdev_y_range"], [0, 1023])

    def test_old_display_as_controller_dimensions_are_rejected(self):
        nodes = fixture()
        node = nodes["/soc/i2c/touchscreen@5d"]
        node["touchscreen-size-x"] = cell(600)
        node["touchscreen-size-y"] = cell(1024)
        with self.assertRaisesRegex(ValueError, "ranges"):
            validate_touch_dtb(b"old", lambda _: nodes)

    def test_missing_or_double_transform_and_disabled_bus_are_rejected(self):
        for prop in ("touchscreen-inverted-x", "touchscreen-swapped-x-y"):
            nodes = fixture()
            del nodes["/soc/i2c/touchscreen@5d"][prop]
            with self.assertRaises(ValueError):
                validate_touch_dtb(b"missing", lambda _: nodes)
        nodes = fixture()
        nodes["/soc/i2c/touchscreen@5d"]["touchscreen-inverted-y"] = b""
        with self.assertRaises(ValueError):
            validate_touch_dtb(b"double invert", lambda _: nodes)
        nodes = fixture()
        nodes["/soc/i2c"]["status"] = b"disabled\0"
        with self.assertRaisesRegex(ValueError, "disabled"):
            validate_touch_dtb(b"disabled bus", lambda _: nodes)

    def test_unknown_stock_kernel_cannot_inherit_binary_derived_mounting(self):
        with self.assertRaisesRegex(ValueError, "captured"):
            capture_touch_mount(b"different stock kernel")
        with self.assertRaisesRegex(ValueError, "verified"):
            verify_stock_touch_kernel(b"different decompressed kernel")

    @unittest.skipUnless(os.environ.get("ALCATEL_TEST_STOCK_BOOT"), "requires supplied stock boot")
    def test_actual_stock_boot_identity_is_bound_to_evidence(self):
        report = capture_touch_mount(Path(os.environ["ALCATEL_TEST_STOCK_BOOT"]).read_bytes())
        self.assertEqual(report["raw_controller_dimensions"], [1024, 600])
        self.assertFalse(report["hardware_touch_tested"])

    @unittest.skipUnless(os.environ.get("ALCATEL_TEST_STOCK_KERNEL"), "requires decompressed supplied kernel")
    def test_actual_stock_config_and_report_instructions(self):
        report = verify_stock_touch_kernel(Path(os.environ["ALCATEL_TEST_STOCK_KERNEL"]).read_bytes())
        self.assertTrue(report["validated"])
        self.assertEqual(report["instruction_checks"], 11)

    @unittest.skipUnless(os.environ.get("ALCATEL_TEST_MAINLINE_DTB"), "requires compiled mainline DT")
    def test_actual_compiled_board_dt(self):
        from captured import parse_fdt
        report = validate_touch_dtb(Path(os.environ["ALCATEL_TEST_MAINLINE_DTB"]).read_bytes(), parse_fdt)
        self.assertTrue(report["validated"])

    @unittest.skipUnless(os.environ.get("ALCATEL_TEST_KERNEL_SOURCE"), "requires upstream kernel source")
    def test_real_upstream_helper_matches_independent_controller_fixtures(self):
        cc = shutil.which("cc")
        if not cc:
            self.skipTest("requires C compiler")
        source = (Path(os.environ["ALCATEL_TEST_KERNEL_SOURCE"]) / "drivers/input/touchscreen.c").read_text()
        match = re.search(r"static void\s+touchscreen_apply_prop_to_x_y\([^}]+\n}", source)
        self.assertIsNotNone(match)
        # Copy the real upstream helper verbatim. Fixed raw/contact fixtures
        # below were chosen independently from UI rotation functions; this
        # catches inverted-after-swap and wrong raw-size implementations.
        program = r'''#include <assert.h>
#include <stdbool.h>
struct touchscreen_properties { unsigned max_x,max_y; bool invert_x,invert_y,swap_x_y; };
#define swap(a,b) do { unsigned temporary=(a); (a)=(b); (b)=temporary; } while(0)
''' + match.group(0) + r'''
int main(void) {
    const struct touchscreen_properties prop={1023,599,true,false,true};
    const unsigned cases[][4]={
      {0,0,0,1023},{1023,0,0,0},{0,599,599,1023},{1023,599,599,0},
      {223,299,299,800},{503,299,299,520},{783,299,299,240},
      {800,300,300,223},{520,300,300,503},{240,300,300,783}};
    for(unsigned i=0;i<sizeof(cases)/sizeof(cases[0]);i++) {
      unsigned x=cases[i][0],y=cases[i][1];
      touchscreen_apply_prop_to_x_y(&prop,&x,&y);
      assert(x==cases[i][2]&&y==cases[i][3]);
    }
    return 0;
}
'''
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            (path / "test.c").write_text(program)
            subprocess.run([cc, "-std=c11", "-Wall", "-Wextra", "-Werror", str(path / "test.c"), "-o", str(path / "test")], check=True)
            subprocess.run([str(path / "test")], check=True)


if __name__ == "__main__":
    unittest.main()
