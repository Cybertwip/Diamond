#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Reject console-only kernels and prove the dashboard's fbdev device ABI.

Set ALCATEL_TEST_FBDEV_PRODUCTS to a real kernel manifest for embedded-config,
hashed-object and final-vmlinux checks. No test opens a display or USB device.
"""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import unittest

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("diamond_framebuffer_build", HERE / "build.py")
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)

from kernel_products import load_products


class FramebufferDeviceTests(unittest.TestCase):
    def setUp(self):
        self.config = {name: "y" for name in builder.MAINLINE_FBDEV_REQUIRED}
        self.config["CONFIG_FRAMEBUFFER_CONSOLE"] = "y"
        self.functions = {"fb_register_chrdev": 0xC0812340,
                          "fb_device_create": 0xC0813370}

    def test_console_and_drm_emulation_without_character_driver_are_rejected(self):
        # This is the meaningful r19 failure: fbcon works but userspace cannot
        # open a framebuffer because the entire character driver is absent.
        config = dict(self.config, CONFIG_FB_DEVICE="n", CONFIG_FB="y")
        with self.assertRaisesRegex(ValueError, "CONFIG_FB_DEVICE"):
            builder.validate_framebuffer_device(config)

    def test_each_required_option_must_be_built_in(self):
        for name in builder.MAINLINE_FBDEV_REQUIRED:
            for value in (None, "n", "m"):
                with self.subTest(name=name, value=value):
                    config = dict(self.config)
                    if value is None:
                        config.pop(name)
                    else:
                        config[name] = value
                    with self.assertRaisesRegex(ValueError, name):
                        builder.validate_framebuffer_device(config)

    def test_resolved_configuration_and_linked_functions_are_reported_separately(self):
        report = builder.validate_framebuffer_device(self.config)
        self.assertEqual(report["required_options"],
                         {name: "y" for name in builder.MAINLINE_FBDEV_REQUIRED})
        self.assertNotIn("linked_device_functions", report)
        report = builder.validate_framebuffer_device(self.config, self.functions)
        self.assertEqual(report["linked_device_functions"], self.functions)

    def test_arbitrary_fb_symbols_do_not_replace_device_registration(self):
        for name in self.functions:
            with self.subTest(name=name):
                functions = {**self.functions, "register_framebuffer": 0xC0801234,
                             "fbcon_init": 0xC0802234}
                functions.pop(name)
                with self.assertRaisesRegex(ValueError, name):
                    builder.validate_framebuffer_device(self.config, functions)

    def test_invalid_symbol_addresses_cannot_be_reported_as_final_link_evidence(self):
        for name in self.functions:
            for value in (0, -1, None, "0xc0812340", True):
                with self.subTest(name=name, value=value):
                    functions = {**self.functions, name: value}
                    with self.assertRaisesRegex(ValueError, name):
                        builder.validate_framebuffer_device(self.config, functions)

    def test_allnoconfig_profile_explicitly_requests_character_device(self):
        config = builder.settings((HERE / "pixi7.config").read_text())
        self.assertEqual(config.get("CONFIG_FB_DEVICE"), "y")
        # FB_CORE is selected during real Kconfig resolution. Do not mistake
        # that implicit core for an explicit request of the character driver.
        self.assertEqual(config.get("CONFIG_DRM_FBDEV_EMULATION"), "y")

    @unittest.skipUnless(os.environ.get("ALCATEL_TEST_FBDEV_PRODUCTS"),
                         "set ALCATEL_TEST_FBDEV_PRODUCTS for the compiled kernel")
    def test_actual_kernel_embeds_config_and_links_hashed_character_driver(self):
        manifest = Path(os.environ["ALCATEL_TEST_FBDEV_PRODUCTS"])
        paths, products = load_products(manifest)
        actual = paths["config"].read_text()
        self.assertEqual(builder.extract_kernel_config(paths["kernel"].read_bytes()), actual)
        # GNU nm reads the ARM ELF without executing it. A cross prefix can be
        # supplied on hosts whose native nm does not support that ELF format.
        symbols = builder.symbols(os.environ.get("ALCATEL_TEST_CROSS_COMPILE", ""),
                                  paths["vmlinux"], include_nontext=True)
        expected = builder.validate_framebuffer_device(builder.settings(actual), symbols)
        report = json.loads(paths["config_report"].read_text())
        self.assertEqual(report["framebuffer_device"], expected)
        proofs = {record["object"]["path"]: record
                  for record in products["compiled_drivers"]}
        for path, function in builder.FBDEV_LINK_PROOFS.items():
            with self.subTest(object=path, function=function):
                proof = proofs[path]
                self.assertEqual(proof["config_symbol"], "CONFIG_FB_DEVICE")
                self.assertEqual(proof["config_value"], "y")
                self.assertEqual(proof["linked_symbol"], function)
                self.assertEqual(proof["linked_address"], symbols[function])


if __name__ == "__main__":
    unittest.main()
