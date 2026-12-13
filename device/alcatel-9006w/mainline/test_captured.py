#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Protocol translation checks; optional integration against a real capture."""
from __future__ import annotations

import os
import importlib.util
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from captured import dcs_commands, generate, qcdt_image, stock_tree, validate_panel_power_dtb

build_spec = importlib.util.spec_from_file_location("diamond_mainline_build", Path(__file__).with_name("build.py"))
kernel_build = importlib.util.module_from_spec(build_spec)
build_spec.loader.exec_module(kernel_build)
def install_source(source, header, dtsi, **kwargs):
    return kernel_build.install_source(source, header, dtsi,
                                       "/* test generated boot-log profile */\n", **kwargs)
kernel_memory_span = kernel_build.kernel_memory_span


def packet(kind=0x15, last=1, channel=0, ack=0, delay=0, payload=b"\xb0\x03"):
    return struct.pack(">5BH", kind, last, channel, ack, delay, len(payload)) + payload


class Commands(unittest.TestCase):
    def test_parameter_write_is_preserved(self):
        self.assertEqual(dcs_commands(packet(delay=20)), [
            {"packet_type": 0x15, "bytes": [0xb0, 3], "delay_ms": 20}])

    def test_no_parameter_write_drops_only_padding(self):
        self.assertEqual(dcs_commands(packet(kind=5, payload=b"\x11\0", delay=150)), [
            {"packet_type": 5, "bytes": [0x11], "delay_ms": 150}])

    def test_packet_boundaries_are_retained(self):
        self.assertEqual(len(dcs_commands(packet() + packet(kind=5, payload=b"\x29\0"))), 2)

    def test_unsupported_packet_types_are_rejected(self):
        for kind in (0, 0x06, 0x29, 0x39):
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                dcs_commands(packet(kind=kind))

    def test_channel_or_readback_is_not_guessed(self):
        for options in ({"channel": 1}, {"ack": 1}, {"last": 2}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                dcs_commands(packet(**options))

    def test_truncation_is_rejected(self):
        source = packet()
        for length in range(len(source)):
            with self.subTest(length=length), self.assertRaises(ValueError):
                dcs_commands(source[:length])

    def test_parameter_lengths_are_bounded(self):
        for payload in (b"", b"\x11", b"\xb0\x03\x04"):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                dcs_commands(packet(payload=payload))

    def test_nonzero_padding_is_rejected(self):
        with self.assertRaises(ValueError):
            dcs_commands(packet(kind=5, payload=b"\x11\x01"))


class UserspaceABI(unittest.TestCase):
    def setUp(self):
        self.config = {symbol: "y" for symbol in (
            "CONFIG_ARM_THUMB", "CONFIG_KUSER_HELPERS", "CONFIG_COMPAT_32BIT_TIME")}
        self.symbols = {"sys_ni_syscall": 0xc003f560,
                        "sys_futex_time32": 0xc0080000,
                        "sys_nanosleep_time32": 0xc0081000,
                        "sys_clock_gettime32": 0xc0082000}

    def test_explicit_profile_retains_bundled_userspace_abi(self):
        config = kernel_build.settings(Path(__file__).with_name("pixi7.config").read_text())
        self.assertEqual(kernel_build.validate_userspace_abi(config)["required_options"], self.config)

    def test_arm64_profile_retains_armhf_compat_handlers(self):
        config = kernel_build.settings(kernel_build.board_config("arm64"))
        self.assertNotIn("CONFIG_ARM_THUMB", config)
        self.assertNotIn("CONFIG_ARM_QCOM_SPM_CPUIDLE", config)
        self.assertEqual(config["CONFIG_SQUASHFS_ZSTD"], "y")
        symbols = {"__arm64_" + k: v for k, v in self.symbols.items()}
        result = kernel_build.validate_userspace_abi(config, symbols)
        self.assertEqual(result["required_options"]["CONFIG_COMPAT"], "y")
        with self.assertRaisesRegex(ValueError, "CONFIG_COMPAT"):
            kernel_build.validate_userspace_abi(dict(config, CONFIG_COMPAT="n"), symbols)
        symbols["__arm64_sys_futex_time32"] = symbols["__arm64_sys_ni_syscall"]
        with self.assertRaisesRegex(ValueError, "ENOSYS"):
            kernel_build.validate_userspace_abi(config, symbols)

    def test_required_options_cannot_be_missing_disabled_or_modules(self):
        for symbol in self.config:
            for value in (None, "n", "m"):
                with self.subTest(symbol=symbol, value=value), self.assertRaisesRegex(ValueError, symbol):
                    config = dict(self.config)
                    config[symbol] = value
                    kernel_build.validate_userspace_abi(config)

    def test_time32_handlers_must_survive_the_final_link(self):
        for name in self.symbols:
            if name == "sys_ni_syscall":
                continue
            for value in (None, 0, self.symbols["sys_ni_syscall"]):
                with self.subTest(name=name, value=value), self.assertRaisesRegex(ValueError, name):
                    symbols = dict(self.symbols)
                    symbols[name] = value
                    kernel_build.validate_userspace_abi(self.config, symbols)

    def test_implemented_time32_handlers_are_recorded(self):
        report = kernel_build.validate_userspace_abi(self.config, self.symbols)
        self.assertEqual(report["linked_time32_handlers"], {
            name: address for name, address in self.symbols.items() if name != "sys_ni_syscall"})

    def test_missing_syscall_fallback_cannot_pass_validation(self):
        del self.symbols["sys_ni_syscall"]
        with self.assertRaisesRegex(ValueError, "sys_ni_syscall"):
            kernel_build.validate_userspace_abi(self.config, self.symbols)


class ManagedOverlay(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        for name in ("drivers/gpu/drm/panel/Kconfig", "drivers/gpu/drm/panel/Makefile", "arch/arm/boot/dts/qcom/Makefile",
                     "drivers/gpu/drm/msm/Kconfig", "drivers/gpu/drm/msm/Makefile",
                     "fs/pstore/Kconfig", "fs/pstore/Makefile",
                     "drivers/power/supply/Kconfig", "drivers/power/supply/Makefile",
                     "drivers/power/reset/Kconfig", "drivers/power/reset/Makefile"):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("# upstream content\n")

    def test_arm64_registers_native_dts_without_arm32_smp_wrapper(self):
        makefile = self.root / "arch/arm64/boot/dts/qcom/Makefile"
        makefile.parent.mkdir(parents=True)
        makefile.write_text("# upstream\n")
        for _ in range(2):
            install_source(self.root, "header\n", "data\n", arch="arm64")
        self.assertEqual(makefile.read_text().count(" += msm8916-alcatel-pixi7.dtb"), 1)
        self.assertNotIn("qcom-msm8916-smp", makefile.with_name("msm8916-alcatel-pixi7.dts").read_text())

    def test_idempotent_install(self):
        first = install_source(self.root, "/* header1 */\n", "/* dt1 */\n")
        receipt = (self.root / ".diamond-pixi7-managed.json").read_bytes()
        self.assertEqual(first, install_source(self.root, "/* header1 */\n", "/* dt1 */\n"))
        self.assertEqual(receipt, (self.root / ".diamond-pixi7-managed.json").read_bytes())

    def test_managed_update_is_allowed(self):
        install_source(self.root, "/* header1 */\n", "/* dt1 */\n")
        install_source(self.root, "/* header2 */\n", "/* dt2 */\n")
        self.assertEqual((self.root / "drivers/gpu/drm/panel/panel-diamond-hx8279a-data.h").read_text(), "/* header2 */\n")

    def test_managed_splash_dependency_upgrade_replaces_instead_of_duplicating(self):
        old = kernel_build.SPLASH_KCONFIG.replace("\tdepends on BACKLIGHT_CLASS_DEVICE=y\n", "")
        self.assertNotEqual(old, kernel_build.SPLASH_KCONFIG)
        with patch.object(kernel_build, "SPLASH_KCONFIG", old):
            install_source(self.root, "header\n", "dt\n")
        install_source(self.root, "header\n", "dt\n")
        config = (self.root / "drivers/gpu/drm/msm/Kconfig").read_text()
        self.assertEqual(config.count("config DRM_DIAMOND_PIXI7_SPLASH"), 1)
        self.assertIn(kernel_build.SPLASH_KCONFIG, config)

    def test_user_source_edit_is_preserved_before_any_write(self):
        install_source(self.root, "/* header1 */\n", "/* dt1 */\n")
        source = self.root / "drivers/gpu/drm/panel/panel-diamond-hx8279a.c"
        source.write_text(source.read_text() + "/* user edit */\n")
        receipt = (self.root / ".diamond-pixi7-managed.json").read_bytes()
        with self.assertRaisesRegex(ValueError, "preserved user file"):
            install_source(self.root, "/* header2 */\n", "/* dt2 */\n")
        self.assertTrue(source.read_text().endswith("/* user edit */\n"))
        self.assertEqual((self.root / "drivers/gpu/drm/panel/panel-diamond-hx8279a-data.h").read_text(), "/* header1 */\n")
        self.assertEqual(receipt, (self.root / ".diamond-pixi7-managed.json").read_bytes())

    def test_unowned_source_is_never_replaced(self):
        source = self.root / "drivers/gpu/drm/panel/panel-diamond-hx8279a.c"
        source.write_text("unowned source\n")
        with self.assertRaisesRegex(ValueError, "preserved user file"):
            install_source(self.root, "header\n", "dt\n")
        self.assertEqual(source.read_text(), "unowned source\n")
        self.assertFalse((self.root / "arch/arm/boot/dts/qcom/qcom-msm8916-alcatel-pixi7.dts").exists())

    def test_upstream_additions_preserve_surrounding_edits(self):
        install_source(self.root, "header\n", "dt\n")
        config = self.root / "drivers/gpu/drm/panel/Kconfig"
        config.write_text("# user comment\n" + config.read_text())
        install_source(self.root, "header\n", "dt\n")
        self.assertTrue(config.read_text().startswith("# user comment\n"))

    def test_conflicting_integration_is_preserved(self):
        config = self.root / "drivers/gpu/drm/panel/Kconfig"
        config.write_text("config DRM_PANEL_DIAMOND_HX8279A\n\tbool \"User implementation\"\n")
        with self.assertRaisesRegex(ValueError, "conflicting Diamond integration"):
            install_source(self.root, "header\n", "dt\n")
        self.assertIn("User implementation", config.read_text())
        self.assertFalse((self.root / "drivers/gpu/drm/panel/panel-diamond-hx8279a.c").exists())


class KernelMemory(unittest.TestCase):
    def setUp(self):
        self.symbols = {"_text": 0xc0008000, "_end": 0xc081eba0}
        self.addresses = {"kernel_address": 0x80008000, "ramdisk_address": 0x81000000}

    def test_memory_span_includes_end_of_bss(self):
        report = kernel_memory_span(self.symbols, self.addresses)
        self.assertEqual(report["memory_size_bytes"], 0x816ba0)
        self.assertEqual(report["physical_end"], 0x8081eba0)
        self.assertEqual(report["physical_start"], self.addresses["kernel_address"])
        self.assertEqual(report["source"], "vmlinux-symbols")

    def test_touching_ramdisk_boundary_is_allowed(self):
        self.symbols["_end"] = self.symbols["_text"] + 0xff8000
        self.assertEqual(kernel_memory_span(self.symbols, self.addresses)["physical_end"], 0x81000000)

    def test_one_byte_ramdisk_overlap_is_rejected(self):
        self.symbols["_end"] = self.symbols["_text"] + 0xff8001
        with self.assertRaisesRegex(ValueError, "overlaps"):
            kernel_memory_span(self.symbols, self.addresses)

    def test_same_start_is_an_overlap(self):
        self.addresses["ramdisk_address"] = self.addresses["kernel_address"]
        with self.assertRaisesRegex(ValueError, "overlaps"):
            kernel_memory_span(self.symbols, self.addresses)

    def test_lower_ramdisk_start_requires_final_packager_check(self):
        self.addresses["ramdisk_address"] = 0x80000000
        report = kernel_memory_span(self.symbols, self.addresses)
        self.assertEqual(report["ramdisk_address"], 0x80000000)

    def test_missing_or_invalid_addresses_are_rejected(self):
        for name in ("_text", "_end", "kernel_address", "ramdisk_address"):
            for value in (None, 0, -1, 0x100000000, True, "0xc0008000"):
                with self.subTest(name=name, value=value), self.assertRaisesRegex(ValueError, "bounded ARM32 address"):
                    symbols = dict(self.symbols)
                    addresses = dict(self.addresses)
                    (symbols if name.startswith("_") else addresses)[name] = value
                    kernel_memory_span(symbols, addresses)

    def test_empty_reversed_and_excessive_spans_are_rejected(self):
        for delta in (0, -1, 256 * 1024 * 1024 + 1):
            with self.subTest(delta=delta), self.assertRaisesRegex(ValueError, "span"):
                kernel_memory_span({"_text": 0xc0008000, "_end": 0xc0008000 + delta}, self.addresses)

    def test_physical_address_wrap_is_rejected(self):
        self.addresses["kernel_address"] = 0xfff00000
        with self.assertRaisesRegex(ValueError, "physical address space"):
            kernel_memory_span(self.symbols, self.addresses)


@unittest.skipUnless(os.environ.get("ALCATEL_TEST_STOCK_BOOT"), "set ALCATEL_TEST_STOCK_BOOT for captured-device checks")
class RealCapture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock = Path(os.environ["ALCATEL_TEST_STOCK_BOOT"]).read_bytes()

    def test_preferred_panel_uses_captured_commands(self):
        header, dtsi, report, _, entries = generate(self.stock)
        self.assertEqual(report["panel_variant"], "hx8279a")
        self.assertEqual(report["panel_name"], "HX8279A wsvga video mode dsi panel")
        self.assertIn('#define DIAMOND_HX_PANEL_NAME "' + report["panel_name"] + '"', header)
        self.assertEqual(report["panel_command_counts"], {"on": 11, "off": 2})
        self.assertEqual(report["panel_pixel_clock_hz"], 48153600)
        self.assertEqual(len(entries), 4)
        self.assertIn(".clock = 48154", header)
        self.assertIn("0x5500000", dtsi)
        self.assertEqual(report["unmanaged_panel_power_bias_pins"], [])
        self.assertEqual(report["panel_power_sequence"]["enable_after_regulators"], [
            {"gpio": 119, "physical_level": 1}, {"minimum_delay_us": 10000},
            {"gpio": 113, "physical_level": 1}, {"gpio": 114, "physical_level": 1},
            {"minimum_delay_us": 10000}])
        self.assertFalse(report["panel_power_sequence"]["hardware_validated"])
        self.assertFalse(report["panel_power_sequence"]["r14_black_screen_cause_proven"])
        self.assertTrue(report["panel_power_sequence"]["evidence_stock_boot_matches_input"])

    def test_boe_is_a_separate_captured_sequence(self):
        header, _, report, _, _ = generate(self.stock, "txd-boe")
        self.assertEqual(report["panel_name"], "HX8279A TXD BOE wsvga video mode dsi panel")
        self.assertIn('#define DIAMOND_HX_PANEL_NAME "' + report["panel_name"] + '"', header)
        self.assertEqual(report["panel_command_counts"]["on"], 211)
        self.assertIn("TXD BOE", header)
        self.assertFalse(report["live_bootloader_panel_selection_verified"])

    def test_unknown_variant_is_rejected(self):
        with self.assertRaises(ValueError):
            generate(self.stock, "unrelated-panel")

    def test_legacy_dtb_cannot_masquerade_as_mainline(self):
        meta, _, entries = stock_tree(self.stock)
        with self.assertRaises(ValueError):
            qcdt_image(entries[0]["dtb"], meta["page_size"], entries)

    @unittest.skipUnless(os.environ.get("ALCATEL_TEST_MAINLINE_DTB"), "set ALCATEL_TEST_MAINLINE_DTB for compiled-DT check")
    def test_compiled_mainline_selectors_survive_wrapping(self):
        meta, _, entries = stock_tree(self.stock)
        blob = Path(os.environ["ALCATEL_TEST_MAINLINE_DTB"]).read_bytes()
        image = qcdt_image(blob, meta["page_size"], entries)
        self.assertEqual(image[:12], b"QCDT" + struct.pack("<II", 3, 4))
        selectors = [struct.unpack_from("<10I", image, 12 + index * 40)[:8] for index in range(4)]
        self.assertEqual(selectors, sorted(entry["ids"] for entry in entries))


class CompiledPanelPower(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dtc = os.environ.get("ALCATEL_TEST_DTC") or shutil.which("dtc")
        cls.cpp = shutil.which("cpp")
        if not cls.dtc or not cls.cpp:
            raise unittest.SkipTest("provide cpp and set ALCATEL_TEST_DTC or install dtc")

    def compile(self, properties=None, *, copies=1, controller="qcom,msm8916-pinctrl"):
        if properties is None:
            properties = ("power-gpios = <&tlmm 119 0>;\n"
                          "bias-positive-gpios = <&tlmm 113 0>;\n"
                          "bias-negative-gpios = <&tlmm 114 0>;")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "fixture.dts"
            expanded = root / "fixture.expanded.dts"
            output = root / "fixture.dtb"
            panels = "\n".join('panel%d { compatible = "alcatel,9006w-hx8279a"; %s };'
                               % (index, properties) for index in range(copies))
            source.write_text('#define GPIO_ACTIVE_HIGH 0\n#define GPIO_ACTIVE_LOW 1\n'
                              '/dts-v1/; / { tlmm: gpio { compatible = "' + controller
                              + '"; gpio-controller; #gpio-cells = <2>; }; ' + panels + ' };\n')
            with expanded.open("wb") as stream:
                subprocess.run([self.cpp, "-P", "-x", "assembler-with-cpp", str(source)],
                               check=True, stdout=stream, stderr=subprocess.PIPE)
            subprocess.run([self.dtc, "-q", "-I", "dts", "-O", "dtb", "-o", str(output), str(expanded)],
                           check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            return output.read_bytes()

    def test_actual_board_expressions_have_the_captured_active_high_wiring(self):
        source = Path(__file__).with_name("msm8916-alcatel-pixi7.dts").read_text()
        properties = []
        for name in ("power-gpios", "bias-positive-gpios", "bias-negative-gpios"):
            expression = re.search(r"^\s*" + re.escape(name) + r"\s*=\s*[^;]+;", source, re.M)
            self.assertIsNotNone(expression, name)
            properties.append(expression.group(0))
        report = validate_panel_power_dtb(self.compile("\n".join(properties)))
        self.assertTrue(report["validated"])
        self.assertEqual(report["gpio_properties"], {
            "power-gpios": {"pin": 119, "flags": 0},
            "bias-positive-gpios": {"pin": 113, "flags": 0},
            "bias-negative-gpios": {"pin": 114, "flags": 0}})

    def test_missing_rail_inverted_polarity_or_wrong_pin_is_rejected(self):
        for name, pin in (("power-gpios", 119), ("bias-positive-gpios", 113), ("bias-negative-gpios", 114)):
            for replacement in ("", f"{name} = <&tlmm {pin} 1>;", f"{name} = <&tlmm 118 0>;"):
                properties = []
                for candidate, number in (("power-gpios", 119), ("bias-positive-gpios", 113), ("bias-negative-gpios", 114)):
                    properties.append(replacement if candidate == name else f"{candidate} = <&tlmm {number} 0>;")
                with self.subTest(name=name, replacement=replacement), self.assertRaisesRegex(ValueError, name):
                    validate_panel_power_dtb(self.compile("\n".join(properties)))

    def test_gpio_numbers_on_another_controller_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "TLMM GPIO controller"):
            validate_panel_power_dtb(self.compile(controller="qcom,pm8916-gpio"))

    def test_panel_selection_must_be_unique(self):
        for copies in (0, 2):
            with self.subTest(copies=copies), self.assertRaisesRegex(ValueError, "exactly one"):
                validate_panel_power_dtb(self.compile(copies=copies))


if __name__ == "__main__":
    unittest.main()
