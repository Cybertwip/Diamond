# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Exercise tools/edid without opening a display or requiring macOS."""
import contextlib
import io
from pathlib import Path
import runpy
import tempfile
import types
import unittest
from unittest.mock import Mock, patch


TOOL = Path(__file__).resolve().parents[1] / "tools/edid"
edid = types.SimpleNamespace(**runpy.run_path(str(TOOL)))


def fixture(extensions=1, product=103):
    base = bytearray(128)
    base[:12] = bytes.fromhex("00 ff ff ff ff ff ff 00 59 3a") + product.to_bytes(2, "little")
    base[18:20] = b"\x01\x03"
    base[90:108] = b"\0\0\0\xfc\0Original\n    "
    base[126] = extensions
    base[127] = -sum(base) % 256
    return bytes(base) + (b"\x02\x03" + bytes(125) + b"\xfb") * extensions


class MemoryBus:
    def __init__(self, data):
        self.data = bytearray(data)
        self.writes = []

    def read(self, offset, length):
        return bytes(self.data[offset:offset + length])

    def write_byte(self, offset, value):
        self.writes.append(offset)
        self.data[offset] = value


class EdidTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.backup = Path(tmp.name) / "backup.bin"
        self.original = fixture()
        self.demo = edid.rename(self.original, "Diamond")
        self.bus = MemoryBus(self.original)
        self.log = io.StringIO()
        redirect = contextlib.redirect_stdout(self.log)
        redirect.__enter__()
        self.addCleanup(redirect.__exit__, None, None, None)

    def program(self):
        edid.write(self.bus, self.original, self.demo, apply=True, backup=self.backup,
                   expect=edid.digest(self.original))

    def test_get_vcp_validates_reply_before_reporting_state(self):
        power = bytes.fromhex("6e880200d6000005000166")
        self.assertEqual(edid.parse_vcp(0xd6, power), "on (0x01)")
        self.assertEqual(edid.parse_vcp(0x10, bytes.fromhex("6e88020010000064002aea")),
                         "current=42 maximum=100")
        self.assertEqual(edid.parse_vcp(0x6b, bytes.fromhex("6e8802016b0000000000de")),
                         "unsupported by display")
        for bad in (power[:-1], power[:-1] + b"\0", bytes(11), bytes.fromhex("6e80be")):
            with self.assertRaises(ValueError):
                edid.parse_vcp(0xd6, bad)
        with self.assertRaises(ValueError):
            edid.parse_vcp(0x10, power)

    @patch("time.sleep")
    def test_status_failures_do_not_imply_power_off(self, sleep):
        self.bus.get_vcp = Mock(side_effect=OSError("no reply"))
        with self.assertRaisesRegex(SystemExit, "Panel state unknown"):
            edid.status(self.bus)
        self.assertEqual(self.bus.get_vcp.call_count, 9)
        self.assertEqual(self.log.getvalue().count("unavailable"), 3)
        self.assertFalse(self.bus.writes)

    def test_name_and_checksums(self):
        self.assertIn("VIZ0067 'Diamond'", edid.describe(self.demo))
        self.assertEqual(self.demo[95:108], b"Diamond\n     ")
        self.assertEqual(self.demo[:95], self.original[:95])
        self.assertEqual(self.demo[108:127], self.original[108:127])
        self.assertEqual(self.demo[128:], self.original[128:])
        self.assertEqual(sum(self.demo[:128]) % 256, 0)
        full = edid.rename(fixture(0), "1234567890123")
        self.assertEqual(full[95:108], b"1234567890123")
        self.assertEqual(edid.capture(MemoryBus(full), full), full)
        for bad in ("", "  ", "a\nb", "a" * 14, "é"):
            with self.assertRaises(ValueError):
                edid.rename(self.original, bad)

    def test_reject_invalid_and_mismatched_images(self):
        for bad in (b"", bytes(128), self.demo[:-1], self.demo[:128], self.demo[:-1] + b"\0",
                    fixture(0), fixture(product=104)):
            with self.assertRaises(ValueError):
                edid.write(self.bus, self.original, bad)
        with self.assertRaisesRegex(ValueError, "segment"):
            edid.capture(self.bus, fixture(2))
        self.assertFalse(self.bus.writes)

    def test_preview_never_programs_even_with_backup_and_hash(self):
        edid.write(self.bus, self.original, self.demo, backup=self.backup,
                   expect=edid.digest(self.original))
        self.assertIn("Preview only", self.log.getvalue())
        self.assertIn("0x7f", self.log.getvalue())
        self.assertFalse(self.backup.exists())
        self.assertFalse(self.bus.writes)

    def test_refuse_missing_or_stale_confirmation_and_existing_backup(self):
        for path, expected in ((None, edid.digest(self.original)), (self.backup, None),
                               (self.backup, edid.digest(self.demo))):
            with self.assertRaises(ValueError):
                edid.write(self.bus, self.original, self.demo, True, path, expected)
        self.assertFalse(self.backup.exists())
        self.backup.write_bytes(b"old")
        with self.assertRaises(FileExistsError):
            self.program()
        self.assertEqual(self.backup.read_bytes(), b"old")
        self.assertFalse(self.bus.writes)

    def test_changed_live_image_stops_before_programming(self):
        self.bus.data[:] = fixture(product=104)
        with self.assertRaisesRegex(ValueError, "differs"):
            self.program()
        self.assertFalse(self.bus.writes)

    def test_apply_writes_only_changes_and_verifies_backup(self):
        self.program()
        self.assertEqual(self.backup.read_bytes(), self.original)
        self.assertEqual(self.bus.writes, [i for i in range(256) if self.original[i] != self.demo[i]])
        self.assertEqual(self.bus.writes[-1], 127)
        self.assertEqual(self.bus.data, self.demo)
        self.assertIn("Verified full DDC", self.log.getvalue())

    def test_write_protected_stops_on_first_byte(self):
        self.bus.write_byte = lambda offset, value: self.bus.writes.append(offset)
        with self.assertRaisesRegex(OSError, "readback mismatch"):
            self.program()
        self.assertEqual(self.bus.writes, [95])
        self.assertEqual(self.backup.read_bytes(), self.original)

    def test_interrupted_write_leaves_backup(self):
        def interrupt(offset, value):
            if self.bus.writes:
                raise KeyboardInterrupt
            MemoryBus.write_byte(self.bus, offset, value)

        self.bus.write_byte = interrupt
        with self.assertRaisesRegex(OSError, "partially written"):
            self.program()
        self.assertEqual(self.bus.writes, [95])
        self.assertEqual(self.backup.read_bytes(), self.original)

    def test_full_readback_detects_corruption_outside_changed_bytes(self):
        def corrupt(offset, value):
            MemoryBus.write_byte(self.bus, offset, value)
            self.bus.data[130] = 1

        self.bus.write_byte = corrupt
        with self.assertRaisesRegex(OSError, "checksum in block 1"):
            self.program()
