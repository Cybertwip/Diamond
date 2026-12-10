# SPDX-License-Identifier: GPL-2.0-only
"""Exercise the actual patched IIO init function with bounded SMBus fixtures."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest


@unittest.skipUnless(os.environ.get("ALCATEL_TEST_KERNEL_SOURCE"), "requires patched Linux source")
class KionixIdentity(unittest.TestCase):
    def test_exact_kxtj2_identity_is_checked_before_configuration_writes(self):
        cc = shutil.which("cc")
        if not cc:
            self.skipTest("requires a host C compiler")
        source = (Path(os.environ["ALCATEL_TEST_KERNEL_SOURCE"]) / "drivers/iio/accel/kxcjk-1013.c").read_text()
        function = re.search(r"static int kxcjk1013_chip_init\([^\n]+\)\n\{.*?\n\}", source, re.S)
        self.assertIsNotNone(function)
        # Compile the complete production function. The bus stubs count every
        # configuration operation; the rejected-ID checks must happen before
        # the first standby/range/register write, not just before data reads.
        program = r'''
#include <assert.h>
#include <stdbool.h>
#include <errno.h>
#include <string.h>
#include <stdio.h>
struct device { int unused; };
struct i2c_client { const char *name; int irq; struct device dev; };
struct registers { unsigned ctrl1, data_ctrl, int_ctrl1; };
struct kxcjk1013_data {
    struct i2c_client *client;
    struct registers *regs;
    bool active_high_intr;
    int chipset, odr_bits, wake_thres;
};
#define KXCJK1013_REG_WHO_AM_I 0x0f
#define KXCJK1013_REG_CTRL1_BIT_RES (1 << 6)
#define KXCJK1013_REG_INT_CTRL1_BIT_IEA (1 << 4)
#define KXCJK1013_RANGE_4G 1
#define KXCJK1013_DEFAULT_WAKE_THRES 1
#define KX0231025 5
#define KX0221020 4
#define KX023_REG_INC4 0x1f
#define KX023_REG_INC4_DRDY1 (1 << 4)
#define KX023_REG_INC4_WUFI1 (1 << 1)
#define STANDBY 0
#define OPERATION 1
#define dev_err(device, ...) ((void)(device))
#define dev_dbg(device, ...) ((void)(device))
#define dev_err_probe(device, error, ...) ((void)(device), (error))
static int identity, writes, interrupt_control;
static int i2c_smbus_read_byte_data(struct i2c_client *client, unsigned reg) {
    (void)client;
    return reg == KXCJK1013_REG_WHO_AM_I ? identity : 0;
}
static int i2c_smbus_write_byte_data(struct i2c_client *client, unsigned reg, int value) {
    (void)client;
    writes++;
    if (reg == 0x1e) interrupt_control = value;
    return 0;
}
static int kxcjk1013_set_mode(struct kxcjk1013_data *data, int mode) {
    (void)data; (void)mode; writes++; return 0;
}
static int kxcjk1013_set_range(struct kxcjk1013_data *data, int range) {
    (void)data; (void)range; writes++; return 0;
}
''' + function.group(0) + r'''
int main(void) {
    struct i2c_client client = {.name = "kxtj21009", .irq = 115};
    struct registers regs = {.ctrl1 = 0x1b, .data_ctrl = 0x21, .int_ctrl1 = 0x1e};
    struct kxcjk1013_data data = {.client = &client, .regs = &regs, .chipset = 2};
    for (identity = 0; identity <= 255; identity++) {
        writes = 0;
        int ret = kxcjk1013_chip_init(&data);
        if (identity == 0x09) {
            assert(ret == 0 && writes > 0);
            assert((interrupt_control & KXCJK1013_REG_INT_CTRL1_BIT_IEA) == 0);
        } else {
            assert(ret == -ENODEV && writes == 0);
        }
    }
    identity = -ENXIO; writes = 0;
    assert(kxcjk1013_chip_init(&data) == -ENXIO && writes == 0);
    identity = 0x09; data.active_high_intr = true; writes = 0;
    assert(kxcjk1013_chip_init(&data) == 0 && writes > 0);
    assert(interrupt_control & KXCJK1013_REG_INT_CTRL1_BIT_IEA);
    client.name = "kxtj9";
    for (identity = 0; identity <= 255; identity++) {
        writes = 0;
        int ret = kxcjk1013_chip_init(&data);
        bool accepted = identity == 0x05 || identity == 0x07 || identity == 0x08;
        assert(accepted ? ret == 0 && writes > 0 : ret == -ENODEV && writes == 0);
    }
    puts("KXTJ2-1009: 256 IDs checked; wrong IDs and I2C errors perform no configuration writes; captured falling polarity retained");
    return 0;
}
'''
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "test.c").write_text(program)
            subprocess.run([cc, "-std=c11", "-Wall", "-Wextra", "-Werror", str(root / "test.c"), "-o", str(root / "test")], check=True)
            subprocess.run([str(root / "test")], check=True)


if __name__ == "__main__":
    unittest.main()
