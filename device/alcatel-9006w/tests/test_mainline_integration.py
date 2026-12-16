# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Validate kernel-profile boundaries and portable kernel-only exports."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import struct
import sys
import tempfile
import unittest

from test_build import builder, kernel, arm_stock
from boot_image import parse_stock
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
                 "SOUND", "SND", "SND_PROC_FS", "IIO", "INV_MPU6050_I2C", "KXCJK1013",
                 "PRINTK", "VT", "VT_CONSOLE", "DRM_DIAMOND_PIXI7_SPLASH", "ZLIB_INFLATE",
                 "PM_DEVFREQ", "DEVFREQ_GOV_SIMPLE_ONDEMAND", "DEVFREQ_THERMAL",
                 "FB_CORE", "FB_DEVICE", "DRM_FBDEV_EMULATION")
        self.values = {"CONFIG_" + name: "y" for name in names}
        # Keep the virtual console and kernel log ring without allowing fbcon
        # to replace the complete first-frame Microsoft splash on the panel.
        self.values["CONFIG_FRAMEBUFFER_CONSOLE"] = "n"
        self.values["CONFIG_SERIAL_MSM_CONSOLE"] = "n"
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

    def test_receipt_cannot_import_the_broken_gpu_devfreq_configuration(self):
        for symbol in ("CONFIG_PM_DEVFREQ", "CONFIG_DEVFREQ_GOV_SIMPLE_ONDEMAND", "CONFIG_DEVFREQ_THERMAL"):
            for setting in (None, "n", "m"):
                with self.subTest(symbol=symbol, setting=setting):
                    actual = dict(self.values)
                    if setting is None:
                        actual.pop(symbol)
                    else:
                        actual[symbol] = setting
                    self.config.write_text("".join(f"{key}={value}\n" for key, value in actual.items()))
                    self.profile.write_text(json.dumps({**self.evidence, "required": actual}))
                    with self.assertRaisesRegex(ValueError, symbol):
                        self.report()
                    self.assertFalse((self.stage / "driver-config-report.json").exists())

    def test_mainline_report_cannot_describe_an_observed_stock_kernel(self):
        with self.assertRaisesRegex(ValueError, "source-built"):
            builder.write_driver_report(self.stage, self.image, "captured-stock", self.config,
                                        mainline_config_report=self.profile)

    def test_receipt_cannot_drop_the_dashboard_framebuffer_device(self):
        for symbol in ("CONFIG_FB_CORE", "CONFIG_FB_DEVICE", "CONFIG_DRM_FBDEV_EMULATION"):
            with self.subTest(symbol=symbol):
                actual = dict(self.values)
                actual.pop(symbol)
                self.config.write_text("".join(f"{key}={value}\n" for key, value in actual.items()))
                self.profile.write_text(json.dumps({**self.evidence, "required": actual}))
                with self.assertRaisesRegex(ValueError, symbol):
                    self.report()
                self.assertFalse((self.stage / "driver-config-report.json").exists())

    def test_receipt_cannot_drop_the_apcs_pll_provider(self):
        self.evidence["required"].pop("CONFIG_QCOM_A53PLL")
        self.profile.write_text(json.dumps(self.evidence))
        self.config.write_text(self.config.read_text().replace(
            "CONFIG_QCOM_A53PLL=y", "# CONFIG_QCOM_A53PLL is not set"))
        with self.assertRaisesRegex(ValueError, "CONFIG_QCOM_A53PLL"):
            self.report()
        self.assertFalse((self.stage / "driver-config-report.json").exists())

    def test_mainline_default_console_does_not_activate_the_inert_stock_uart_token(self):
        self.assertEqual(builder.mainline_command_line("console=ttyHSL0,115200,n8 androidboot.hardware=qcom diamond.ui=off"),
                         "androidboot.hardware=qcom diamond.ui=off console=tty0")
        self.assertEqual(builder.mainline_command_line("console=tty0 quiet"), "console=tty0 quiet")
        self.assertEqual(builder.mainline_command_line("quiet"), "quiet console=tty0")
        self.assertEqual(builder.mainline_command_line("console=ttyMSM0,115200n8"), "console=tty0")

    def test_mainline_console_adaptation_removes_early_uart_writers_and_preserves_values(self):
        source = ('earlyprintk console=ttyHSL0,115200,n8 earlycon=msm_serial_dm,0x78b0000 '
                  'androidboot.console=ttyHSL0 androidboot.hardware=qcom '
                  'label="two  words" diamond.ui=off console=ttyMSM1,9600n8')
        self.assertEqual(builder.mainline_command_line(source),
                         'androidboot.console=ttyHSL0 androidboot.hardware=qcom '
                         'label="two  words" diamond.ui=off console=tty0')
        self.assertEqual(builder.mainline_command_line('earlyprintk=serial earlycon console=tty0'),
                         'console=tty0')

    def test_mainline_translates_the_captured_shallow_idle_policy(self):
        source = ('console=ttyHSL0,115200,n8 androidboot.hardware=qcom '
                  'lpm_levels.sleep_disabled=1 androidboot.bootloader=L3B3I0I0BQ00')
        self.assertEqual(builder.mainline_command_line(source),
                         'androidboot.hardware=qcom lpm_levels.sleep_disabled=1 '
                         'androidboot.bootloader=L3B3I0I0BQ00 console=tty0 cpuidle.off=1')

    def test_mainline_accepts_the_actual_stock_bool_spellings_and_quotes(self):
        for argument in ('lpm_levels.sleep_disabled', 'lpm_levels.sleep_disabled=1',
                         'lpm_levels.sleep_disabled=y', 'lpm_levels.sleep_disabled=Y',
                         'lpm_levels.sleep_disabled=yes', 'lpm_levels.sleep_disabled=YES',
                         'lpm_levels.sleep_disabled="1"', '"lpm_levels.sleep_disabled=Y"',
                         'lpm-levels.sleep-disabled=1'):
            with self.subTest(argument=argument):
                self.assertEqual(builder.mainline_command_line(argument),
                                 argument + ' console=tty0 cpuidle.off=1')

    def test_mainline_does_not_disable_idle_for_false_or_absent_stock_policy(self):
        for source in ('quiet', 'lpm_levels.sleep_disabled=0', 'lpm_levels.sleep_disabled=n',
                       'lpm_levels.sleep_disabled=N', 'lpm_levels.sleep_disabled=no',
                       'lpm_levels.sleep_disabled=NO', 'lpm_levels.sleep_disabled="0"'):
            with self.subTest(source=source):
                self.assertEqual(builder.mainline_command_line(source), source + ' console=tty0')

    def test_mainline_uses_the_last_effective_stock_idle_value(self):
        false_last = 'lpm_levels.sleep_disabled=1 lpm_levels.sleep_disabled=0'
        true_last = 'lpm_levels.sleep_disabled=0 lpm_levels.sleep_disabled="yes"'
        self.assertEqual(builder.mainline_command_line(false_last), false_last + ' console=tty0')
        self.assertEqual(builder.mainline_command_line(true_last),
                         true_last + ' console=tty0 cpuidle.off=1')
        # The recovered vendor parser reads the first byte, not a generic
        # Python/shell boolean vocabulary or a complete string comparison.
        self.assertEqual(builder.mainline_command_line('lpm_levels.sleep_disabled=1suffix'),
                         'lpm_levels.sleep_disabled=1suffix console=tty0 cpuidle.off=1')
        self.assertEqual(builder.mainline_command_line('lpm_levels.sleep_disabled=0suffix'),
                         'lpm_levels.sleep_disabled=0suffix console=tty0')

    def test_mainline_rejects_ambiguous_stock_idle_values(self):
        for value in ('', '2', 'true', 'false', 'on', 'off', '""', '" 1"'):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'stock kernel accepts'):
                builder.mainline_command_line('lpm_levels.sleep_disabled=' + value)
        with self.assertRaisesRegex(ValueError, 'stock kernel accepts'):
            builder.mainline_command_line('lpm_levels.sleep_disabled=1 '
                                         'lpm_levels.sleep_disabled=maybe '
                                         'lpm_levels.sleep_disabled=0')

    def test_mainline_captured_shallow_policy_resolves_conflicting_upstream_tokens(self):
        source = ('cpuidle.off=0 lpm_levels.sleep_disabled=1 cpuidle.off="0" '
                  '"cpuidle.off=1" label="two  words"')
        expected = ('lpm_levels.sleep_disabled=1 label="two  words" '
                    'console=tty0 cpuidle.off=1')
        self.assertEqual(builder.mainline_command_line(source), expected)
        self.assertEqual(builder.mainline_command_line(expected), expected)

    def test_mainline_false_policy_preserves_existing_upstream_idle_selection(self):
        for source in ('cpuidle.off=0', 'cpuidle.off=1',
                       'lpm_levels.sleep_disabled=0 cpuidle.off=1',
                       'cpuidle.off=0 lpm_levels.sleep_disabled=1 lpm_levels.sleep_disabled=n'):
            with self.subTest(source=source):
                self.assertEqual(builder.mainline_command_line(source), source + ' console=tty0')

    def test_mainline_idle_translation_preserves_unrelated_values_and_init_arguments(self):
        source = 'label="lpm_levels.sleep_disabled=1 and two  words" unknown.flag=keep'
        self.assertEqual(builder.mainline_command_line(source), source + ' console=tty0')
        self.assertEqual(builder.mainline_command_line('quiet -- lpm_levels.sleep_disabled=1'),
                         'quiet console=tty0 -- lpm_levels.sleep_disabled=1')
        self.assertEqual(builder.mainline_command_line('lpm_levels.sleep_disabled=1 -- '
                                                     'cpuidle.off=0 console=ttyMSM0 earlycon'),
                         'lpm_levels.sleep_disabled=1 console=tty0 cpuidle.off=1 -- '
                         'cpuidle.off=0 console=ttyMSM0 earlycon')

    def test_arm64_model_repack_checks_compat_and_image_memory(self):
        from boot_image import pixi7_arm64_layout, build_image_from_model
        from device_profile import DEFAULT, binding, boot_metadata, load_device
        from kernel_products import ARM64_REQUIRED, ARM32_REQUIRED
        model = load_device(DEFAULT)
        original = boot_metadata(model)
        raw = bytearray(kernel())
        struct.pack_into("<QQQ", raw, 8, 0x80000, 0x1200000, 0xa)
        layout, span = pixi7_arm64_layout(original, raw)
        self.assertEqual(original["kernel_address"], 0x80008000)
        self.assertEqual(layout["kernel_address"], 0x80280000)
        for offset, size, flags in ((1, 4096, 2), (0, 0, 2), (0, 4096, 3), (0, 0x3000000, 2)):
            bad = bytearray(raw)
            struct.pack_into("<QQQ", bad, 8, offset, size, flags)
            with self.assertRaises(ValueError):
                pixi7_arm64_layout(original, bad)
        dt = bytearray(104)
        struct.pack_into("<4sII", dt, 0, b"QCDT", 3, 1)
        struct.pack_into("<II", dt, 44, 64, 40)
        struct.pack_into(">II", dt, 64, 0xD00DFEED, 40)
        with self.assertRaisesRegex(ValueError, "architecture"):
            build_image_from_model(model, raw, b"ramdisk", dt, 32768)

        values = {k: v for k, v in self.values.items() if k not in ARM32_REQUIRED}
        values.update(dict.fromkeys(ARM64_REQUIRED, "y"))
        def record(name, data):
            (self.root / name).write_bytes(data)
            return {"path": name, "sha256": hashlib.sha256(data).hexdigest()}
        manifest = {"schema": "diamond.alcatel9006w.kernel-build.v1", "arch": "arm64",
                    "profile": "msm8916-mainline", "source": {"commit": "1" * 40},
                    **binding(DEFAULT), "stock_boot_sha256": model["provenance"]["stock_boot_sha256"],
                    "kernel": record("Image", raw), "dt_image": record("dt.img", dt),
                    "kernel_memory": span, "config": record("config", "".join(f"{k}={v}\n" for k, v in values.items()).encode()),
                    "config_report": record("report", json.dumps(dict(self.evidence, required=values)).encode()),
                    "compiled_drivers": [{"name": "display", "config_symbol": "CONFIG_DRM_MSM",
                                          "config_value": "y", "status": "compiled",
                                          "object": record("drm.o", b"fixture")}], "modules": None}
        manifest_path = self.root / "manifest.json"
        ramdisk = self.root / "ramdisk"
        ramdisk.write_bytes(b"fixture")
        output = self.root / "out/boot.img"
        def pack():
            manifest_path.write_text(json.dumps(manifest))
            return subprocess.run([sys.executable, str(builder.HERE / "build.py"), "--device", str(DEFAULT),
                                   "--input-dir", str(self.root / "inputs"), "--kernel-build-manifest", str(manifest_path),
                                   "--ramdisk", str(ramdisk), "--stage", str(self.stage), "--output", str(output)],
                                  capture_output=True, text=True,
                                  env={k: v for k, v in os.environ.items() if not k.startswith("ALCATEL_")})
        result = pack()
        self.assertEqual(result.returncode, 0, result.stderr)
        parsed = parse_stock(output.read_bytes())
        for key in ("kernel_arch", "kernel_address", "ramdisk_address", "tags_address", "dt_version"):
            self.assertEqual(parsed[key], layout[key])

        # The board worker generates the GPT plan from this exact boot image and receipt.
        generator = full_builder.module("arm64_rawprogram", "generate-gpt-rawprogram.py")
        plan = output.with_name("rawprogram0.xml")
        xml, provenance = generator.make_rawprogram(DEFAULT, output, plan)
        self.assertIn(b'label="boot"', xml)
        self.assertEqual(provenance["entries"][0]["start_sector"], 400480)
        receipt = output.with_suffix(".img.json")
        report = json.loads(receipt.read_text())
        report["inputs"]["kernel_memory"] = dict(span, memory_size_bytes=10)
        receipt.write_text(json.dumps(report))
        with self.assertRaisesRegex(ValueError, "memory span"):
            generator.make_rawprogram(DEFAULT, output, plan)
        report["inputs"]["kernel_memory"] = span
        image = bytearray(output.read_bytes())
        struct.pack_into("<I", image, 12, original["kernel_address"])
        output.write_bytes(image)
        report["sha256"] = hashlib.sha256(image).hexdigest()
        receipt.write_text(json.dumps(report))
        with self.assertRaisesRegex(ValueError, "kernel_address"):
            generator.make_rawprogram(DEFAULT, output, plan)

        manifest["kernel_memory"] = dict(span, memory_size_bytes=10)
        self.assertIn("memory span", pack().stderr)
        manifest["kernel_memory"] = span
        manifest["config"] = record("config", (self.root / "config").read_bytes().replace(b"CONFIG_COMPAT=y", b"CONFIG_COMPAT=n"))
        self.assertIn("CONFIG_COMPAT", pack().stderr)

    def test_mainline_packaging_adapts_defaults_but_preserves_complete_cmdline_overrides(self):
        inputs = self.root / 'inputs'
        inputs.mkdir()
        stock = bytearray(arm_stock())
        captured = 'console=ttyHSL0,115200,n8 lpm_levels.sleep_disabled=1'
        stock[64:576] = captured.encode().ljust(512, b'\0')
        stock = bytes(stock)
        (inputs / 'stock-boot.img').write_bytes(stock)
        metadata = parse_stock(stock)
        products = self.root / 'products'
        products.mkdir()
        def record(name, data):
            (products / name).write_bytes(data)
            return {'path': name, 'sha256': hashlib.sha256(data).hexdigest()}
        manifest = {'schema': 'diamond.alcatel9006w.kernel-build.v1', 'arch': 'arm',
                    'profile': 'msm8916-mainline', 'source': {'commit': '1' * 40},
                    'stock_boot_sha256': hashlib.sha256(stock).hexdigest(),
                    'kernel': record('zImage', stock[2048:2176]),
                    'dt_image': record('dt.img', stock[metadata['dt_offset']:
                                                     metadata['dt_offset'] + metadata['dt_size']]),
                    'config': record('kernel.config', self.config.read_bytes()),
                    'config_report': record('config-report.json', self.profile.read_bytes()),
                    'kernel_memory': {'source': 'vmlinux-symbols', 'memory_size_bytes': 128,
                                      'physical_start': metadata['kernel_address'],
                                      'physical_end': metadata['kernel_address'] + 128,
                                      'ramdisk_address': metadata['ramdisk_address']},
                    'compiled_drivers': [{'name': 'display', 'config_symbol': 'CONFIG_DRM_MSM',
                                          'config_value': 'y', 'status': 'compiled',
                                          'object': record('drm.o', b'synthetic object fixture')}],
                    'modules': None}
        (products / 'manifest.json').write_text(json.dumps(manifest))
        ramdisk = self.root / 'ramdisk'
        ramdisk.write_bytes(b'synthetic prepared ramdisk fixture')
        environment = {key: value for key, value in os.environ.items() if not key.startswith('ALCATEL_')}
        cases = ((None, 'lpm_levels.sleep_disabled=1 console=tty0 cpuidle.off=1'),
                 ('console=ttyMSM0 cpuidle.off=0 lpm_levels.sleep_disabled=invalid',
                  'console=ttyMSM0 cpuidle.off=0 lpm_levels.sleep_disabled=invalid'),
                 ('', ''),
                 ('fw_devlink=on', 'fw_devlink=on'),
                 ('fw_devlink=off fw_devlink=rpm', 'fw_devlink=off fw_devlink=rpm'),
                 ('fw_devlink=off', None), ('fw_devlink=permissive', None),
                 ('quiet\tfw_devlink=off', None))
        for index, (override, expected) in enumerate(cases):
            with self.subTest(override=override):
                output = self.root / f'case-{index}/boot.img'
                command = [sys.executable, str(builder.HERE / 'build.py'),
                           '--input-dir', str(inputs), '--kernel-build-manifest', str(products / 'manifest.json'),
                           '--ramdisk', str(ramdisk), '--partition-size', '32768',
                           '--stage', str(self.root / f'stage-{index}'), '--output', str(output)]
                if override is not None:
                    command += ['--cmdline', override]
                result = subprocess.run(command, capture_output=True, text=True, env=environment)
                if expected is None:
                    self.assertNotEqual(result.returncode, 0, result.stdout)
                    self.assertIn('backlight supplier ordering', result.stderr)
                    self.assertFalse(output.exists())
                    continue
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(parse_stock(output.read_bytes())['cmdline'], expected)
        # The same gate must see inherited stock arguments, not only an
        # explicit --cmdline. An explicit valid override still replaces them.
        unsafe_stock = bytearray(stock)
        unsafe_stock[64:576] = b'quiet fw_devlink=off'.ljust(512, b'\0')
        (inputs / 'stock-boot.img').write_bytes(unsafe_stock)
        manifest['stock_boot_sha256'] = hashlib.sha256(unsafe_stock).hexdigest()
        (products / 'manifest.json').write_text(json.dumps(manifest))
        command = [sys.executable, str(builder.HERE / 'build.py'),
                   '--input-dir', str(inputs), '--kernel-build-manifest', str(products / 'manifest.json'),
                   '--ramdisk', str(ramdisk), '--partition-size', '32768',
                   '--stage', str(self.root / 'stage-inherited'),
                   '--output', str(self.root / 'inherited/boot.img')]
        result = subprocess.run(command, capture_output=True, text=True, env=environment)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn('backlight supplier ordering', result.stderr)
        self.assertFalse((self.root / 'inherited/boot.img').exists())
        command += ['--cmdline', 'fw_devlink=on']
        result = subprocess.run(command, capture_output=True, text=True, env=environment)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(parse_stock((self.root / 'inherited/boot.img').read_bytes())['cmdline'], 'fw_devlink=on')

    def test_receipt_cannot_restore_the_hardware_uart_console(self):
        self.config.write_text(self.config.read_text() + "CONFIG_SERIAL_MSM_CONSOLE=y\n")
        with self.assertRaisesRegex(ValueError, "CONFIG_SERIAL_MSM_CONSOLE"):
            self.report()
        self.assertFalse((self.stage / "driver-config-report.json").exists())

    def test_receipt_cannot_drop_the_kernel_log_ring_or_virtual_console(self):
        for symbol in ("CONFIG_PRINTK", "CONFIG_VT", "CONFIG_VT_CONSOLE"):
            with self.subTest(symbol=symbol):
                actual = {key: value for key, value in self.values.items() if key != symbol}
                self.config.write_text("".join(f"{key}={value}\n" for key, value in actual.items()))
                self.profile.write_text(json.dumps({**self.evidence, "required": actual}))
                with self.assertRaisesRegex(ValueError, symbol):
                    self.report()
                self.assertFalse((self.stage / "driver-config-report.json").exists())

    def test_receipt_cannot_restore_the_framebuffer_console_over_the_splash(self):
        actual = {**self.values, "CONFIG_FRAMEBUFFER_CONSOLE": "y"}
        self.config.write_text("".join(f"{key}={value}\n" for key, value in actual.items()))
        # A self-consistent older receipt must not bypass the current runtime
        # requirement that the kernel splash, rather than fbcon, owns fb0.
        self.profile.write_text(json.dumps({**self.evidence, "required": actual}))
        with self.assertRaisesRegex(ValueError, "CONFIG_FRAMEBUFFER_CONSOLE"):
            self.report()
        self.assertFalse((self.stage / "driver-config-report.json").exists())

    def test_receipt_cannot_drop_audio_orientation_or_initial_splash_support(self):
        for symbol in ("CONFIG_SOUND", "CONFIG_SND", "CONFIG_SND_PROC_FS", "CONFIG_IIO",
                       "CONFIG_INV_MPU6050_I2C", "CONFIG_KXCJK1013",
                       "CONFIG_DRM_DIAMOND_PIXI7_SPLASH", "CONFIG_ZLIB_INFLATE"):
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
