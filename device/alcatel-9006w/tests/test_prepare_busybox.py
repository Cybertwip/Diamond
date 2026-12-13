# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
import hashlib
import contextlib
import io
import importlib.util
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
spec = importlib.util.spec_from_file_location("prepare_busybox", ROOT / "prepare-busybox.py")
helper = importlib.util.module_from_spec(spec)
spec.loader.exec_module(helper)


def binary(arch="arm", interp=False):
    data = bytearray(120)
    data[:6] = b"\x7fELF" + bytes([1 if arch == "arm" else 2, 1])
    struct.pack_into("<HH", data, 16, 2, 40 if arch == "arm" else 183)
    if arch == "arm":
        struct.pack_into("<I", data, 28, 52)
        struct.pack_into("<HHI", data, 42, 32, 1, 0)
        struct.pack_into("<I", data, 52, 3 if interp else 1)
    else:
        struct.pack_into("<Q", data, 32, 64)
        struct.pack_into("<HH", data, 54, 56, 1)
        struct.pack_into("<I", data, 64, 3 if interp else 1)
    return bytes(data) + b"BusyBox v1.31.0\0" + b"\0".join(x.encode() for x in helper._initramfs.APPLETS) + b"\0"


class BusyBoxPreparationTests(unittest.TestCase):
    def test_cli_defaults_follow_selected_capture_directory_and_busybox_override(self):
        metadata = {"version": "fixture", "arch": "arm", "sha256": "a" * 64}
        for override in (None, "/separate/runtime/busybox"):
            environment = {"ALCATEL_INPUT_DIR": "/existing capture/9006w"}
            if override:
                environment["ALCATEL_BUSYBOX"] = override
            with self.subTest(override=override), patch.dict(os.environ, environment, clear=True), \
                    patch.object(sys, "argv", ["prepare-busybox.py"]), \
                    patch.object(helper, "prepare", return_value=metadata) as prepare, \
                    contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(helper.main(), 0)
                prepare.assert_called_once_with(None, Path("/existing capture/9006w/stock-boot.img"), None,
                                                Path(override or "/existing capture/9006w/busybox"))

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name)
        self.stock = self.path / "missing-stock.img"
        self.source = self.path / "source"
        self.source.write_bytes(binary())
        self.output = self.path / "firmware/busybox"

    def tearDown(self):
        self.temp.cleanup()

    def test_local_install_is_static_checked_idempotent_and_never_executes(self):
        with patch.object(helper, "download_official", side_effect=AssertionError("unexpected network")):
            result = helper.prepare("arm", self.stock, self.source, self.output)
            first_inode = self.output.stat().st_ino
            helper.prepare("arm", self.stock, self.source, self.output)
        self.assertEqual(self.output.stat().st_ino, first_inode)
        self.assertEqual(self.output.read_bytes(), binary())
        self.assertEqual(result["arch"], "arm")
        self.assertFalse(result["target_executed"])
        meta = json.loads(self.output.with_name("busybox.provenance.json").read_text())
        self.assertEqual(meta["sha256"], hashlib.sha256(binary()).hexdigest())

    def test_check_existing_accepts_explicit_custom_runtime_without_writes_or_downloads(self):
        before = self.source.read_bytes()
        argv = ["prepare-busybox.py", "--arch", "arm", "--stock-boot", str(self.stock),
                "--output", str(self.source), "--check-existing"]
        with patch.object(sys, "argv", argv), patch.object(helper, "prepare") as prepare, \
             patch.object(helper, "download_official", side_effect=AssertionError("unexpected download")), \
             contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(helper.main(), 0)
        prepare.assert_not_called()
        self.assertEqual(self.source.read_bytes(), before)
        self.assertFalse(self.source.with_name(self.source.name + ".provenance.json").exists())

    def test_pin_rejects_same_size_tampering_and_truncation(self):
        data = binary()
        expected = {"size": len(data), "sha256": hashlib.sha256(data).hexdigest(), "version": "1.31.0"}
        self.assertEqual(helper.validate_binary(data, "arm", expected)["arch"], "arm")
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            helper.validate_binary(data[:-1] + b"X", "arm", expected)
        with self.assertRaisesRegex(ValueError, "size mismatch"):
            helper.validate_binary(data[:-1], "arm", expected)

    def test_dynamic_wrong_arch_and_missing_applets_rejected(self):
        for data, arch, message in [(binary(interp=True), "arm", "PT_INTERP"),
                                    (binary("arm64"), "arm", "architecture"),
                                    (binary().replace(b"switch_root", b"broken_root"), "arm", "applet")]:
            with self.assertRaisesRegex(ValueError, message):
                helper.validate_binary(data, arch)

    def test_stock_architecture_wins_and_arm64_has_explicit_local_path(self):
        self.stock.write_bytes(b"stock")
        with patch.object(helper, "parse_stock", return_value={"kernel_arch": "arm"}):
            self.assertEqual(helper.select_architecture(None, self.stock), "arm")
            with self.assertRaisesRegex(ValueError, "differs from stock"):
                helper.select_architecture("arm64", self.stock)
        self.stock.unlink()
        with self.assertRaisesRegex(ValueError, "capture it first"):
            helper.select_architecture(None, self.stock)
        with self.assertRaisesRegex(ValueError, "no AArch64"):
            helper.prepare("arm64", self.stock, None, self.output)
        self.source.write_bytes(binary("arm64"))
        self.assertEqual(helper.prepare("arm64", self.stock, self.source, self.output)["arch"], "arm64")

    def test_input_aliases_including_metadata_preserve_backups(self):
        for name, symbolic in (("hard", False), ("sym", True)):
            target = self.path / name
            target.symlink_to(self.source) if symbolic else os.link(self.source, target)
            with self.assertRaisesRegex(ValueError, "aliases an input"):
                helper.prepare("arm", self.stock, self.source, target)
        metadata = self.output.with_name("busybox.provenance.json")
        metadata.parent.mkdir()
        os.link(self.source, metadata)
        with self.assertRaisesRegex(ValueError, "aliases an input"):
            helper.prepare("arm", self.stock, self.source, self.output)
        self.assertFalse(self.output.exists())
        self.assertEqual(self.source.read_bytes(), binary())

    def test_existing_different_binary_and_metadata_are_not_overwritten(self):
        self.output.parent.mkdir()
        self.output.write_bytes(b"existing important binary")
        with self.assertRaisesRegex(ValueError, "preserved"):
            helper.prepare("arm", self.stock, self.source, self.output)
        self.assertEqual(self.output.read_bytes(), b"existing important binary")
        self.output.unlink()
        metadata = self.output.with_name("busybox.provenance.json")
        metadata.write_text("original metadata")
        with self.assertRaisesRegex(ValueError, "preserved"):
            helper.prepare("arm", self.stock, self.source, self.output)
        self.assertFalse(self.output.exists())
        self.assertEqual(metadata.read_text(), "original metadata")

    def test_official_download_uses_pin_and_can_repeat_without_network(self):
        data = binary()
        pin = {**helper.OFFICIAL, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        with patch.object(helper, "OFFICIAL", pin), patch.object(helper, "download_official", return_value=data) as fetch:
            helper.prepare("arm", self.stock, None, self.output)
            helper.prepare("arm", self.stock, None, self.output)
            self.assertEqual(fetch.call_count, 1)

    def test_download_retries_timeouts_but_not_integrity_failures(self):
        data = binary()
        with patch.object(helper, "fetch_once", side_effect=[TimeoutError("timeout"), data]) as fetch, \
             patch.object(helper.time, "sleep"), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(helper.download_official(), data)
        self.assertEqual([call.args[0] for call in fetch.call_args_list],
                         [helper.OFFICIAL["url"], helper.OFFICIAL["url"].replace("://", "://www.", 1)])
        with patch.object(helper, "fetch_once", side_effect=ValueError("hash mismatch")) as fetch:
            with self.assertRaisesRegex(ValueError, "hash mismatch"):
                helper.download_official()
        fetch.assert_called_once()

    def test_ci_cache_is_reverified_and_keeps_official_provenance(self):
        data = binary()
        pin = {**helper.OFFICIAL, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        with patch.dict(os.environ, {"DIAMOND_PINNED_BUSYBOX_CACHE": str(self.source)}), \
             patch.object(helper, "OFFICIAL", pin), \
             patch.object(helper, "download_official", side_effect=AssertionError("unexpected network")):
            result = helper.prepare("arm", self.stock, None, self.output)
            self.assertEqual(result["origin"]["kind"], "official-download")
            self.source.write_bytes(data[:-1] + b"X")
            distinct_output = self.path / "different-output"
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                helper.prepare("arm", self.stock, None, distinct_output)
            self.assertFalse(distinct_output.exists())

    def test_size_and_download_origin_limits(self):
        with patch.object(helper, "MAX_BINARY_BYTES", 100):
            with self.assertRaisesRegex(ValueError, "size limit"):
                helper.validate_binary(binary(), "arm")
        for url in ("http://busybox.net/x", "https://example.com/busybox", "https://busybox.net@evil.example/x"):
            with self.assertRaisesRegex(ValueError, "official HTTPS"):
                helper.require_official_url(url)
        helper.require_official_url(helper.OFFICIAL["url"])


if __name__ == "__main__":
    unittest.main()
