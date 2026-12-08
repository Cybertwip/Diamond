# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Focused checks for captured calibration and source-build provenance."""
import copy
import hashlib
import importlib.util
import io
import os
from pathlib import Path
import struct
import sys
import tarfile
import tempfile
import unittest
from unittest import mock

KERNEL = Path(__file__).resolve().parents[1] / "kernel"
sys.path.insert(0, str(KERNEL))
import device_tree as dt


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, KERNEL / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


build = load("vendor_kernel_build", "build.py")
prepare = load("vendor_kernel_prepare", "prepare.py")


def fdt(nodes):
    """Independent minimal FDT v17 encoder for parser/comparison fixtures."""
    strings = bytearray()
    offsets = {}
    for properties in nodes.values():
        for name in properties:
            if name not in offsets:
                offsets[name] = len(strings)
                strings.extend(name.encode() + b"\0")
    tree = bytearray()

    def token(value):
        tree.extend(struct.pack(">I", value))

    def padded(value):
        tree.extend(value)
        tree.extend(bytes((-len(tree)) % 4))

    def node(path):
        token(1)
        padded(("" if path == "/" else path.rsplit("/", 1)[1]).encode() + b"\0")
        for name, value in nodes[path].items():
            token(3)
            tree.extend(struct.pack(">II", len(value), offsets[name]))
            padded(value)
        for child in nodes:
            if child != "/" and (child.rsplit("/", 1)[0] or "/") == path:
                node(child)
        token(2)
    node("/")
    token(9)
    start = 56
    string_start = start + len(tree)
    total = string_start + len(strings)
    header = struct.pack(">10I", 0xD00DFEED, total, start, string_start, 40,
                         17, 16, 0, len(strings), len(tree))
    return header + bytes(16) + tree + strings


def fixture_nodes():
    nodes = {
        "/": {"qcom,msm-id": struct.pack(">4I", 206, 0, 248, 0),
              "qcom,board-id": struct.pack(">2I", 8, 0)},
        "/soc": {},
        "/soc/panel-hx8279a": {"qcom,mdss-dsi-panel-width": struct.pack(">I", 600),
                               "qcom,mdss-dsi-panel-height": struct.pack(">I", 1024)},
        "/soc/goodix@5d": {"compatible": b"goodix,gt9xx\0", "reg": struct.pack(">I", 0x5d)},
        "/qcom,battery-data": {},
    }
    for path in dt.BATTERY_FILES.values():
        nodes[path] = {"qcom,battery-type": b"fixture battery\0", "zero-cell": bytes(4),
                       "signed-cells": struct.pack(">ii", -20, 50), "flag": b"",
                       "linux,phandle": struct.pack(">I", 75), "phandle": struct.pack(">I", 75)}
    return nodes


def entries(nodes):
    blob = fdt(nodes)
    return [{"ids": (chip, 8, 0, 0, 0, 0, 0, 0), "nodes": nodes, "dtb": blob}
            for chip in (206, 248)]


class DeviceTreeTests(unittest.TestCase):
    def test_parser_retains_exact_values_and_rejects_broken_bounds(self):
        nodes = fixture_nodes()
        blob = fdt(nodes)
        self.assertEqual(dt.parse_fdt(blob), nodes)
        with self.assertRaises(ValueError):
            dt.parse_fdt(blob[:-1])
        bad = bytearray(blob)
        struct.pack_into(">I", bad, 56, 7)  # unknown structure token
        with self.assertRaisesRegex(ValueError, "unknown DT"):
            dt.parse_fdt(bytes(bad))
        with mock.patch.object(dt, "MAX_DTB", len(blob) - 1), self.assertRaisesRegex(ValueError, "limit"):
            dt.parse_fdt(blob)

    def test_calibration_preserves_zero_negative_bytes_and_omits_handles(self):
        records = entries(fixture_nodes())
        includes = dt.battery_includes(records, "a" * 64)
        for name, (text, digest) in includes.items():
            self.assertIn("zero-cell = [\n\t\t00 00 00 00", text)
            self.assertIn("ff ff ff ec 00 00 00 32", text)
            self.assertIn("\tflag;", text)
            self.assertNotIn("phandle =", text)
            prefix = dt.BATTERY_FILES[name]
            self.assertEqual(digest, dt.subtree_hash(dt.subtree(records[0]["nodes"], prefix)))

    def test_disagreeing_calibration_and_hardware_references_are_rejected(self):
        records = entries(fixture_nodes())
        records[1] = copy.deepcopy(records[1])
        prefix = next(iter(dt.BATTERY_FILES.values()))
        records[1]["nodes"][prefix]["zero-cell"] = b"\1" * 4
        with self.assertRaisesRegex(ValueError, "disagree"):
            dt.battery_includes(records, "a" * 64)
        records = entries(fixture_nodes())
        records[0]["nodes"][prefix]["vdd-supply"] = struct.pack(">I", 13)
        with self.assertRaisesRegex(ValueError, "hardware reference"):
            dt.battery_includes(records, "a" * 64)

    def test_qcdt_uses_compiled_ids_and_aligned_slots_and_checks_panel(self):
        nodes = fixture_nodes()
        records = entries(nodes)
        blob = fdt(nodes)
        image, report = dt.build_qcdt(blob, 2048, records)
        self.assertTrue(report["compiled_dtb_matches_all_captured_payloads"])
        self.assertEqual([item["ids"] for item in dt.qcdt_entries(image)], [item["ids"] for item in records])
        offset, size = struct.unpack_from("<II", image, 12 + 32)
        self.assertEqual(offset, 2048)
        self.assertEqual(size, dt.align(len(blob), 2048))
        self.assertEqual(image[offset:offset + len(blob)], blob)
        changed = copy.deepcopy(nodes)
        changed["/"]["qcom,msm-id"] = struct.pack(">2I", 999, 0)
        with self.assertRaisesRegex(ValueError, "selection IDs"):
            dt.build_qcdt(fdt(changed), 2048, records)
        changed = copy.deepcopy(nodes)
        changed["/soc/panel-hx8279a"]["qcom,mdss-dsi-panel-width"] = struct.pack(">I", 720)
        with self.assertRaisesRegex(ValueError, "panel/touch"):
            dt.build_qcdt(fdt(changed), 2048, records)


