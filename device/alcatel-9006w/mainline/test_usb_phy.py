#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Compile the board's DT expression and the patched upstream PHY routines.

ALCATEL_TEST_DTC selects a native dtc. ALCATEL_TEST_KERNEL_SOURCE selects the
resolved kernel checkout; it is read only and the patch is applied to a copy.
No test opens USB, touches target hardware, or modifies the kernel checkout.
"""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("diamond_usb_phy_build", HERE / "build.py")
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)
DRIVER = "drivers/phy/qualcomm/phy-qcom-usb-hs.c"


def block(source: str, marker: str) -> str:
    start = source.index(marker)
    opening = source.index("{", start)
    depth = 1
    pos = opening + 1
    while depth:
        depth += (source[pos] == "{") - (source[pos] == "}")
        pos += 1
    return source[start:pos] + (";\n" if marker.startswith("struct ") else "\n")


class CompiledDT(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dtc = os.environ.get("ALCATEL_TEST_DTC") or shutil.which("dtc")
        if not cls.dtc:
            raise unittest.SkipTest("set ALCATEL_TEST_DTC or install dtc")

    def compile(self, expression: str, *, copies=1) -> bytes:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            nodes = "\n".join(
                'phy%d { compatible = "qcom,usb-hs-phy-msm8916", "qcom,usb-hs-phy"; %s };'
                % (index, ("qcom,init-seq = " + expression + ";") if expression else "")
                for index in range(copies))
            source = root / "fixture.dts"
            output = root / "fixture.dtb"
            source.write_text("/dts-v1/; / { " + nodes + " };\n")
            subprocess.run([self.dtc, "-q", "-I", "dts", "-O", "dtb", "-o", str(output), str(source)],
                           check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            return output.read_bytes()

    def test_board_expression_compiles_to_four_captured_byte_pairs(self):
        source = (HERE / "msm8916-alcatel-pixi7.dts").read_text()
        expression = re.search(r"qcom,init-seq\s*=\s*(.*?);", source, re.S).group(1)
        report = builder.validate_usb_phy_dtb(self.compile(expression))
        self.assertEqual(report["encoded_hex"], "0044016202240313")
        self.assertEqual(report["bytes"], 8)
        self.assertEqual(report["writes"], [
            {"register": 0x80, "value": 0x44}, {"register": 0x81, "value": 0x62},
            {"register": 0x82, "value": 0x24}, {"register": 0x83, "value": 0x13}])

    def test_previous_mixed_cell_width_encoding_is_rejected(self):
        old = "/bits/ 8 <0x00 0x44>, <0x01 0x62>, <0x02 0x24>, <0x03 0x13>"
        with self.assertRaisesRegex(ValueError, "eight-byte sequence"):
            builder.validate_usb_phy_dtb(self.compile(old))

    def test_missing_or_changed_tuning_cannot_pass(self):
        for expression in ("", "/bits/ 8 <0x00 0x44 0x01 0x6b 0x02 0x24 0x03 0x13>"):
            with self.subTest(expression=expression), self.assertRaisesRegex(ValueError, "eight-byte sequence"):
                builder.validate_usb_phy_dtb(self.compile(expression))

    def test_phy_selection_must_be_unique(self):
        for count in (0, 2):
            with self.subTest(count=count), self.assertRaisesRegex(ValueError, "exactly one"):
                builder.validate_usb_phy_dtb(self.compile("/bits/ 8 <0x00 0x44>", copies=count))

    @unittest.skipUnless(os.environ.get("ALCATEL_TEST_MAINLINE_DTB"),
                         "set ALCATEL_TEST_MAINLINE_DTB for the actual compiled board")
    def test_actual_compiled_mainline_dtb(self):
        report = builder.validate_usb_phy_dtb(Path(os.environ["ALCATEL_TEST_MAINLINE_DTB"]).read_bytes())
        self.assertEqual(report["encoded_hex"], "0044016202240313")


HARNESS_PREFIX = r'''
#include <assert.h>
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef unsigned char u8;
#define GFP_KERNEL 0
#define EPROBE_DEFER 517
#define EXTCON_USB 1
#define ULPI_EXT_VENDOR_SPECIFIC 0x80
#define IS_ERR(p) ((intptr_t)(p) < 0 && (intptr_t)(p) >= -4095)
#define PTR_ERR(p) ((int)(intptr_t)(p))
#define PTR_ERR_OR_ZERO(p) (IS_ERR(p) ? PTR_ERR(p) : 0)
struct device_node { int dummy; };
struct device { struct device_node *of_node; };
struct ulpi { struct device dev; void *private; };
struct phy { void *private; };
struct clk { int dummy; };
struct regulator { int dummy; };
struct reset_control { int dummy; };
struct extcon_dev { int dummy; };
struct phy_provider { int dummy; };
struct notifier_block { int (*notifier_call)(struct notifier_block *, unsigned long, void *); };
static struct clk clock_stub;
static struct regulator regulator_stub;
static struct reset_control reset_stub;
static struct phy phy_stub;
static struct phy_provider provider_stub;
static const int qcom_usb_hs_phy_ops = 0;
static const u8 *property;
static int property_size, writes, resets, fail_write;
static u8 addresses[32], values[32];
static void *devm_kzalloc(struct device *d, size_t n, int f) { (void)d; (void)f; return calloc(1,n); }
static void *devm_kmalloc_array(struct device *d, size_t n, size_t s, int f) { (void)d; (void)f; return calloc(n ? n : 1,s); }
static void ulpi_set_drvdata(struct ulpi *u, void *p) { u->private=p; }
static void *phy_get_drvdata(struct phy *p) { return p->private; }
static void phy_set_drvdata(struct phy *p, void *v) { p->private=v; }
static int of_property_count_u8_elems(struct device_node *n, const char *p) { (void)n; (void)p; return property_size; }
static int of_property_read_u8_array(struct device_node *n, const char *p, u8 *out, int size) {
    (void)n; (void)p; if (!size) return -EINVAL; assert(size==property_size); memcpy(out,property,size); return 0;
}
static struct clk *devm_clk_get(struct device *d,const char *n) { (void)d; (void)n; return &clock_stub; }
static struct regulator *devm_regulator_get(struct device *d,const char *n) { (void)d; (void)n; return &regulator_stub; }
static struct reset_control *devm_reset_control_get(struct device *d,const char *n) { (void)d; (void)n; return &reset_stub; }
static struct phy *devm_phy_create(struct device *d,struct device_node *n,const void *ops) { (void)d; (void)n; (void)ops; return &phy_stub; }
static struct extcon_dev *extcon_get_edev_by_phandle(struct device *d,int i) { (void)d; (void)i; return (void *)(intptr_t)-ENODEV; }
static void *of_phy_simple_xlate(void) { return NULL; }
static struct phy_provider *devm_of_phy_provider_register(struct device *d,void *(*fn)(void)) { (void)d; (void)fn; return &provider_stub; }
static int clk_prepare_enable(struct clk *c) { (void)c; return 0; }
static void clk_disable_unprepare(struct clk *c) { (void)c; }
static int regulator_set_load(struct regulator *r,int load) { (void)r; (void)load; return 0; }
static int regulator_enable(struct regulator *r) { (void)r; return 0; }
static void regulator_disable(struct regulator *r) { (void)r; }
static int regulator_set_voltage_triplet(struct regulator *r,int low,int target,int high) { (void)r; (void)low; (void)target; (void)high; return 0; }
static int ulpi_write(struct ulpi *u,u8 addr,u8 value) {
    (void)u; assert(!resets); assert(writes<32); addresses[writes]=addr; values[writes]=value;
    writes++; return fail_write && writes==fail_write ? -EIO : 0;
}
static int reset_control_reset(struct reset_control *r) { (void)r; resets++; return 0; }
static int extcon_get_state(struct extcon_dev *d,int cable) { (void)d; (void)cable; return 0; }
static int extcon_register_notifier(struct extcon_dev *d,int cable,struct notifier_block *nb) { (void)d; (void)cable; (void)nb; return 0; }
static int qcom_usb_hs_phy_vbus_notifier(struct notifier_block *nb,unsigned long e,void *p) { (void)nb; (void)e; (void)p; return 0; }
'''

HARNESS_MAIN = r'''
int main(int argc,char **argv) {
    struct ulpi u = {0};
    const u8 captured[] = {0x00,0x44,0x01,0x62,0x02,0x24,0x03,0x13};
    const u8 zero[] = {0x00,0x00};
    int result;
    assert(argc==2);
    property=captured; property_size=sizeof(captured);
    if (!strcmp(argv[1],"zero")) { property=zero; property_size=sizeof(zero); }
    if (!strcmp(argv[1],"odd")) property_size=3;
    if (!strcmp(argv[1],"empty")) property_size=0;
    if (!strcmp(argv[1],"missing")) property_size=-EINVAL;
    if (!strcmp(argv[1],"error")) fail_write=2;
    result=qcom_usb_hs_phy_probe(&u);
    if (!strcmp(argv[1],"odd")) {
        assert(result==-EINVAL); assert(!writes && !resets); free(u.private); return 0;
    }
    assert(result==0);
    result=qcom_usb_hs_phy_power_on(&phy_stub);
    if (fail_write) {
        assert(result==-EIO); assert(writes==2); assert(!resets);
    } else {
        assert(result==0); assert(resets==1);
        if (property_size<=0) assert(!writes);
        else {
            assert(writes==property_size/2);
            for (int i=0;i<writes;i++) {
                assert(addresses[i]==ULPI_EXT_VENDOR_SPECIFIC+property[i*2]);
                assert(values[i]==property[i*2+1]);
            }
        }
    }
    free(((struct qcom_usb_hs_phy *)u.private)->init_seq);
    free(u.private);
    return 0;
}
'''


class PatchedDriver(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = os.environ.get("ALCATEL_TEST_KERNEL_SOURCE")
        compiler = os.environ.get("CC") or shutil.which("cc")
        if not source or not compiler:
            raise unittest.SkipTest("set ALCATEL_TEST_KERNEL_SOURCE and provide a native C compiler")
        cls.temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temporary.cleanup)
        cls.root = Path(cls.temporary.name)
        path = cls.root / DRIVER
        path.parent.mkdir(parents=True)
        path.write_bytes((Path(source) / DRIVER).read_bytes())
        before = path.read_bytes()
        builder.install_kernel_patch(cls.root, "usb-phy-init-seq.patch", "USB PHY initialization", preflight_only=True)
        assert path.read_bytes() == before
        cls.receipt = builder.install_kernel_patch(cls.root, "usb-phy-init-seq.patch", "USB PHY initialization")
        patched = path.read_text()
        harness = HARNESS_PREFIX
        harness += block(patched, "struct ulpi_seq {")
        harness += block(patched, "struct qcom_usb_hs_phy {")
        harness += block(patched, "static int qcom_usb_hs_phy_power_on(")
        harness += block(patched, "static int qcom_usb_hs_phy_probe(")
        harness += HARNESS_MAIN
        c_file = cls.root / "harness.c"
        cls.executable = cls.root / "harness"
        c_file.write_text(harness)
        subprocess.run([compiler, "-std=c11", "-Wall", "-Wextra", "-Werror", str(c_file), "-o", str(cls.executable)],
                       check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def run_case(self, name):
        subprocess.run([str(self.executable), name], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def test_captured_register_zero_and_remaining_writes_precede_por(self):
        self.run_case("captured")

    def test_zero_address_and_zero_data_are_a_real_write(self):
        self.run_case("zero")

    def test_odd_property_size_is_rejected_before_io(self):
        self.run_case("odd")

    def test_empty_and_absent_optional_property_have_no_tuning_writes(self):
        self.run_case("empty")
        self.run_case("missing")

    def test_ulpi_failure_propagates_before_reset_or_later_writes(self):
        self.run_case("error")

    def test_patch_is_idempotent_and_receipt_binds_actual_source(self):
        source = self.root / DRIVER
        before = source.read_bytes()
        second = builder.install_kernel_patch(self.root, "usb-phy-init-seq.patch", "USB PHY initialization")
        self.assertEqual(source.read_bytes(), before)
        self.assertEqual(second, self.receipt)
        self.assertEqual(second["files"], [{"path": DRIVER, "sha256": builder.file_hash(source)}])

    def test_conflicting_hunk_is_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / DRIVER
            source.parent.mkdir(parents=True)
            conflicting = (self.root / DRIVER).read_text().replace("unsigned int num_init_seq;", "unsigned int user_sequence_count;")
            source.write_text(conflicting)
            with self.assertRaisesRegex(ValueError, "source patch does not match"):
                builder.install_kernel_patch(root, "usb-phy-init-seq.patch", "USB PHY initialization")
            self.assertEqual(source.read_text(), conflicting)


if __name__ == "__main__":
    unittest.main()
