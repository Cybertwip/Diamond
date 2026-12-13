# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Exercise the portable model without any firmware image or connected device."""
import argparse
import contextlib
import copy
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest import mock

BOARD = Path(__file__).resolve().parents[1]
REPO = BOARD.parents[1]
sys.path.insert(0, str(BOARD))
from device_profile import DEFAULT, binding, boot_metadata, load_device, load_layout, runtime_layout, validate_device
from boot_image import build_image_from_model, parse_stock
from test_build import busybox, capture_inputs


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    result = importlib.util.module_from_spec(spec)
    sys.modules[name] = result
    spec.loader.exec_module(result)
    return result


def arm_kernel():
    data = bytearray(128)
    struct.pack_into("<III", data, 36, 0x016F2818, 0, 128)
    return bytes(data)


def qcdt_v3():
    data = bytearray(104)
    struct.pack_into("<4sII10I", data, 0, b"QCDT", 3, 1, 206, 8, 0, 0, 0, 0, 0, 0, 64, 40)
    struct.pack_into(">10I", data, 64, 0xD00DFEED, 40, 40, 40, 40, 17, 16, 0, 0, 0)
    return bytes(data)


class DeviceModelTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="diamond-model-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.model = load_device()

    def test_complete_model_has_only_model_identity_and_reviewed_facts(self):
        layout = runtime_layout(self.model)
        self.assertEqual(len(layout["partitions"]), 36)
        self.assertEqual(layout["gpt"]["backup_entries_lba"], 15269855)
        self.assertEqual(self.model["firmware"]["bootloader_compatibility"]["sha256"],
                         "e6c9f7d46e9202279e6086c65109037a4132537423ec7c62021432a4c9639d79")
        for forbidden in ("disk_guid", "partition_uuid", "device_id", "serialno", "imei", "mac_address"):
            self.assertNotIn('"' + forbidden + '"', json.dumps(self.model))
        self.assertFalse(self.model["hardware"]["battery_reference_tables"]["live_soc_enabled"])
        self.assertEqual(self.model["policy"]["persistent_boot_tail"], "disabled-without-per-unit-capture")

    def test_identity_addresses_geometry_and_unit_data_are_checked(self):
        edits = [lambda m: m["identity"].update(soc_id=999),
                 lambda m: m["boot"].update(kernel_address=0x80000000),
                 lambda m: m["storage"].update(disk_sectors=10),
                 lambda m: m["storage"]["gpt"].update(backup_entries_lba=15269878),
                 lambda m: m["storage"]["partitions"][0].update(unique_guid="not-shareable"),
                 lambda m: m["policy"].update(persistent_boot_tail="enabled"),
                 lambda m: m["firmware"]["bootloader_compatibility"].update(sha256="0" * 64)]
        for edit in edits:
            changed = copy.deepcopy(self.model)
            edit(changed)
            with self.assertRaises(ValueError):
                validate_device(changed)
        target = self.root / "duplicate.json"
        target.write_text(DEFAULT.read_text().replace('"board": "alcatel-pixi7",', '"board":"other","board":"alcatel-pixi7",', 1))
        with self.assertRaisesRegex(ValueError, "duplicate"):
            load_device(target)

    def test_legacy_capture_is_still_crc_and_hash_bound(self):
        capture_inputs(self.root, arch="arm")
        path = self.root / "capture.json"
        self.assertEqual(load_layout(path)["boot"]["start_sector"], 2048)
        self.assertEqual(binding(path)["input_kind"], "unit-capture")
        original = (self.root / "gpt_main0.bin").read_bytes()
        (self.root / "gpt_main0.bin").write_bytes(original[:512] + b"X" + original[513:])
        with self.assertRaises(ValueError):
            load_layout(path)

    def test_typed_header_builds_real_android_image_without_stock_payload(self):
        self.assertEqual(len(boot_metadata(self.model)["header"]), 2048)
        image, report = build_image_from_model(self.model, arm_kernel(), b"new ramdisk", qcdt_v3(), 65536 * 512,
                                              "quiet fw_devlink=on")
        parsed = parse_stock(image)
        self.assertEqual((parsed["kernel_address"], parsed["ramdisk_address"]), (0x80008000, 0x81000000))
        self.assertEqual(parsed["cmdline"], "quiet fw_devlink=on")
        self.assertEqual(parsed["dt_version"], 3)
        self.assertEqual(report["sha256"], hashlib.sha256(image).hexdigest())
        with self.assertRaisesRegex(ValueError, "overlap"):
            build_image_from_model(self.model, arm_kernel(), b"R", qcdt_v3(), 65536 * 512,
                                   kernel_memory_size=0x02000000)
        with self.assertRaisesRegex(ValueError, "exceeds"):
            build_image_from_model(self.model, arm_kernel(), b"R", qcdt_v3(), 4096)

    def test_portable_rawprogram_requires_matching_model_and_image_receipts(self):
        packer = module("model_rawprogram_test", BOARD / "generate-gpt-rawprogram.py")
        image, report = build_image_from_model(self.model, arm_kernel(), b"R", qcdt_v3(), 65536 * 512)
        path = self.root / "boot.img"
        path.write_bytes(image)
        with self.assertRaisesRegex(ValueError, "matching"):
            packer.make_rawprogram(DEFAULT, path, self.root / "rawprogram.xml")
        report["inputs"] = {**binding(DEFAULT), "stock_boot_sha256": self.model["provenance"]["stock_boot_sha256"]}
        receipt = path.with_suffix(".img.json")
        receipt.write_text(json.dumps(report))
        xml, metadata = packer.make_rawprogram(DEFAULT, path, self.root / "rawprogram.xml")
        self.assertIn(b'start_sector="400480"', xml)
        self.assertEqual(metadata["source"], "device-model")
        self.assertNotIn("disk_guid", metadata)
        report["inputs"]["device_profile_sha256"] = "0" * 64
        receipt.write_text(json.dumps(report))
        with self.assertRaisesRegex(ValueError, "different device.json"):
            packer.make_rawprogram(DEFAULT, path, self.root / "rawprogram.xml")

    def test_runtime_profiles_and_ramdisk_require_live_model_checks(self):
        import radio_firmware, storage_profile
        firmware = radio_firmware.profile_for_inputs(DEFAULT)
        storage = storage_profile.profile_for_inputs(DEFAULT)
        for text in (radio_firmware.render_profile(firmware), storage_profile.render_profile(storage)):
            self.assertIn("LAYOUT_MODE=model-crc\n", text)
            self.assertNotIn("GPT_SHA256=", text)
            self.assertNotIn("GPT_PREFIX_SHA256=", text)
        runtime = module("model_initramfs_test", BOARD / "build-initramfs.py")
        binary = self.root / "busybox"
        binary.write_bytes(busybox("arm"))
        with self.assertRaisesRegex(ValueError, "target helper"):
            runtime.archive_entries(binary, None, None, usb_stack="configfs", device=DEFAULT)
        entries = {name: data for name, data, _ in runtime.archive_entries(
            binary, None, None, target_helper=binary, usb_stack="configfs", device=DEFAULT)}
        self.assertEqual(json.loads(entries["etc/diamond/device-layout.json"]), runtime_layout(self.model))
        self.assertNotIn("etc/diamond-bootlog.json", entries)

    def test_normal_board_build_needs_no_capture_or_stock_image(self):
        builder = module("model_diamond_test", BOARD / "build-diamond.py")
        inputs = self.root / "runtime-inputs"
        inputs.mkdir()
        (inputs / "busybox").write_bytes(b"runtime existence fixture")
        args = argparse.Namespace(input_dir=inputs, stage=self.root / "stage", output=self.root / "package/boot.img",
                                  capture=None, device=None, busybox=None, kernel_only=False)
        model, stock = builder.checked_inputs(args)
        self.assertIsNone(stock)
        self.assertEqual(model["id"], self.model["id"])
        self.assertEqual(builder.input_options(args), ["--device", DEFAULT])
        self.assertEqual(sorted(p.name for p in inputs.iterdir()), ["busybox"])

    def test_default_shared_and_vm_paths_transfer_declarative_model_only(self):
        sys.path.insert(0, str(REPO / "device/common"))
        try:
            shared = module("model_shared_test", REPO / "device/common/build.py")
        finally:
            sys.path.pop(0)
        with mock.patch.dict(os.environ, {}, clear=True):
            args = shared.parse_args(["alcatel-pixi7", "--host", "linux", "--kernel-only"])
        self.assertIsNone(args.capture)
        self.assertEqual(args.device, DEFAULT)
        self.assertEqual(shared.capture_files(args), {"device.json": DEFAULT})
        command = shared.vm_worker_command(args, "/remote model run")
        self.assertIn("--device", command)
        self.assertNotIn("--capture", command)
        self.assertIn("/remote model run/inputs/device.json", command)
        args.kernel_only = False
        args.busybox = self.root / "busybox"
        args.busybox.write_bytes(b"selected runtime fixture")
        self.assertEqual(set(shared.capture_files(args)), {"device.json", "busybox"})
        with mock.patch.object(shared, "run") as run:
            shared.prepare_alcatel_runtime(args)
        self.assertIn("--device", run.call_args.args[0])
        self.assertNotIn("--stock-boot", run.call_args.args[0])
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            shared.parse_args(["alcatel-pixi7", "--capture", "capture.json", "--device", str(DEFAULT)])

    def test_portable_build_cannot_enable_per_unit_boot_writer(self):
        import bootlog_build
        report = {"input_kind": "device-model", "emmc_bootlog": {
            "enabled": False, "compiled": False, "reason": "portable-model-without-unit-binding"}}
        args = argparse.Namespace(capture=None, bootlog_config=None, kernel_build_report=report)
        self.assertIsNone(bootlog_build.prepare_config(args, self.root, []))
        args.bootlog_config = self.root / "unbound.json"
        with self.assertRaisesRegex(ValueError, "no per-unit"):
            bootlog_build.prepare_config(args, self.root, [])
        self.assertFalse(args.bootlog_config.exists())

    def test_j36_database_retains_existing_lk_contract(self):
        j36 = module("model_j36_test", REPO / "device/j36-ultra/create_boot_image.py")
        self.assertEqual(j36.BOOTIMG_LIMIT, 9 * 1024 * 1024)
        self.assertEqual(j36.PAGE_SIZE, 2048)
        changed = copy.deepcopy(j36.DEVICE_MODEL)
        changed["boot"]["ramdisk_address"] += 4096
        path = self.root / "j36-device.json"
        path.write_text(json.dumps(changed))
        with self.assertRaisesRegex(ValueError, "LK/BOOTIMG"):
            j36.load_device_model(path)


if __name__ == "__main__":
    unittest.main()
