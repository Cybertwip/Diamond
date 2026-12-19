# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Read-only inspection of local TV firmware inputs."""
import hashlib
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "device/vizio-m260va-mx"))
import lzhs
import stock
import stock_usb
import tpv
from inspect_firmware import default_images, inspect_image, tpv_loader
sys.path.pop(0)


class VizioFirmwareTests(unittest.TestCase):
    def test_utv_container_is_identified_even_if_renamed(self):
        header = b"BDC\tCDB\tBDC\tCDB\t"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "upgrade.pkg"
            path.write_bytes(header + bytes(16) + b"M260VA-MX\0V2.19\0")
            result = inspect_image(path)
            self.assertEqual(result["format"], "UpdateLogic UTV (BDC/CDB)")
            self.assertFalse(result["flashable"])
            self.assertNotIn("references", result)
            self.assertNotIn("release", result)
            self.assertNotIn("Exceeds", result["note"])
            with path.open("ab") as stream:
                stream.truncate(stock.VA_USB_MAX_BYTES + 1)
            self.assertIn("Exceeds", inspect_image(path)["note"])
            path.write_bytes(header)
            with self.assertRaisesRegex(ValueError, "Truncated"):
                inspect_image(path)

    def test_diamond_update_is_never_a_stock_package(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "upgrade.pkg"
            payload = b"test"
            for magic in (b"DMLX0001", b"DMTV0001"):
                header = struct.pack("<8s16sII32s", magic, b"vizio-m260va-mx", 17,
                                     len(payload), hashlib.sha256(payload).digest())
                path.write_bytes(header + bytes(64) + payload)
                report = inspect_image(path)
                self.assertFalse(report["flashable"])
                self.assertEqual(report["format"], "Diamond TV CTW")
                self.assertEqual(report["ram_only"], magic == b"DMLX0001")
                self.assertEqual(report["board"], "vizio-m260va-mx")
                self.assertEqual(report["version"], 17)
                path.write_bytes(header + bytes(64) + payload[::-1])
                with self.assertRaisesRegex(ValueError, "payload hash"):
                    inspect_image(path)

    def test_lzhs_literals_overlapping_run_and_bounds(self):
        # A literal 1, then a three-byte run one byte back.
        member = lzhs.HEADER.pack(4, 3, 4, bytes(7)) + bytes.fromhex("18 00 40")
        self.assertEqual(lzhs.decode(member), bytes([1]) * 4)
        self.assertEqual(lzhs.encode(bytes([1]) * 4), member)
        for bad in [member[:-1], member + b"\0",
                    lzhs.HEADER.pack(4, 3, 0, bytes(7)) + member[16:],
                    lzhs.HEADER.pack(5, 3, 4, bytes(7)) + member[16:],
                    lzhs.HEADER.pack(1 << 31, 3, 4, bytes(7)) + member[16:]]:
            with self.assertRaises(ValueError):
                lzhs.decode(bad)

    def test_thumb_filter(self):
        buf = bytearray.fromhex("00 00 00 f0 03 f8 00 f0 00 f8")
        lzhs._thumb_calls(buf, encode=False)
        self.assertEqual(buf, bytes.fromhex("00 00 00 f0 00 f8 ff f7 fb ff"))
        lzhs._thumb_calls(buf, encode=True)
        self.assertEqual(buf, bytes.fromhex("00 00 00 f0 03 f8 00 f0 00 f8"))

    def test_lzhs_writer(self):
        with self.assertRaises(ValueError):
            lzhs.encode(b"")
        for plain in (b"\0", b"\xff", bytes(range(256)),
                      bytes.fromhex("00 00 00 f0 00 f8 ff f7 fb ff 80")):
            self.assertEqual(lzhs.decode(lzhs.encode(plain)), plain)

    def test_lzhs_backreference_bounds(self):
        # A 4096-byte distance wraps to zero in the 12-bit field. Exercise
        # both sides of the split between distance prefix and low seven bits.
        marker = bytes(range(34))
        for distance in (34, 127, 128, 255, 256, 2048, 4095, 4096, 4097):
            data = marker + b"\xff" * (distance-len(marker)) + marker
            encoded = lzhs.encode(data)
            with self.subTest(distance=distance):
                self.assertEqual(lzhs.decode(encoded), data)
                self.assertEqual(lzhs.encode(data), encoded)
                if distance >= 128:
                    self.assertLess(len(encoded), len(data))
        self.assertLess(len(lzhs.encode(b"A"*4096)), 512)

    def test_warm_component_round_trip(self):
        header = bytearray(stock.HEADER_BYTES)
        struct.pack_into("<4sIII", header, 0, b"P935", 0, 2, 0x10000)
        struct.pack_into("<16s32s16s", header, 32, b"TPV", b"VIZIO_VA", b"IDTV")
        raw = bytes(4) + stock.WARM_ID + bytes(range(256))
        with self.assertRaisesRegex(ValueError, "warm entry"):
            stock.warm_record(header, b"not a launcher")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.tpv-records"
            path.write_bytes(stock.warm_record(header, raw))
            report = inspect_image(path)
            self.assertFalse(report["flashable"])
            self.assertEqual(report["envelope_bytes"], 0)
            self.assertEqual(report["firm"]["format"], "Diamond MT5387 warm P935")
            record, = tpv.records(path.read_bytes())
            self.assertEqual(record.tag, b"firm")
            self.assertEqual(stock.decode_p935(record.payload()), raw)
            with self.assertRaisesRegex(ValueError, "P935 firmware checksum"):
                stock.decode_p935(record.payload()[:-1] + bytes([record.payload()[-1] ^ 1]))

    def test_unsigned_output_is_only_the_fitted_record(self):
        header = bytearray(stock.HEADER_BYTES)
        struct.pack_into("<4sIII", header, 0, b"P935", 0, 2, 0x10000)
        struct.pack_into("<16s32s16s", header, 32, b"TPV", b"VIZIO_VA", b"IDTV")
        program = bytes(4) + stock.WARM_ID + b"test"
        record = stock.warm_record(header, program)
        digest = hashlib.sha256(program).hexdigest()
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "vizio-m260va-mx"
            with self.assertRaises(ValueError):
                stock_usb.publish_unsigned(record, "wrong", out)
            self.assertFalse(out.exists())
            dest = stock_usb.publish_unsigned(record, digest, out)
            self.assertEqual(list(out.iterdir()), [out / "diamond-unsigned.pkg"])
            (out / "DIAMOND.CTW").write_bytes(b"diagnostic")
            (out / "diamond-vga.p935").write_bytes(b"TV")
            self.assertEqual(dest.read_bytes(), record)
            self.assertEqual(stock_usb.publish_unsigned(record, digest, out), dest)
            info = inspect_image(dest)
            self.assertFalse(info["flashable"])
            self.assertEqual(info["envelope_bytes"], 0)
            self.assertEqual([item["tag"] for item in info["records"]], ["firm"])
            for wrong in (record + record, bytes(tpv.ENVELOPE_BYTES) + record, record[:-1]):
                with self.assertRaises(ValueError):
                    stock_usb.publish_unsigned(wrong, digest, out)
            (out / "upgrade.pkg").write_bytes(b"keep")
            with self.assertRaisesRegex(ValueError, "mix"):
                stock_usb.publish_unsigned(record, digest, out)
            self.assertEqual(dest.read_bytes(), record)
            self.assertEqual((out / "upgrade.pkg").read_bytes(), b"keep")

    def test_erased_tail_measurement(self):
        raw = bytearray(b"\xff" * stock.RESOURCES)
        base = b"X" * (stock.RESOURCES - stock.FIRM - 2*stock.BLOCK_BYTES - 3)
        layout = stock.fit_report(raw, base, bytes(stock.BLOCK_BYTES + 1))
        self.assertTrue(layout["fits_erased_tail"])
        self.assertEqual(layout["rounded_bytes"], 2*stock.BLOCK_BYTES)
        self.assertFalse(stock.fit_report(raw, base, bytes(2*stock.BLOCK_BYTES+1))["fits_erased_tail"])
        raw[-1] = 0
        with self.assertRaisesRegex(ValueError, "Unexpected data"):
            stock.fit_report(raw, base, b"x")

    def test_no_usb_publication_without_authorized_packager(self):
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp)
            with self.assertRaisesRegex(ValueError, "authorized TPV"):
                stock_usb.publish({}, b"", stage, None)
            self.assertEqual(list(stage.iterdir()), [])

    def test_verified_output_keeps_offline_package_separate(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            (out / ".DS_Store").write_bytes(b"metadata")
            self.assertEqual(stock_usb.verified_output(out), out)
            offline = out / stock_usb.UNSIGNED
            offline.write_bytes(b"existing")
            usb = out / "usb"
            usb.symlink_to(out)
            with self.assertRaisesRegex(ValueError, "symlink"):
                stock_usb.verified_output(out)
            usb.unlink()
            self.assertEqual(stock_usb.verified_output(out), usb)
            (usb / "upgrade.pkg").write_bytes(b"keep")
            with self.assertRaisesRegex(ValueError, "replace"):
                stock_usb.verified_output(out)
            self.assertEqual(offline.read_bytes(), b"existing")
            self.assertEqual((usb / "upgrade.pkg").read_bytes(), b"keep")

    def test_verified_usb_output_never_mixes_with_tv_images(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            (out / "DIAMOND.CTW").write_bytes(b"diagnostic")
            (out / "diamond-vga.p935").write_bytes(b"TV")
            self.assertEqual(stock_usb.verified_output(out), out / "usb")
            self.assertEqual((out / "diamond-vga.p935").read_bytes(), b"TV")

    def test_versioned_firmware_requires_vendor_confirmation_and_identical_p935(self):
        # Test the result contract in memory only. No vendor envelope is generated.
        component = b"P935" + bytes(144)
        original = tpv.Record(b"firm", tpv.MEDIA.pack(b"iMtK", 0) + component).encode()
        media = struct.pack("<4sII4s", b"iMtK", 8, 4, b"v123")
        packaged = tpv.Record(b"firm", media + component).encode()
        prefix = bytes(range(tpv.ENVELOPE_BYTES))
        identity = {"model": "test", "project": "test", "family": "test", "installed_version": "test"}
        spec = {**identity, "record_sha256": hashlib.sha256(original).hexdigest(),
                "firm_bytes": len(component), "firm_sha256": hashlib.sha256(component).hexdigest()}

        def check(body, **overrides):
            data = prefix + body
            result = {**identity, "authenticated": True, "newer_than_installed": True,
                      "sha256": hashlib.sha256(data).hexdigest(), "media_version": "v123",
                      "media_version_supported": True, **overrides}
            stock_usb.check_result(spec, original, data, result)

        check(packaged)
        for field in ("media_version", "media_version_supported", "authenticated", "newer_than_installed"):
            with self.subTest(field=field), self.assertRaises(ValueError):
                check(packaged, **{field: None})
        for wrong in (packaged + tpv.Record(b"load", b"test").encode(), packaged[:-1] + b"X",
                      packaged.replace(b"v123", b"v122"), packaged.replace(b"firm", b"load"),
                      tpv.Record(b"firm", media + component, 1).encode()):
            with self.subTest(wrong=wrong[:32]), self.assertRaises(ValueError):
                check(wrong)
        with patch.object(tpv, "TCL_ENVELOPE_SHA256", hashlib.sha256(prefix).hexdigest()):
            with self.assertRaisesRegex(ValueError, "TCL"):
                check(original)

    def test_verification_is_bound_to_package_and_board(self):
        # Exercise the local result checks in memory. This does not authenticate a package.
        record = tpv.Record(b"firm", b"test").encode()
        data = bytes(range(tpv.ENVELOPE_BYTES)) + record
        identity = {"model": "test", "family": "family", "project": "project",
                    "installed_version": "V2.19"}
        request = {**identity, "record_sha256": hashlib.sha256(record).hexdigest()}
        result = {**identity, "authenticated": True, "newer_than_installed": True,
                  "sha256": hashlib.sha256(data).hexdigest()}
        stock_usb.check_result(request, record, data, result)
        for field in result:
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "verification"):
                stock_usb.check_result(request, record, data, {**result, field: None})
        for altered in (data[1:], data + record, data[:-1]+b"z", bytes(tpv.ENVELOPE_BYTES)+record):
            with self.subTest(altered=altered[:2]), self.assertRaises(ValueError):
                stock_usb.check_result(request, record, altered,
                                       {**result, "sha256": hashlib.sha256(altered).hexdigest()})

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

    def test_usb_strings_do_not_identify_a_startup_path(self):
        text = (b"VIZIO_VA19222426_USA_MT5387_ALL_ATSC\0upgrade.pkg\0"
                b"/mnt/usb_0\0MENU pressed.\0")
        result = stock.usb_discovery(text, text)
        self.assertEqual(result["default_filename"], "upgrade.pkg")
        self.assertNotIn("startup", result)
        self.assertNotIn("running_tv", result)

    def test_foreign_tpv_loader_with_vizio_filename(self):
        # Synthetic loader containing the literal string AOC_TEST and a NUL.
        member = lzhs.HEADER.pack(9, 10, 0x72, bytes(7)) + bytes.fromhex(
            "9f ce 38 ed b4 39 9d 06 84 40")
        area = bytearray(0x4100)
        area[:4] = b"TEST"
        struct.pack_into("<4sII", area, 0x4000, b"X935", len(member) + 8, 2)
        area[0x4040:0x4040+len(member)] = member
        struct.pack_into("<16s16s32s", area, len(area)-128, b"TPV", b"#DH@FiRm", b"AOC_TEST")
        struct.pack_into("<I", area, len(area)-4, 0xffffffff - stock.word_sum(area))
        data = b"abc" + area
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "VIZIO_VA19222426_USA_MT5387_ALL_ATSC_test.pkg"
            container = bytes(tpv.ENVELOPE_BYTES) + tpv.Record(b"load", b"iMtK" + bytes(4) + data).encode()
            path.write_bytes(container)
            report = inspect_image(path)
            self.assertFalse(report["flashable"])
            self.assertEqual(report["loader"]["family"], "AOC_TEST")
            self.assertEqual(report["loader"]["boot_offset"], len(container) - len(area))
            self.assertIn("Incompatible", report["note"])
        with self.assertRaisesRegex(ValueError, "Truncated"):
            tpv_loader(data[:-1])
        with self.assertRaisesRegex(ValueError, "checksum"):
            tpv_loader(data[:-1] + bytes([data[-1] ^ 1]))
        area[:4] = bytes(4)
        struct.pack_into("<I", area, len(area)-4, 0)
        struct.pack_into("<I", area, len(area)-4, 0xffffffff - stock.word_sum(area))
        with self.assertRaisesRegex(ValueError, "Ambiguous"):
            tpv_loader(area)

    def test_record_layout_and_storage_map(self):
        config = b"START\npqda\nnor\n5\nEND\n"
        body = (struct.pack("<4sII", b"cfig", 0, len(config)) + config +
                struct.pack("<4sII4sI", b"firm", 3, 12, b"iMtK", 0) + b"P935")
        image = bytes(152) + body
        self.assertEqual(tpv.record_offsets(image),
                         {"cfig": [152], "firm": [152+tpv.HEADER.size+len(config)]})
        self.assertEqual(tpv.record_offsets(b"firm\0load\0P935\0iMtK\0"+config), {})
        self.assertEqual(tpv.record_offsets(image[:-1]), {"cfig": [152]})
        items = list(tpv.records(image, tpv.ENVELOPE_BYTES))
        self.assertEqual(items[1].flags, 3)
        self.assertEqual(items[1].payload(), b"P935")
        self.assertEqual(b"".join(item.encode() for item in items), body)
        report = tpv.inventory(image, tpv.ENVELOPE_BYTES)
        self.assertEqual(report["storage_map"], {"pqda": {"medium": "nor", "index": 5}})
        self.assertEqual(report["records"][1]["payload_offset"], len(image)-4)

    def test_mt5365_package_is_incompatible_regardless_of_name(self):
        member = lzhs.encode(b"comparison firmware")
        payload = member + bytes(-len(member) % 4) + b"tail"
        header = struct.pack("<4s7I16s32s64s", b"P935", len(payload), 2, 0x10000, 0, 0,
                             stock.word_sum(payload), 0, b"mtk", b"mt5365_sbtvd_tte_verf_out",
                             b"IDTV0801_002089_1_002_53")
        media = struct.pack("<4sII4s", b"iMtK", 8, 4, b"v052")
        record = tpv.Record(b"firm", media + header + payload)
        prefix = bytes(tpv.ENVELOPE_BYTES)
        image = prefix + record.encode()
        self.assertEqual(tpv.record_offsets(image), {"firm": [len(prefix)]})
        self.assertEqual(tpv.record_offsets(image[:-1]), {})
        self.assertEqual(record.payload(), header + payload)
        with self.assertRaises(ValueError):
            stock.decode_p935(record.payload())
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "VIZIO.pkg"
            path.write_bytes(image)
            info = inspect_image(path)
            self.assertFalse(info["flashable"])
            self.assertIn("Incompatible MT5365", info["note"])
            item, = info["records"]
            self.assertEqual(item["media_version"], "v052")
            self.assertEqual(item["payload_offset"], image.index(b"P935"))
            self.assertEqual(info["envelope_sha256"], hashlib.sha256(prefix).hexdigest())
            path.write_bytes(image[:-1] + b"x")
            with self.assertRaisesRegex(ValueError, "checksum"):
                inspect_image(path)
            path.write_bytes(image.replace(b"v052", b"bad!"))
            with self.assertRaisesRegex(ValueError, "extended header"):
                inspect_image(path)

    def test_record_errors(self):
        valid = tpv.Record(b"firm", b"P935").encode()
        for data in [b"", valid[:-1], valid[:8], valid + b"x", valid * 2,
                     valid[:8] + b"\xff"*4 + valid[12:], b"\x00bad" + valid[4:],
                     tpv.Record(b"cfig", b"START\nfoo\nEND\n").encode(),
                     tpv.Record(b"firm", b"iMtK").encode(),
                     tpv.Record(b"firm", b"iMtK\x01\0\0\0x").encode()]:
            with self.subTest(data=data[:20]), self.assertRaises(ValueError):
                tpv.inventory(data)

    @unittest.skipUnless(stock.REFERENCE.is_file(), "requires the local TPV comparison package")
    def test_tpv_reference_round_trip(self):
        self.assertIn(stock.REFERENCE, default_images(stock.DEFAULT_INPUT.parent))
        report = inspect_image(stock.REFERENCE)
        comparison = stock.compare_reference(stock.REFERENCE, {
            "records": [{"tag": "firm"}], "storage_map": {"pqda": {"medium": "nor", "index": 5}},
        })
        self.assertEqual(comparison["sha256"], report["sha256"])
        self.assertEqual(comparison["candidate_only"], ["firm"])
        offsets = comparison["distribution_record_offsets"]
        self.assertEqual(offsets["cfig"], [tpv.ENVELOPE_BYTES])
        self.assertEqual(offsets["load"], [321])
        self.assertNotIn("firm", offsets)
        self.assertNotEqual(comparison["reference_pqda"], comparison["candidate_pqda"])
        self.assertFalse(report["flashable"])
        self.assertEqual(len(report["records"]), 14)
        self.assertEqual(report["storage_map"]["pqda"], {"medium": "nand", "index": 14})
        self.assertEqual(report["loader"]["family"], "AOC_MT5366_LINUX_BZ_GINGA")
        self.assertEqual(report["loader"]["boot_offset"], 341)

    @unittest.skipUnless(stock.DEFAULT_INPUT.is_file(), "requires the local Vizio backup")
    def test_stock_backup(self):
        raw = stock.DEFAULT_INPUT.read_bytes()
        report, component = stock.parse_backup(raw)
        self.assertFalse(report["flashable"])
        self.assertIn("M260VA-MX", report["models_in_firmware"])
        self.assertEqual(report["usb_loader"]["default_filename"], "upgrade.pkg")
        usb = report["usb_loader"]
        self.assertTrue(usb["startup"]["scan_before_firm"])
        self.assertEqual(usb["startup"]["authentication"], "HMAC")
        self.assertEqual(report["distribution_record_offsets"],
                         {"nor": {}, "decoded_loader": {}, "decoded_firmware": {}})
        self.assertEqual(usb["startup"]["medium_wait_ms"], 5000)
        self.assertEqual(usb["startup"]["search_order"],
                         ["VIZIO_VA19222426_USA_MT5387_ALL_ATSC_*.pkg", "upgrade.pkg"])
        self.assertEqual(usb["running_tv"]["wake_reason"], 61)
        display = report["display"]
        self.assertIsNone(display["selected"])
        self.assertEqual([(panel["index"], panel["name"]) for panel in display["profiles"]], [
            (126, "PANEL_TPV26_B1L11"), (130, "PANEL_LG_26_EXN"),
            (133, "PANEL_TPT_260_B2L01"), (134, "PANEL_TPT_260_TWR13"),
            (135, "PANEL_TPT_260_LEDTWR13"), (136, "PANEL_TPT_260_LEDB2L01")])
        for panel in display["profiles"]:
            self.assertEqual((panel["width"], panel["height"]), (1366, 768))
            self.assertTrue(raw.startswith(b"GAID", panel["picture_data_offset"]))
        self.assertEqual(component, raw[stock.FIRM:stock.FIRM + report["firm"]["bytes"]])
        self.assertTrue(component.startswith(b"P935"))
        fitted = stock.warm_record(component, bytes(4) + stock.WARM_ID)
        spec = stock_usb.package_request(report, fitted)
        self.assertEqual((spec["manufacturer"], spec["family"], spec["product"]),
                         ("TPV", "VIZIO_VA", "IDTV"))
        self.assertEqual(spec["installed_version"], "V2.19")
        self.assertEqual(spec["record_sha256"], hashlib.sha256(fitted).hexdigest())
        self.assertEqual(spec["source_sha256"], hashlib.sha256(raw).hexdigest())
        stream = stock.component_records(raw, component)
        self.assertEqual([item.tag for item in tpv.records(stream)],
                         [b"cfig", b"load", b"firm", b"pqda"])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "stock.tpv-records"
            path.write_bytes(stream)
            info = inspect_image(path)
            path.write_bytes(stream[:info["records"][1]["payload_offset"] +
                                    info["records"][1]["payload_bytes"]] + fitted)
            with self.assertRaisesRegex(ValueError, "project mismatch"):
                inspect_image(path)
            changed = bytearray(stream)
            changed[info["records"][2]["payload_offset"] + stock.HEADER_BYTES] ^= 1
            path.write_bytes(changed)
            with self.assertRaisesRegex(ValueError, "P935 firmware checksum"):
                inspect_image(path)
        self.assertFalse(info["flashable"])
        self.assertEqual(info["envelope_bytes"], 0)
        self.assertEqual(info["loader"]["family"], "VIZIO_VA")
        self.assertEqual(info["loader"]["project"], info["firm"]["project"])
        self.assertEqual(info["firm"]["software_version"], report["software_version"])
        self.assertEqual(info["records"][2]["sha256"], report["firm"]["sha256"])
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
