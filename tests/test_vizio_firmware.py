# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Read-only inspection of local TV firmware inputs."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "device/vizio-m260va-mx"))
import lzhs
import stock
from inspect_firmware import inspect_image
sys.path.pop(0)


class VizioFirmwareTests(unittest.TestCase):
    def test_lzhs_literals_overlapping_run_and_bounds(self):
        # A literal 1, then a three-byte run one byte back.
        member = lzhs.HEADER.pack(4, 3, 4, bytes(7)) + bytes.fromhex("18 00 40")
        self.assertEqual(lzhs.decode(member), bytes([1]) * 4)
        for bad in [member[:-1], member + b"\0",
                    lzhs.HEADER.pack(4, 3, 0, bytes(7)) + member[16:],
                    lzhs.HEADER.pack(5, 3, 4, bytes(7)) + member[16:],
                    lzhs.HEADER.pack(1 << 31, 3, 4, bytes(7)) + member[16:]]:
            with self.assertRaises(ValueError):
                lzhs.decode(bad)

    def test_thumb_filter(self):
        buf = bytearray.fromhex("00 00 00 f0 03 f8 00 f0 00 f8")
        lzhs._restore_thumb_calls(buf)
        self.assertEqual(buf, bytes.fromhex("00 00 00 f0 00 f8 ff f7 fb ff"))

    def test_matching_project_required(self):
        boot = b"VIZIO_VA\x005387DTD_example_A\0"
        other = b"VIZIO_VA\x005387DTD_example_B\0"
        self.assertEqual(stock.identify_project(boot, boot), "5387DTD_example_A")
        for main in (b"", other, boot + other, boot[:-1]):
            with self.assertRaisesRegex(ValueError, "projects"):
                stock.identify_project(boot, main)

    def test_profiles_are_specific_to_mt5387(self):
        main = (b"FBM_MEM_CFG_MT5388_128MB Model\nFBM_MEM_CFG_MT5387_64MB Model\n"
                b"FBM_MEM_CFG_MT5363_64MBx2 Model\n")
        self.assertEqual(stock.firmware_references(main), {
            "mt5387_fbm_profiles_mib": [64], "nucleus_plus": False,
        })

    @unittest.skipUnless(stock.DEFAULT_INPUT.is_file(), "requires the local Vizio backup")
    def test_stock_backup(self):
        raw = stock.DEFAULT_INPUT.read_bytes()
        report, component = stock.parse_backup(raw)
        self.assertFalse(report["flashable"])
        self.assertIn("M260VA-MX", report["models_in_firmware"])
        self.assertEqual(report["usb_loader"]["default_filename"], "upgrade.pkg")
        self.assertEqual(component, raw[stock.FIRM:stock.FIRM + report["firm"]["bytes"]])
        self.assertTrue(component.startswith(b"P935"))
        for offset in (stock.LOADER + 128, stock.FIRM + stock.HEADER_BYTES):
            damaged = bytearray(raw)
            damaged[offset] ^= 1
            with self.assertRaisesRegex(ValueError, "checksum"):
                stock.parse_backup(damaged)

    def test_candidate_names_never_enable_flashing(self):
        data = (b"\x80M260VA-MX\x00V2.19\x00MT5387\x00715G3711-M02-000-004K\x00"
                b"serial=example-private-id\x00usb:/EXAMPLE.BIN\x00EXAMPLE.BIN\xff"
                + "mock-file.utv".encode("utf-16-le") + b"\xff"
                + "example.img".encode("utf-16-be"))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "backup.BIN"
            path.write_bytes(data)
            result = inspect_image(path)
            self.assertEqual(path.read_bytes(), data)
            self.assertEqual(list(Path(tmp).iterdir()), [path])
        self.assertFalse(result["flashable"])
        self.assertEqual(result["sha256"], hashlib.sha256(data).hexdigest())
        self.assertNotIn("example-private-id", json.dumps(result))
        self.assertEqual([r["value"] for r in result["references"]], [
            "M260VA-MX", "V2.19", "MT5387", "715G3711-M02-000-004K", "EXAMPLE.BIN",
            "mock-file.utv", "example.img"])
        for item in result["references"]:
            self.assertEqual(data[item["offset"]], ord(item["value"][0]))

    def test_unidentified_and_invalid_inputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "firmware.utv"
            path.write_bytes(b"\x00\xff\x01no-update.bin.bak")
            result = inspect_image(path)
            self.assertEqual(result["references"], [])
            self.assertFalse(result["flashable"])
            link = path.with_suffix(".bin")
            link.symlink_to(path)
            with self.assertRaises(ValueError):
                inspect_image(link)
            path.write_bytes(b"")
            with self.assertRaises(ValueError):
                inspect_image(path)


if __name__ == "__main__":
    unittest.main()