class BuildInputsTests(unittest.TestCase):
    def test_actual_fragments_disable_goodix_flash_and_keep_board_interfaces(self):
        merged, expected = build.merge_config("CONFIG_ARM=y\nCONFIG_GT9XX_TOUCHPANEL_UPDATE=y\nCONFIG_GT9XX_TOUCHPANEL_DEBUG=y\n")
        result = build.settings(merged)
        self.assertEqual(result["CONFIG_GT9XX_TOUCHPANEL_UPDATE"], "n")
        self.assertEqual(result["CONFIG_GT9XX_TOUCHPANEL_DEBUG"], "n")
        self.assertEqual(result["CONFIG_PROC_DEVICETREE"], "y")
        self.assertEqual(result["CONFIG_MSM_DLOAD_MODE"], "y")
        self.assertEqual(result["CONFIG_QCOM_TDLS"], "y")
        self.assertTrue(all(result[key] == value for key, value in expected.items()))

    def test_output_aliases_rejected_including_hardlinks(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            source.mkdir()
            output = root / "out"
            output.mkdir()
            stock = root / "stock.img"
            stock.write_bytes(b"preserve stock")
            target = output / "zImage"
            target.symlink_to(stock)
            with self.assertRaisesRegex(ValueError, "aliases"):
                build.protect_paths(output, source, [stock])
            target.unlink()
            os.link(stock, target)
            with self.assertRaisesRegex(ValueError, "aliases"):
                build.protect_paths(output, source, [stock])
            self.assertEqual(stock.read_bytes(), b"preserve stock")

    def test_modules_replace_stale_inventory_without_install_links(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)
            header = bytearray(52)
            header[:7] = b"\x7fELF\x01\x01\x01"
            struct.pack_into("<H", header, 18, 40)
            (output / "fixture.ko").write_bytes(header)
            (output / "modules.order").write_text("kernel/fixture.ko\n")
            (output / "modules").mkdir()
            (output / "modules/stale.ko").write_bytes(b"old")
            inventory = build.package_modules(output, "3.10.49-fixture")
            self.assertEqual(inventory, [{"path": "3.10.49-fixture/kernel/fixture.ko",
                                         "sha256": hashlib.sha256(header).hexdigest()}])
            files = [path for path in (output / "modules").rglob("*") if path.is_file()]
            self.assertEqual(len(files), 1)
            self.assertFalse(any(path.is_symlink() for path in (output / "modules").rglob("*")))
            (output / "modules.order").write_text("../outside.ko\n")
            with self.assertRaisesRegex(ValueError, "module path"):
                build.package_modules(output, "3.10.49-fixture")
            self.assertTrue(files[0].exists())


class ToolchainArchiveTests(unittest.TestCase):
    @staticmethod
    def archive(path, name, payload=b"compiler fixture"):
        with tarfile.open(path, "w:gz") as stream:
            entry = tarfile.TarInfo(name)
            entry.size = len(payload)
            stream.addfile(entry, io.BytesIO(payload))

    def test_escape_and_cached_tampering_are_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive = root / "fixture.tar.gz"
            self.archive(archive, "../escape")
            with self.assertRaisesRegex(ValueError, "invalid.*entry"):
                prepare.extract_toolchain(archive, root / "toolchain")
            self.assertFalse((root / "toolchain").exists())
            self.archive(archive, "bin/gcc")
            prepare.extract_toolchain(archive, root / "toolchain")
            prepare.extract_toolchain(archive, root / "toolchain")
            (root / "toolchain/bin/gcc").write_bytes(b"tampered")
            with self.assertRaisesRegex(ValueError, "differs"):
                prepare.extract_toolchain(archive, root / "toolchain")


if __name__ == "__main__":
    unittest.main()
