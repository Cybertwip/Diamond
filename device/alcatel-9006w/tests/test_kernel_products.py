# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Kernel-product receipt tests use synthetic bytes, never execute a kernel."""
import copy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest

BOARD = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("alcatel_kernel_products_tested", BOARD / "kernel_products.py")
products = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(products)


class KernelProductsTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.directory = Path(self.temporary.name) / "build"
        self.directory.mkdir()
        self.manifest = self.directory / "manifest.json"
        self.report = {
            "schema": products.SCHEMA, "arch": "arm",
            "source": {"commit": "9f357467cef16b34bae36692f20cc6d51d555a67"},
            "kernel": self.record("zImage", b"synthetic kernel bytes"),
            "dt_image": self.record("dt.img", b"synthetic QCDT bytes"),
            "config": self.record("kernel.config", b"CONFIG_ARM=y\nCONFIG_TOUCHSCREEN_GOODIX=y\nCONFIG_RMNET_DATA=m\n"),
            "config_report": self.record("config-report.json", b'{"checked":true}\n'),
            "dt_report": self.record("dt-report.json", b'{"measured":true}\n'),
            "compiled_drivers": [{"name": "Goodix input", "config_symbol": "CONFIG_TOUCHSCREEN_GOODIX",
                                  "config_value": "y", "status": "compiled",
                                  "object": self.record("drivers/input/goodix.o", b"synthetic ARM object")}],
            "modules": {"path": "modules", "files": []},
        }
        module = self.record("modules/3.10.49/kernel/net/rmnet.ko", b"synthetic module")
        self.report["modules"]["files"].append({"path": "3.10.49/kernel/net/rmnet.ko", "sha256": module["sha256"]})
        self.write()

    def tearDown(self):
        self.temporary.cleanup()

    def record(self, name, data):
        path = self.directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return {"path": name, "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}

    def write(self, report=None):
        self.manifest.write_text(json.dumps(self.report if report is None else report))

    def rejected(self, report=None, message=None):
        self.write(report)
        with self.assertRaises((ValueError, OSError)) as failure:
            products.load_products(self.manifest)
        if message is not None:
            self.assertIn(message, str(failure.exception))

    def test_complete_receipt_resolves_hashed_products_and_inventory(self):
        resolved, report = products.load_products(self.manifest)
        for name in ("kernel", "dt_image", "config", "config_report", "dt_report"):
            self.assertEqual(resolved[name], self.directory / self.report[name]["path"])
        self.assertEqual(resolved["modules"], self.directory / "modules")
        self.assertEqual(report, self.report)

    def test_kernel_release_accepts_legacy_field_and_rejects_malformed_values(self):
        self.assertEqual(products.kernel_release({"release": "6.12-legacy+"}), "6.12-legacy+")
        for value in (None, "", 42, "6.12\nextra", "a" * 129):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "release string"):
                products.kernel_release({"kernel_release": value})

    def test_built_in_only_kernel_can_have_no_module_inventory(self):
        self.report["modules"] = None
        self.write()
        resolved, _ = products.load_products(self.manifest)
        self.assertIsNone(resolved["modules"])

    def test_portable_disabled_log_report_cannot_smuggle_an_unbound_writer(self):
        self.report.update(profile="msm8916-mainline", input_kind="device-model")
        config = {symbol: "y" for symbol in products.MAINLINE_RUNTIME_REQUIRED}
        config["CONFIG_TOUCHSCREEN_GOODIX"] = "y"
        log = {"enabled": False, "compiled": False, "reason": "portable-model-without-unit-binding"}
        self.report["emmc_bootlog"] = log
        self.report["emmc_bootlog_report"] = self.record("emmc-bootlog.json", json.dumps(log).encode())
        self.report["config"] = self.record("kernel.config", ("".join(f"{k}={v}\n" for k, v in config.items())
                                                            + "# CONFIG_DIAMOND_BOOTLOG is not set\n").encode())
        self.write()
        resolved, _ = products.load_products(self.manifest)
        self.assertIn("emmc_bootlog_report", resolved)
        self.report["config"] = self.record("kernel.config", ("".join(f"{k}={v}\n" for k, v in config.items())
                                                            + "CONFIG_DIAMOND_BOOTLOG=y\n").encode())
        self.rejected(message="unbound eMMC boot writer")

    def test_every_product_and_optional_report_hash_is_checked(self):
        for name in ("kernel", "dt_image", "config", "config_report", "dt_report"):
            with self.subTest(product=name):
                modified = copy.deepcopy(self.report)
                modified[name]["sha256"] = "0" * 64
                self.rejected(modified, "SHA-256 mismatch")

    def test_schema_architecture_and_source_revision_are_required(self):
        for key, value in (("schema", "unrelated"), ("arch", "arm64"), ("source", {}), ("source", None)):
            with self.subTest(key=key, value=value):
                modified = copy.deepcopy(self.report)
                modified[key] = value
                self.rejected(modified)
        self.rejected([])

    def test_unknown_profiles_and_missing_mainline_configuration_report_fail(self):
        modified = copy.deepcopy(self.report)
        modified["profile"] = "unrelated-board"
        self.rejected(modified, "unsupported board profile")
        modified["profile"] = "msm8916-mainline"
        modified.pop("config_report")
        self.rejected(modified, "configuration report")

    def test_mainline_runtime_abi_and_clock_provider_are_checked_without_receipt_requirements(self):
        self.report["profile"] = "msm8916-mainline"
        baseline = {key: "y" for key in products.MAINLINE_RUNTIME_REQUIRED}
        baseline.update({"CONFIG_TOUCHSCREEN_GOODIX": "y", "CONFIG_RMNET_DATA": "m"})
        # The receipt has no 'required' list. A valid hash is insufficient when
        # the resolved configuration cannot run the bundled ARM32 userspace or
        # omits the PLL supplier declared by the APCS mailbox/clock node.
        for symbol in ("CONFIG_ARM_THUMB", "CONFIG_KUSER_HELPERS", "CONFIG_COMPAT_32BIT_TIME",
                       "CONFIG_QCOM_A53PLL", "CONFIG_SOUND", "CONFIG_SND", "CONFIG_SND_PROC_FS"):
            for value in (None, "n", "m"):
                with self.subTest(symbol=symbol, value=value):
                    actual = dict(baseline)
                    if value is None:
                        actual.pop(symbol, None)
                    else:
                        actual[symbol] = value
                    data = "".join(f"{key}={setting}\n" for key, setting in actual.items()).encode()
                    self.report["config"] = self.record("kernel.config", data)
                    self.rejected(message=symbol)
        data = "".join(f"{key}={value}\n" for key, value in baseline.items()).encode()
        self.report["config"] = self.record("kernel.config", data)
        self.write()
        resolved, report = products.load_products(self.manifest)
        self.assertEqual(resolved["config"], self.directory / "kernel.config")
        self.assertEqual(report["profile"], "msm8916-mainline")

    def test_product_paths_reject_parent_absolute_and_symlink_escape(self):
        outside = self.directory.parent / "outside.bin"
        outside.write_bytes(b"synthetic kernel bytes")
        (self.directory / "escape").symlink_to(outside)
        for name in ("../outside.bin", str(outside), "escape", ""):
            with self.subTest(path=name):
                modified = copy.deepcopy(self.report)
                modified["kernel"]["path"] = name
                self.rejected(modified)

    def test_mainline_import_rechecks_framebuffer_device_despite_positive_report(self):
        self.report["profile"] = "msm8916-mainline"
        baseline = {key: "y" for key in products.MAINLINE_RUNTIME_REQUIRED}
        baseline.update({"CONFIG_TOUCHSCREEN_GOODIX": "y", "CONFIG_RMNET_DATA": "m"})
        # A receipt saying the display is supported cannot supply the missing
        # /dev/fb0 ABI. Check the hash-bound resolved config, including old
        # console-only products, rather than trusting the optional report.
        self.report["config_report"] = self.record("config-report.json", json.dumps({
            "framebuffer_device": {
                "required_options": {name: "y" for name in products.MAINLINE_FBDEV_REQUIRED},
                "linked_device_functions": {"fb_register_chrdev": 0xC0812340,
                                            "fb_device_create": 0xC0813370},
            }
        }).encode())
        for symbol in products.MAINLINE_FBDEV_REQUIRED:
            for value in (None, "n", "m"):
                with self.subTest(symbol=symbol, value=value):
                    actual = dict(baseline)
                    if value is None:
                        actual.pop(symbol)
                    else:
                        actual[symbol] = value
                    data = "".join(f"{key}={setting}\n" for key, setting in actual.items()).encode()
                    self.report["config"] = self.record("kernel.config", data)
                    self.rejected(message=symbol)
        data = "".join(f"{key}={setting}\n" for key, setting in baseline.items()).encode()
        self.report["config"] = self.record("kernel.config", data)
        self.write()
        products.load_products(self.manifest)

    def test_old_mainline_receipt_cannot_restore_the_unverified_uart_console(self):
        self.report["profile"] = "msm8916-mainline"
        baseline = {key: "y" for key in products.MAINLINE_RUNTIME_REQUIRED}
        baseline.update({"CONFIG_TOUCHSCREEN_GOODIX": "y", "CONFIG_RMNET_DATA": "m"})
        for value in ("y", "m"):
            with self.subTest(value=value):
                actual = {**baseline, "CONFIG_SERIAL_MSM_CONSOLE": value}
                data = "".join(f"{key}={setting}\n" for key, setting in actual.items()).encode()
                self.report["config"] = self.record("kernel.config", data)
                self.rejected(message="CONFIG_SERIAL_MSM_CONSOLE")
        data = ("".join(f"{key}={setting}\n" for key, setting in baseline.items())
                + "# CONFIG_SERIAL_MSM_CONSOLE is not set\n").encode()
        self.report["config"] = self.record("kernel.config", data)
        self.write()
        products.load_products(self.manifest)

    def test_missing_nonregular_and_oversized_products_fail_before_loading(self):
        modified = copy.deepcopy(self.report)
        modified["kernel"]["path"] = "missing"
        self.rejected(modified)
        modified["kernel"]["path"] = "drivers"
        self.rejected(modified, "regular file")
        sparse = self.directory / "oversized"
        with sparse.open("wb") as stream:
            stream.truncate(256 * 1024 * 1024 + 1)
        modified["kernel"]["path"] = sparse.name
        self.rejected(modified, "bounded regular file")

    def test_module_hash_missing_extra_and_duplicate_entries_are_rejected(self):
        modified = copy.deepcopy(self.report)
        modified["modules"]["files"][0]["sha256"] = "1" * 64
        self.rejected(modified, "SHA-256 mismatch")
        modified = copy.deepcopy(self.report)
        modified["modules"]["files"].append(copy.deepcopy(modified["modules"]["files"][0]))
        self.rejected(modified, "duplicate")
        extra = self.directory / "modules/extra.ko"
        extra.write_bytes(b"unlisted")
        self.rejected(self.report, "differ from the build inventory")
        extra.unlink()
        (self.directory / "modules/3.10.49/kernel/net/rmnet.ko").unlink()
        self.rejected(self.report)

    def test_module_inventory_rejects_parent_paths_and_symlinks(self):
        for name in ("../zImage", str(self.directory / "zImage")):
            with self.subTest(path=name):
                modified = copy.deepcopy(self.report)
                modified["modules"]["files"][0]["path"] = name
                self.rejected(modified, "inventory path")
        (self.directory / "modules/link").symlink_to(self.directory / "zImage")
        self.rejected(self.report, "symlinks")

    @unittest.skipUnless(hasattr(os, "mkfifo"), "FIFO creation unavailable")
    def test_unlisted_module_fifo_is_rejected_without_opening_it(self):
        # Creating a FIFO needs no device-node privilege; no endpoint is opened.
        os.mkfifo(self.directory / "modules/not-a-module")
        self.rejected(self.report, "regular files and directories")

    def test_compiled_driver_entries_have_real_hashed_objects(self):
        for evidence in ([], [None], ["compiled"], [{"name": "fake"}]):
            with self.subTest(evidence=evidence):
                modified = copy.deepcopy(self.report)
                modified["compiled_drivers"] = evidence
                self.rejected(modified)
        modified = copy.deepcopy(self.report)
        modified["compiled_drivers"][0]["object"]["sha256"] = "f" * 64
        self.rejected(modified, "SHA-256 mismatch")
        modified["compiled_drivers"][0]["object"]["path"] = "../outside.o"
        self.rejected(modified, "relative")

    def test_driver_symbol_and_state_must_match_resolved_configuration(self):
        for key, value in (("config_symbol", "CONFIG_NOT_BUILT"), ("config_value", "m"),
                           ("config_value", "n"), ("status", "requested"), ("name", "")):
            with self.subTest(key=key, value=value):
                modified = copy.deepcopy(self.report)
                modified["compiled_drivers"][0][key] = value
                self.rejected(modified, "resolved kernel configuration")

    def test_driver_objects_cannot_be_repeated_through_path_aliases(self):
        modified = copy.deepcopy(self.report)
        duplicate = copy.deepcopy(modified["compiled_drivers"][0])
        duplicate["name"] = "Second claim for same object"
        duplicate["object"]["path"] = "./drivers/input/goodix.o"
        modified["compiled_drivers"].append(duplicate)
        self.rejected(modified, "repeats an object")

    def enable_bootlog(self):
        self.report["profile"] = "msm8916-mainline"
        config = {key: "y" for key in (*products.MAINLINE_RUNTIME_REQUIRED, *products.BOOTLOG_REQUIRED)}
        config.update(CONFIG_TOUCHSCREEN_GOODIX="y", CONFIG_RMNET_DATA="m")
        self.report["config"] = self.record("kernel.config", "".join(
            f"{key}={value}\n" for key, value in config.items()).encode())
        self.report["emmc_bootlog"] = {"enabled": True, "compiled": True, "backend": "diamond_bootlog"}
        self.report["emmc_bootlog_report"] = self.record("emmc-bootlog.json", json.dumps(self.report["emmc_bootlog"]).encode())
        self.report["compiled_drivers"].append({
            "name": "bounded console", "config_symbol": "CONFIG_DIAMOND_BOOTLOG",
            "config_value": "y", "status": "compiled",
            "object": self.record("fs/pstore/diamond-bootlog.o", b"synthetic ARM logger object")})
        self.write()

    def test_bootlog_import_requires_hashed_report_compiled_object_and_builtin_support(self):
        self.enable_bootlog()
        resolved, _ = products.load_products(self.manifest)
        self.assertEqual(resolved["emmc_bootlog_report"], self.directory / "emmc-bootlog.json")
        for missing in ("emmc_bootlog", "emmc_bootlog_report"):
            with self.subTest(missing=missing):
                modified = copy.deepcopy(self.report)
                modified.pop(missing)
                self.rejected(modified, "hashed report")
        modified = copy.deepcopy(self.report)
        modified.pop("emmc_bootlog")
        modified.pop("emmc_bootlog_report")
        self.rejected(modified, "hashed report")
        modified = copy.deepcopy(self.report)
        modified["compiled_drivers"] = modified["compiled_drivers"][:1]
        self.rejected(modified, "no compiled driver object")
        modified = copy.deepcopy(self.report)
        modified["emmc_bootlog_report"]["sha256"] = "0" * 64
        self.rejected(modified, "SHA-256 mismatch")
        for symbol in products.BOOTLOG_REQUIRED:
            with self.subTest(symbol=symbol):
                modified = copy.deepcopy(self.report)
                content = (self.directory / "kernel.config").read_text().replace(f"{symbol}=y\n", "")
                modified["config"] = self.record("incomplete.config", content.encode())
                self.rejected(modified)

    def test_bootlog_import_rejects_unmatched_or_uncompiled_profile(self):
        self.enable_bootlog()
        for key, value in (("compiled", False), ("enabled", False), ("backend", "unrelated")):
            with self.subTest(key=key):
                modified = copy.deepcopy(self.report)
                modified["emmc_bootlog"][key] = value
                self.rejected(modified, "compiled mainline profile")
        modified = copy.deepcopy(self.report)
        modified["emmc_bootlog"]["unexpected_difference"] = True
        self.rejected(modified, "differs from its kernel manifest")


if __name__ == "__main__":
    unittest.main()
