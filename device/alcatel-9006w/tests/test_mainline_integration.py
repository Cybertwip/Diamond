# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Validate kernel-profile boundaries and portable kernel-only exports."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from test_build import builder, kernel
from test_diamond_build import builder as full_builder
from kernel_products import load_products


class MainlineIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.stage = self.root / "stage"
        self.stage.mkdir()
        self.image = self.root / "zImage"
        self.image.write_bytes(kernel())
        self.config = self.root / "kernel.config"
        names = ("ARM", "ARM_THUMB", "KUSER_HELPERS", "COMPAT_32BIT_TIME",
                 "BLK_DEV_INITRD", "RD_GZIP", "DEVTMPFS", "TMPFS", "BINFMT_ELF",
                 "USB_GADGET", "USB_CONFIGFS", "USB_CONFIGFS_ACM", "USB_CHIPIDEA",
                 "USB_CHIPIDEA_UDC", "QCOM_A53PLL", "DRM_MSM", "QCOM_Q6V5_MSS",
                 "PRINTK", "VT", "VT_CONSOLE", "FRAMEBUFFER_CONSOLE")
        self.values = {"CONFIG_" + name: "y" for name in names}
        self.config.write_text("".join(f"{key}={value}\n" for key, value in self.values.items()))
        self.profile = self.root / "config-report.json"
        self.evidence = {"required": self.values.copy(),
                         "features": {"display": {"symbols": ["CONFIG_DRM_MSM"]},
                                      "modem": {"symbols": ["CONFIG_QCOM_Q6V5_MSS"]}},
                         "telephony": {"userspace_stack_included": False}}
        self.profile.write_text(json.dumps(self.evidence))

    def report(self):
        return builder.write_driver_report(self.stage, self.image, "source-built", self.config,
                                           mainline_config_report=self.profile)

    def test_mainline_uses_current_symbols_and_records_absent_telephony_userspace(self):
        report = self.report()
        self.assertEqual(report["profile"], "msm8916-mainline")
        self.assertTrue(report["configuration_validated"])
        self.assertEqual(report["features"]["display"]["symbols"], {"CONFIG_DRM_MSM": "y"})
        self.assertFalse(report["telephony"]["userspace_stack_included"])
        self.assertNotIn("CONFIG_MSM_PIL_MSS_QDSP6V5", report["diagnostic_runtime"])

    def test_required_driver_mismatch_fails_before_report_publication(self):
        self.config.write_text(self.config.read_text().replace("CONFIG_QCOM_Q6V5_MSS=y", "# CONFIG_QCOM_Q6V5_MSS is not set"))
        with self.assertRaisesRegex(ValueError, "CONFIG_QCOM_Q6V5_MSS"):
            self.report()
        self.assertFalse((self.stage / "driver-config-report.json").exists())

    def test_receipt_cannot_drop_the_usb_runtime_requirements(self):
        self.evidence["required"].pop("CONFIG_USB_CONFIGFS_ACM")
        self.profile.write_text(json.dumps(self.evidence))
        self.config.write_text(self.config.read_text().replace("CONFIG_USB_CONFIGFS_ACM=y", "# CONFIG_USB_CONFIGFS_ACM is not set"))
        with self.assertRaisesRegex(ValueError, "CONFIG_USB_CONFIGFS_ACM"):
            self.report()

    def test_receipt_cannot_drop_the_arm_userspace_abi_requirements(self):
        for symbol in ("CONFIG_ARM_THUMB", "CONFIG_KUSER_HELPERS", "CONFIG_COMPAT_32BIT_TIME"):
            with self.subTest(symbol=symbol):
                actual = dict(self.values)
                actual.pop(symbol)
                self.config.write_text("".join(f"{key}={value}\n" for key, value in actual.items()))
                evidence = {**self.evidence, "required": actual}
                self.profile.write_text(json.dumps(evidence))
                with self.assertRaisesRegex(ValueError, symbol):
                    self.report()
                self.assertFalse((self.stage / "driver-config-report.json").exists())

    def test_mainline_report_cannot_describe_an_observed_stock_kernel(self):
        with self.assertRaisesRegex(ValueError, "source-built"):
            builder.write_driver_report(self.stage, self.image, "captured-stock", self.config,
                                        mainline_config_report=self.profile)

    def test_receipt_cannot_drop_the_apcs_pll_provider(self):
        self.evidence["required"].pop("CONFIG_QCOM_A53PLL")
        self.profile.write_text(json.dumps(self.evidence))
        self.config.write_text(self.config.read_text().replace(
            "CONFIG_QCOM_A53PLL=y", "# CONFIG_QCOM_A53PLL is not set"))
        with self.assertRaisesRegex(ValueError, "CONFIG_QCOM_A53PLL"):
            self.report()
        self.assertFalse((self.stage / "driver-config-report.json").exists())

    def test_mainline_default_console_does_not_activate_the_inert_stock_uart_token(self):
        self.assertEqual(builder.mainline_command_line("console=ttyHSL0,115200,n8 androidboot.hardware=qcom mixos.ui=off"),
                         "androidboot.hardware=qcom mixos.ui=off console=tty0")
        self.assertEqual(builder.mainline_command_line("console=tty0 quiet"), "console=tty0 quiet")
        self.assertEqual(builder.mainline_command_line("quiet"), "quiet console=tty0")
        self.assertEqual(builder.mainline_command_line("console=ttyMSM0,115200n8"), "console=tty0")

    def test_mainline_console_adaptation_removes_early_uart_writers_and_preserves_values(self):
        source = ('earlyprintk console=ttyHSL0,115200,n8 earlycon=msm_serial_dm,0x78b0000 '
                  'androidboot.console=ttyHSL0 androidboot.hardware=qcom '
                  'label="two  words" mixos.ui=off console=ttyMSM1,9600n8')
        self.assertEqual(builder.mainline_command_line(source),
                         'androidboot.console=ttyHSL0 androidboot.hardware=qcom '
                         'label="two  words" mixos.ui=off console=tty0')
        self.assertEqual(builder.mainline_command_line('earlyprintk=serial earlycon console=tty0'),
                         'console=tty0')

    def test_receipt_cannot_restore_the_hardware_uart_console(self):
        self.config.write_text(self.config.read_text() + "CONFIG_SERIAL_MSM_CONSOLE=y\n")
        with self.assertRaisesRegex(ValueError, "CONFIG_SERIAL_MSM_CONSOLE"):
            self.report()
        self.assertFalse((self.stage / "driver-config-report.json").exists())

    def test_receipt_cannot_drop_the_kernel_log_ring_or_virtual_console(self):
        for symbol in ("CONFIG_PRINTK", "CONFIG_VT", "CONFIG_VT_CONSOLE", "CONFIG_FRAMEBUFFER_CONSOLE"):
            with self.subTest(symbol=symbol):
                actual = {key: value for key, value in self.values.items() if key != symbol}
                self.config.write_text("".join(f"{key}={value}\n" for key, value in actual.items()))
                self.profile.write_text(json.dumps({**self.evidence, "required": actual}))
                with self.assertRaisesRegex(ValueError, symbol):
                    self.report()
                self.assertFalse((self.stage / "driver-config-report.json").exists())

    def test_kernel_only_export_is_self_contained_without_build_tree_or_source(self):
        source = self.root / "products"
        source.mkdir()
        def record(name, data):
            path = source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            return {"path": name, "sha256": hashlib.sha256(data).hexdigest()}
        report = {"schema": "diamond.alcatel9006w.kernel-build.v1", "arch": "arm",
                  "profile": "msm8916-mainline", "source": {"commit": "1" * 40},
                  "kernel": record("zImage", b"synthetic kernel fixture"),
                  "dt_image": record("dt.img", b"synthetic DT fixture"),
                  "config": record("kernel.config", self.config.read_bytes()),
                  "config_report": record("config-report.json", self.profile.read_bytes()),
                  "dt_report": record("dt-report.json", b"{}\n"),
                  "compiled_drivers": [{"name": "display", "config_symbol": "CONFIG_DRM_MSM",
                                        "config_value": "y", "status": "compiled",
                                        "object": record("evidence/drm.o", b"synthetic object fixture")}],
                  "modules": None}
        (source / "manifest.json").write_text(json.dumps(report))
        (source / "unrelated-build-cache").write_bytes(b"not a deliverable")
        package = self.root / "package"
        full_builder.export_kernel_products(source / "manifest.json", package, [source])
        products, exported = load_products(package / "kernel-build-manifest.json")
        self.assertEqual(exported, report)
        self.assertEqual(products["kernel"], package / "zImage")
        self.assertFalse((package / "unrelated-build-cache").exists())
        self.assertFalse((package / "boot.img").exists())
        self.assertIn("evidence/drm.o", (package / "SHA256SUMS").read_text())


if __name__ == "__main__":
    unittest.main()
