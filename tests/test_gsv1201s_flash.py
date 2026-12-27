# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""USB descriptor fixtures, offline CLI and fail-closed programming requests."""
import contextlib
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("gsv_probe", REPO / "device/gsv1201s/flash.py")
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)
HUB = ("1a40:0101", "Hub", ())
DFU = ("1234:abcd", "GSV1201S", ("matching name", "DFU mode"))


class AdapterProbe(unittest.TestCase):
    def setUp(self):
        displays = patch.object(probe, "connected_displays", return_value=[])
        self.displays = displays.start()
        self.addCleanup(displays.stop)

    def invoke(self, *args, status=0):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(probe.main([*args, "--json"]), status)
        result = json.loads(out.getvalue())
        self.assertFalse(result["ready"] or result["written"] or result["rebooted"])
        return result

    def test_mac_interfaces_prove_neither_chip_nor_programmer(self):
        usb = dict(idVendor=0x1234, idProduct=0xabcd, IORegistryEntryName="GSV1201S",
                   IORegistryEntryChildren=[dict(bInterfaceClass=254, bInterfaceSubClass=1, bInterfaceProtocol=2)])
        self.assertEqual(list(probe.mac_rows(usb)), [DFU])
        hub = dict(idVendor=0x1a40, idProduct=0x101, IORegistryEntryName="Hub",
                   IORegistryEntryChildren=[usb])
        self.assertEqual(list(probe.mac_rows([hub, usb])), [HUB, DFU])
        with patch.object(probe, "inventory", return_value=[HUB, DFU]):
            found = self.invoke("--device", "1234:ABCD")
            self.assertEqual([d["id"] for d in found["devices"]], ["1234:abcd"])
            self.assertEqual(self.invoke("--device", "ffff:ffff")["devices"], [])

    def test_unchanged_monitor_is_still_connected(self):
        self.displays.return_value = ["M260VA-MX"]
        with patch.object(probe, "inventory", return_value=[HUB]), \
             patch.object(sys, "stdin", io.StringIO("\n\n")), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(self.invoke()["displays_now"], ["M260VA-MX"])
            report = self.invoke("--compare")
            self.assertEqual(report["displays_before"], ["M260VA-MX"])
            self.assertEqual(report["displays_now"], ["M260VA-MX"])
            self.assertEqual(report["displays_added"], [])
            self.assertEqual(report["displays_removed"], [])

    def test_linux_descriptors(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            device = root / "1-2"
            interface = device / "1-2:1.0"
            interface.mkdir(parents=True)
            for key, value in {"idVendor":"1234", "idProduct":"abcd", "bDeviceClass":"00",
                               "product":"GSV1201S"}.items():
                (device / key).write_text(value + "\n")
            for suffix, value in {"Class":"fe", "SubClass":"01", "Protocol":"02"}.items():
                (interface / ("bInterface" + suffix)).write_text(value + "\n")
            self.assertEqual(list(probe.linux_rows(root)), [DFU])

    def test_windows_descriptors(self):
        rows = [dict(PNPDeviceID=r"USB\VID_1234&PID_ABCD\serial", Name="GSV1201S",
                     CompatibleID=[r"USB\Class_FE&SubClass_01&Prot_02"])]
        self.assertEqual(list(probe.windows_rows(rows)), [DFU])
        rows[0]["CompatibleID"] = [r"USB\Class_FE&SubClass_01&Prot_01"]
        self.assertIn("DFU runtime", next(probe.windows_rows(rows))[2])

    def test_compare_does_not_claim_existing_or_duplicate_devices(self):
        billboard = probe.usb_row(3, 4, "USB", 0x11, set())
        with patch.object(probe, "inventory", side_effect=[[DFU, HUB], [DFU, HUB, HUB, billboard]]), \
             patch.object(probe, "connected_displays", side_effect=[["LCD"], ["LCD", "HDMI"]]), \
             patch.object(sys, "stdin", io.StringIO("\n\n")), contextlib.redirect_stderr(io.StringIO()):
            result = self.invoke("probe", "--compare")
            self.assertEqual(result["displays_added"], ["HDMI"])
            changed = result["devices"]
            self.assertEqual([d["id"] for d in changed], ["0003:0004","1a40:0101"])
            self.assertEqual(changed[0]["evidence"], ["Billboard"])

    def test_display_only_and_unavailable_inventory(self):
        for after in (["HDMI"], OSError("unavailable")):
            with patch.object(probe, "inventory", return_value=[HUB]), \
                 patch.object(probe, "connected_displays", side_effect=[[], after]), \
                 patch.object(sys, "stdin", io.StringIO("\n\n")), contextlib.redirect_stderr(io.StringIO()):
                report = self.invoke("--compare")
                self.assertEqual(report["devices"], [])
                if isinstance(after, list):
                    self.assertEqual(report["displays_added"], after)
                else:
                    self.assertIn("display_error", report)
                    self.assertNotIn("displays_added", report)

    def test_flash_flags_never_authorize_an_unidentified_device(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(probe, "inventory", return_value=[DFU]), \
             patch.object(probe.subprocess, "run", side_effect=AssertionError("unexpected programmer")):
            stock = Path(tmp) / "stock.bin"
            image = Path(tmp) / "candidate.bin"
            image.write_bytes(b"local input")
            for flags in [("flash",), ("--yes", "--verify", "--reboot", "--image", str(image)),
                          ("backup", "--backup", str(stock)), ("verify", "--image", str(image)),
                          ("--reboot",)]:
                with self.subTest(flags=flags):
                    self.invoke(*flags, status=1)
            self.assertFalse(stock.exists())
            self.assertEqual(image.read_bytes(), b"local input")

    def test_offline_hash_and_reject_unrelated_images(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(probe, "inventory", side_effect=AssertionError):
            candidate = Path(tmp) / "input"
            candidate.write_bytes(b"unknown")
            info = self.invoke("--dry-run", "--image", str(candidate), "--yes", "--reboot")
            self.displays.assert_not_called()
            self.assertEqual(info["chip_programming_reference"]["socket"], "QFN48(6x6)-AG145")
            self.assertEqual(info["image"]["sha256"], hashlib.sha256(b"unknown").hexdigest())
            self.assertIsNone(info["image"]["compatible"])
            for magic in (b"\x7fELF", b"ANDROID!", b"DMCTW003", b"DVF1", b"\x1f\x8b", b""):
                candidate.write_bytes(magic)
                self.assertIn("error", self.invoke("check", "--image", str(candidate), status=1))

    @unittest.skipIf(sys.platform == "win32", "POSIX checkout launcher")
    def test_checkout_dispatch_cannot_enter_other_flash_paths(self):
        for args in (["gsv1201s"], ["list", "gsv1201s"]):
            cli = [str(REPO / "flash"), *args]
            data = subprocess.check_output([*cli, "--dry-run", "--json"], cwd=REPO)
            self.assertTrue(json.loads(data)["offline"])
            for bad in ("--ota", "--update", "--force"):
                failed = subprocess.run([*cli, bad], cwd=REPO, capture_output=True)
                self.assertNotEqual(failed.returncode, 0)
                self.assertIn(b"flash gsv1201s", failed.stderr)


if __name__ == "__main__":
    unittest.main()
