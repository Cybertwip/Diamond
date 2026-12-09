#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Compile console selections and reject UART activation before publication.

ALCATEL_TEST_DTC selects native dtc. ALCATEL_TEST_MAINLINE_DTB optionally points
at the actual compiled board DT. These tests never access a tablet or USB.
"""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("diamond_console_policy_build", HERE / "build.py")
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)


def dts_block(source: str, marker: str) -> str:
    start = source.index(marker)
    opening = source.index("{", start)
    depth = 1
    end = opening + 1
    while depth:
        depth += (source[end] == "{") - (source[end] == "}")
        end += 1
    return source[start:end] + ";"


class ConsolePolicyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dtc = os.environ.get("ALCATEL_TEST_DTC") or shutil.which("dtc")
        if not cls.dtc:
            raise unittest.SkipTest("set ALCATEL_TEST_DTC or install dtc")

    def compile(self, *, chosen="", aliases="", status='status = "disabled";',
                compatible="qcom,msm-uartdm", keep_chosen=True, overlay="") -> bytes:
        source = '/dts-v1/; / { #address-cells = <1>; #size-cells = <1>;'
        source += "aliases { " + aliases + " };"
        if keep_chosen:
            source += "chosen { " + chosen + " };"
        source += ('soc@0 { #address-cells = <1>; #size-cells = <1>; ranges;'
                   'blsp_uart2: serial@78b0000 { reg = <0x078b0000 0x200>;'
                   f'compatible = "{compatible}"; {status}'
                   '}; sdhc_1: mmc@1 { reg = <1 1>; }; '
                   'sdhc_2: mmc@2 { reg = <2 1>; }; }; };\n' + overlay)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dts, dtb = root / "console.dts", root / "console.dtb"
            dts.write_text(source)
            subprocess.run([self.dtc, "-q", "-I", "dts", "-O", "dtb", "-o", str(dtb), str(dts)],
                           check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            return dtb.read_bytes()

    def test_compiled_board_overrides_remove_inherited_uart_selections(self):
        source = (HERE / "msm8916-alcatel-pixi7.dts").read_text()
        # Compile the production overlay blocks against a fixture that starts
        # with both supported stdout properties, an alias, and an active UART.
        overlay = ("/ { " + dts_block(source, "aliases {") + " "
                   + dts_block(source, "chosen {") + " };\n"
                   + dts_block(source, "&blsp_uart2 {"))
        compiled = self.compile(chosen='stdout-path = "serial0:115200n8"; '
                                       'linux,stdout-path = "serial0:115200n8";',
                                aliases="serial0 = &blsp_uart2;",
                                status='status = "okay";', overlay=overlay)
        report = builder.validate_console_dtb(compiled)
        self.assertTrue(report["chosen_retained"])
        self.assertIsNone(report["stdout_path"])
        self.assertIsNone(report["serial0_alias"])
        self.assertEqual(report["uart2_status"], "disabled")
        self.assertFalse(report["physical_boot_verified"])

    def test_either_stdout_property_is_rejected(self):
        for name in ("stdout-path", "linux,stdout-path"):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "stdout console"):
                builder.validate_console_dtb(self.compile(chosen=f'{name} = "serial0:115200n8";'))

    def test_debug_alias_is_rejected_even_without_stdout(self):
        with self.assertRaisesRegex(ValueError, "serial0 debug-console alias"):
            builder.validate_console_dtb(self.compile(aliases="serial0 = &blsp_uart2;"))

    def test_missing_status_is_not_accepted_as_disabled(self):
        for status in ("", 'status = "okay";', 'status = "ok";'):
            with self.subTest(status=status), self.assertRaisesRegex(ValueError, "UART2 disabled"):
                builder.validate_console_dtb(self.compile(status=status))

    def test_disabled_unrelated_node_does_not_replace_the_uart(self):
        with self.assertRaisesRegex(ValueError, "UART2 disabled"):
            builder.validate_console_dtb(self.compile(compatible="unrelated,device"))

    def test_chosen_is_retained_for_bootloader_fixups(self):
        with self.assertRaisesRegex(ValueError, "retain /chosen"):
            builder.validate_console_dtb(self.compile(keep_chosen=False))

    @unittest.skipUnless(os.environ.get("ALCATEL_TEST_MAINLINE_DTB"),
                         "set ALCATEL_TEST_MAINLINE_DTB for the actual compiled board")
    def test_actual_compiled_mainline_dtb(self):
        report = builder.validate_console_dtb(Path(os.environ["ALCATEL_TEST_MAINLINE_DTB"]).read_bytes())
        self.assertEqual(report["uart2_status"], "disabled")
        self.assertTrue(report["chosen_retained"])


if __name__ == "__main__":
    unittest.main()
