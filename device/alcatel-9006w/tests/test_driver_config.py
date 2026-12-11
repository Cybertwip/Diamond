# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
import contextlib
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

from test_build import ROOT, builder, busybox, capture_inputs, kernel


class DriverProfileTests(unittest.TestCase):
    def test_profile_matches_real_pinned_kconfig_validation(self):
        # This fixture contains the pinned Kconfig results, not a current
        # kernel compilation or a claim about hardware.
        fixture = Path(__file__).with_name("fixtures") / "kconfig-resolved.json"
        expected = json.loads(fixture.read_text())
        mapping = json.loads((ROOT / "linux/driver-map.json").read_text())
        self.assertEqual(expected["kernel_revision"], mapping["source"]["revision"])
        requested = {}
        for filename, digest in expected["fragment_sha256"].items():
            path = ROOT / "linux" / filename
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), digest,
                             "Fragment changed; rerun pinned kernel defconfig/olddefconfig validation")
            requested.update(builder.config_values(path.read_text()))
        self.assertEqual(len(requested), 66)
        self.assertEqual(set(requested), set(expected["resolved"]))
        for symbol, value in requested.items():
            resolved, *definitions = expected["resolved"][symbol]
            self.assertEqual(resolved, value)
            self.assertTrue(definitions)

    def test_missing_modem_transport_prevents_a_verified_driver_report(self):
        with tempfile.TemporaryDirectory() as directory:
            stage = Path(directory)
            config = stage / "kernel.config"
            config.write_text("")
            builder.merge_device_config(config)
            config.write_text(config.read_text().replace("CONFIG_MSM_PIL_MSS_QDSP6V5=y", "# CONFIG_MSM_PIL_MSS_QDSP6V5 is not set"))
            image = stage / "zImage"
            image.write_bytes(kernel())
            with self.assertRaisesRegex(ValueError, "CONFIG_MSM_PIL_MSS_QDSP6V5"):
                builder.write_driver_report(stage, image, "vendor-source", config)
            self.assertFalse((stage / "driver-config-report.json").exists())

    def test_stock_report_does_not_reuse_stale_source_configuration(self):
        with tempfile.TemporaryDirectory() as directory:
            stage = Path(directory)
            config = stage / "kernel.config"
            config.write_text("")
            builder.merge_device_config(config)
            image = stage / "zImage"
            image.write_bytes(kernel())
            report = builder.write_driver_report(stage, image, "captured-stock")
            self.assertFalse(report["configuration_validated"])
            self.assertFalse(report["telephony"]["kernel_configuration_validated"])
            self.assertEqual(report["fragments_applied"], [])
            self.assertIsNone(report["features"]["modem_boot"]["symbols"]["CONFIG_MSM_PIL_MSS_QDSP6V5"])

    def test_embedded_stock_config_is_observed_without_claiming_fragment_conformance(self):
        with tempfile.TemporaryDirectory() as directory:
            stage = Path(directory)
            image = stage / "zImage"
            image.write_bytes(kernel())
            observed = stage / "observed-kernel.config"
            observed.write_text("CONFIG_ARM=y\n# CONFIG_DEVTMPFS is not set\n"
                                "# CONFIG_SERIAL_MSM_HSL is not set\nCONFIG_USB_F_ACM=y\n"
                                "CONFIG_MSM_PIL_MSS_QDSP6V5=y\n")
            report = builder.write_driver_report(stage, image, "captured-stock", observed_config=observed)
            self.assertTrue(report["configuration_available"])
            self.assertEqual(report["configuration_source"], "embedded-ikconfig")
            self.assertFalse(report["configuration_validated"])
            self.assertEqual(report["fragments_applied"], [])
            self.assertEqual(report["diagnostic_runtime"]["CONFIG_DEVTMPFS"], "n")
            self.assertEqual(report["diagnostic_runtime"]["CONFIG_USB_F_ACM"], "y")
            self.assertEqual(report["features"]["modem_boot"]["symbols"]["CONFIG_MSM_PIL_MSS_QDSP6V5"], "y")
            self.assertTrue(report["telephony"]["kernel_configuration_available"])
            self.assertFalse(report["telephony"]["kernel_configuration_validated"])
            self.assertFalse(report["telephony"]["userspace_stack_included"])

    def test_source_module_outputs_enter_only_the_matching_runtime_build(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            inputs = root / "firmware/alcatel-9006w"
            inputs.mkdir(parents=True)
            capture_inputs(inputs)
            source = root / "kernel-source"
            source.mkdir()
            (source / "Makefile").write_text("# synthetic build fixture\n")
            defconfig = source / "arch/arm64/configs/cyanogenmod_9006W_defconfig"
            defconfig.parent.mkdir(parents=True)
            defconfig.write_text("CONFIG_ARM64=y\n")
            stage = root / "build/stage/alcatel-9006w"
            stale = stage / "modules/old/kernel/stale.ko"
            stale.parent.mkdir(parents=True)
            stale.write_bytes(b"STALE MODULE")

            def fake_build(args, target):
                # This checks packaging of a successful source builder result,
                # without pretending to compile a real kernel in the unit test.
                image = target / "Image"
                image.write_bytes(kernel())
                config = target / "kernel.config"
                config.write_text("CONFIG_ARM64=y\n")
                builder.merge_device_config(config)
                modules = target / "modules-new/lib/modules"
                module = modules / "3.10-test/kernel/matching.ko"
                module.parent.mkdir(parents=True)
                module.write_bytes(b"MATCHING MODULE")
                args.modules_directory = modules
                return image

            from test_adaptation import qcdt
            dt = inputs / "dt.img"
            dt.write_bytes(qcdt())
            env = {key: value for key, value in os.environ.items() if not key.startswith("ALCATEL_")}
            with mock.patch.object(builder, "REPO", root), mock.patch.object(builder, "build_kernel", fake_build), \
                    mock.patch.object(sys, "argv", ["build.py", "--kernel-source", str(source)]), \
                    mock.patch.dict(os.environ, env, clear=True), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(builder.main(), 0)
            runtime = gzip.decompress((stage / "initramfs.cpio.gz").read_bytes())
            self.assertIn(b"MATCHING MODULE", runtime)
            self.assertNotIn(b"STALE MODULE", runtime)
            report = json.loads((stage / "driver-config-report.json").read_text())
            self.assertTrue(report["configuration_validated"])
            self.assertEqual(report["features"]["modem_boot"]["symbols"]["CONFIG_MSM_PIL_MSS_QDSP6V5"], "y")
            self.assertFalse(report["telephony"]["userspace_stack_included"])
            metadata = json.loads((root / "build/package/arm64/alcatel-pixi7/boot.img.json").read_text())
            self.assertTrue(metadata["drivers"]["modules_packaged"])


if __name__ == "__main__":
    unittest.main()
