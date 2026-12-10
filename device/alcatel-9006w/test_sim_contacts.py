"""SIM/SD contacts: all modem and block devices are local fakes."""
from copy import deepcopy
import json
import os
from pathlib import Path
import stat
import struct
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent / "applications"))
from device_api import DeviceAPI, DeviceError, MM, MODEM, MP
from sim_records import decode_adn, encode_adn, decode_alpha, export_vcards, import_vcards, pbr_banks, GSM
from sim_uim import Phonebook, UimError, attributes, file_tlv, primary_application
from sim_contacts import ContactsBackend, ContactFailure, selected_identity
from contact_transfer import SDTransfer, sd_identity, select_sd


def linear_attributes(fid, size=32, count=3, *, kind=2, logic=4, mask=1):
    return (struct.pack("<HHBHH", size * count, fid, kind, size, count)
            + b"\x00\x00\x00" + struct.pack("<BH", logic, mask) + bytes(9) + bytes(2))


class UimFixture:
    def __init__(self):
        self.iccid = "89123456789012345678"
        self.card_type = 1
        self.card_state = 7
        self.records = [encode_adn("First", "+15550001", 32), b"\xff" * 32, b"\xff" * 32]
        self.writes, self.requests = [], []
        self.fail_write = False
        self.iccid_reads = 0
        self.change_after = None
        self.logic, self.mask = 4, 1

    def exchange(self, command, tlvs):
        self.requests.append((command, deepcopy(tlvs)))
        if command == 0x2F:
            card = (struct.pack("<HHHHB", 0, 0xFFFF, 0xFFFF, 0xFFFF, 1)
                    + bytes((1, 0, 0, 0, 0, 1))
                    + bytes((self.card_type, self.card_state, 0, 0, 0, 0, 0, 0, 2, 3, 10, 2, 3, 10)))
            return {2: bytes(4), 0x10: card}
        self.check_session(tlvs)
        fid, length = struct.unpack_from("<HB", tlvs[2])
        path = tlvs[2][3:]
        if len(path) != length:
            raise AssertionError("Bad path byte length")
        result = {2: bytes(4), 0x10: b"\x90\x00"}
        if command == 0x20:
            if fid != 0x2FE2 or path != b"\x00\x3f" or tlvs[3] != b"\x00\x00\x0a\x00":
                raise AssertionError("Only the standard ICCID read is allowed")
            self.iccid_reads += 1
            digits = self.iccid if self.change_after is None or self.iccid_reads <= self.change_after else "89999999999999999999"
            raw = bytes(int(digits[i]) | int(digits[i + 1]) << 4 for i in range(0, 20, 2))
        elif command == 0x24:
            if fid == 0x4F30 and self.card_type == 2:
                result[0x11] = linear_attributes(fid, size=8, count=1)
                return result
            if fid not in (0x6F3A, 0x4F3A):
                raise UimError()
            result[0x11] = linear_attributes(fid, logic=self.logic, mask=self.mask)
            return result
        elif command == 0x21:
            index, size = struct.unpack("<HH", tlvs[3])
            if fid == 0x4F30 and self.card_type == 2:
                raw = b"\xa8\x04\xc0\x02\x4f\x3a\xff\xff"
            else:
                raw = self.records[index - 1]
            if size != len(raw):
                raise AssertionError("Wrong record length")
        elif command == 0x23:
            if fid != 0x6F3A or path != b"\x00\x3f\x10\x7f":
                raise AssertionError("A non-ADN file would have been changed")
            index, size = struct.unpack_from("<HH", tlvs[3])
            raw = tlvs[3][4:]
            if size != len(raw) or self.records[index - 1] != b"\xff" * size:
                raise AssertionError("A used or different-size record would have been changed")
            self.writes.append((index, raw))
            if self.fail_write:
                raise RuntimeError("test transport failure containing private data")
            self.records[index - 1] = raw
            return result
        else:
            raise AssertionError("Unsupported UIM command")
        result[0x11] = struct.pack("<H", len(raw)) + raw
        return result

    def check_session(self, tlvs):
        if tlvs[1] != b"\x00\x00":
            raise AssertionError("Provisioning/application selection must not change")


class RecordTests(unittest.TestCase):
    def test_gsm_and_ucs2_round_trip_without_truncation(self):
        self.assertEqual(len(GSM), 128)
        for name in ("Alice", "José €", "联系人", "Åke {home}"):
            row = decode_adn(encode_adn(name, "+15550123456", 40))
            self.assertEqual(row["name"], name)
            self.assertEqual(row["number"], "+15550123456")
            self.assertTrue(row["callable"])
        with self.assertRaises(DeviceError):
            encode_adn("Name too long", "123", 16)
        with self.assertRaises(DeviceError):
            encode_adn("Emoji 😀", "123", 40)
        with self.assertRaises(DeviceError):
            encode_adn("Long", "1" * 21, 40)

    def test_compressed_name_encodings_and_bcd_padding(self):
        self.assertEqual(decode_alpha(bytes((0x81, 2, 8, ord("A"), 0x90))), "AА")
        self.assertEqual(decode_alpha(bytes((0x82, 2, 4, 0, ord("A"), 0x90))), "AА")
        self.assertEqual(decode_adn(encode_adn("Odd", "12345", 32))["number"], "12345")
        with self.assertRaises(DeviceError):
            decode_alpha(b"\x81\x03\x08\x80")
        bad = bytearray(encode_adn("Bad", "123", 32))
        bad[-12] = 0x1F
        with self.assertRaises(DeviceError):
            decode_adn(bytes(bad))

    def test_extended_numbers_are_never_claimed_complete(self):
        raw = bytearray(encode_adn("Extended", "123", 32))
        raw[-1] = 1
        self.assertFalse(decode_adn(raw)["callable"])
        with self.assertRaises(DeviceError):
            export_vcards([decode_adn(raw)])

    def test_vcard_unicode_fold_and_explicit_single_number_contract(self):
        rows = [{"name": "Á" * 30 + "; home", "number": "+15550001", "callable": True}]
        encoded = export_vcards(rows)
        self.assertTrue(all(len(line) <= 75 for line in encoded.split(b"\r\n")))
        self.assertEqual(import_vcards(encoded), [{"name": rows[0]["name"], "number": rows[0]["number"]}])
        for invalid in (encoded.replace(b"END:VCARD", b"TEL:123\r\nEND:VCARD"),
                        b"BEGIN:VCARD\nVERSION:2.1\nFN:Name\nTEL:123\nEND:VCARD",
                        b"BEGIN:VCARD\nVERSION:3.0\nFN:Name\nTEL:123"):
            with self.assertRaises(DeviceError):
                import_vcards(invalid)

    def test_pbr_references_reject_arbitrary_file_targets(self):
        self.assertEqual(pbr_banks(b"\xa8\x05\xc0\x03\x4f\x3a\x01\xff"), [0x4F3A])
        with self.assertRaises(DeviceError):
            pbr_banks(b"\xa8\x04\xc0\x02\x2f\xe2")
        with self.assertRaises(DeviceError):
            pbr_banks(b"\xa8\x81\xc0")

    def test_qmi_attributes_require_linear_fixed_and_allow_only_pin1_or_always(self):
        self.assertTrue(attributes(linear_attributes(0x6F3A), 0x6F3A)["writable"])
        for kind in (0, 1, 3, 4):
            with self.assertRaises(UimError):
                attributes(linear_attributes(0x6F3A, kind=kind), 0x6F3A)
        for logic, mask in ((1, 0), (4, 2), (4, 8), (3, 9)):
            self.assertFalse(attributes(linear_attributes(0x6F3A, logic=logic, mask=mask), 0x6F3A)["writable"])


class PhonebookTests(unittest.TestCase):
    def setUp(self):
        self.transport = UimFixture()

    def book(self):
        return Phonebook(self.transport, self.transport.iccid)

    def test_read_has_no_writes_and_pins_identity(self):
        result = self.book().read()
        self.assertEqual(result["capacity"], 3)
        self.assertEqual(result["free"], 2)
        self.assertEqual(result["entries"][0]["name"], "First")
        self.assertEqual(self.transport.writes, [])
        self.assertGreaterEqual(self.transport.iccid_reads, 2)
        self.assertEqual(file_tlv((0x3F00, 0x7F10), 0x6F3A), b"\x3a\x6f\x04\x00\x3f\x10\x7f")

    def test_add_only_uses_empty_adn_and_reads_back(self):
        old = self.transport.records[0]
        result = self.book().add("Alice", "+15550002")
        self.assertEqual(result["completed"], 1)
        self.assertEqual(self.transport.records[0], old)
        self.assertEqual(self.transport.writes[0][0], 2)
        self.assertEqual(decode_adn(self.transport.records[1])["name"], "Alice")
        self.assertGreaterEqual(self.transport.iccid_reads, 3)

    def test_batch_validates_all_records_and_capacity_before_first_write(self):
        for records in ([{"name": "Valid", "number": "123"}, {"name": "X" * 64, "number": "456"}],
                        [{"name": str(i), "number": "123"} for i in range(3)]):
            with self.assertRaises(DeviceError):
                self.book().add_many(records)
            self.assertEqual(self.transport.writes, [])

    def test_sim_swap_before_write_never_changes_record(self):
        book = self.book()
        self.transport.change_after = self.transport.iccid_reads
        with self.assertRaises(UimError):
            book.add("Alice", "123")
        self.assertEqual(self.transport.writes, [])

    def test_unknown_write_is_not_retried(self):
        self.transport.fail_write = True
        with self.assertRaises(UimError) as error:
            self.book().add("Alice", "123")
        self.assertTrue(error.exception.uncertain)
        self.assertEqual(len(self.transport.writes), 1)
        self.assertNotIn("private", str(error.exception))

    def test_locked_card_never_reads_or_writes_files(self):
        self.transport.card_state = 2
        with self.assertRaises(UimError):
            self.book()
        self.assertEqual([cmd for cmd, _ in self.transport.requests], [0x2F])

    def test_usim_pbr_is_readable_but_unsupported_metadata_is_not_written(self):
        self.transport.card_type = 2
        book = self.book()
        result = book.read()
        self.assertFalse(result["can_add"])
        self.assertEqual(result["entries"][0]["name"], "First")
        with self.assertRaises(UimError):
            book.add("Alice", "123")
        self.assertEqual(self.transport.writes, [])


class FakeBus:
    def __init__(self):
        self.owner, self.iccid = ":1.9", "89123456789012345678"
        self.port, self.port_type = "wwan0qmi0", 6
    def call(self, *args, **kwargs):
        return self.owner
    def objects(self, **kwargs):
        return {MP + "/Modem/0": {MODEM: {"State": 8, "UnlockRequired": 1, "Sim": MP + "/SIM/0",
                        "PrimaryPort": self.port, "Ports": [(self.port, self.port_type)]}},
                MP + "/SIM/0": {MM + ".Sim": {"SimIdentifier": self.iccid}}}


class BackendTests(unittest.TestCase):
    def setUp(self):
        self.bus = FakeBus()
        self.api = DeviceAPI(self.bus)
        self.calls, self.exports = [], []
        self.rows = [{"name": "Alice", "number": "+15550001", "callable": True, "file": 0x6F3A, "slot": 1}]
        self.vcard = export_vcards([{"name": "Bob", "number": "+15550002", "callable": True}])
        owner = self
        class SD:
            def __init__(self, **_kwargs): pass
            def __enter__(self): return self
            def __exit__(self, *_args): pass
            def files(self): return ["import.vcf"]
            def read(self, name): return owner.vcard
            def write(self, name, data): owner.exports.append((name, data))
        self.backend = ContactsBackend(lambda: self.api, helper=self.helper, sd_factory=SD)
        self.identity = selected_identity(self.api)
        self.backend.observe(self.identity)
        self.backend.jobs.get_nowait(); self.backend.jobs.task_done()
        self.backend.refresh_pending = False
        self.backend.refresh(self.api, self.identity)

    def helper(self, identity, operation, **args):
        self.calls.append((operation, deepcopy(args)))
        if operation == "read":
            return {"entries": deepcopy(self.rows), "capacity": 4, "used": len(self.rows), "free": 4 - len(self.rows),
                    "can_add": True, "record_size": 40, "status": "Contacts are stored on the SIM."}
        rows = args["records"] if operation == "add_many" else [args]
        for row in rows:
            self.rows.append({**row, "callable": True, "file": 0x6F3A, "slot": len(self.rows) + 1})
        return {"completed": len(rows)}

    def queue(self, action, rid="action001", **args):
        return self.backend.dispatch("contacts.action", {"action": action, "request_id": rid,
                                      "sim_token": self.identity["token"], **args})

    def execute_one(self):
        rid, args = self.backend.jobs.get_nowait()
        try:
            self.backend.execute(self.api, rid, args)
        finally:
            self.backend.jobs.task_done()
        return self.backend.dispatch("contacts.operation", {"request_id": rid})

    def test_cached_lookup_and_pages_do_not_access_transport(self):
        before = len(self.calls)
        self.assertEqual(self.backend.resolve("+15550001"), "Alice")
        self.assertEqual(self.backend.dispatch("contacts.list", {})["entries"][0]["name"], "Alice")
        self.assertEqual(len(self.calls), before)
        self.backend.identity_at -= 6000
        self.assertEqual(self.backend.resolve("+15550001"), "")
        self.assertEqual(self.backend.dispatch("contacts.list", {})["entries"], [])

    def test_actual_mm_qrtr_name_is_normalized_only_for_owned_qmi_port(self):
        self.bus.port = "qrtr0"
        self.assertEqual(selected_identity(self.api)["endpoint"], "qrtr://0")
        self.bus.port = "qrtr12"
        self.assertEqual(selected_identity(self.api)["endpoint"], "qrtr://12")
        for invalid in ("qrtr-1", "qrtr4294967294", "../../qrtr0", "/dev/qrtr0", "ttyUSB0"):
            self.bus.port = invalid
            with self.assertRaises(DeviceError):
                selected_identity(self.api)
        self.bus.port, self.bus.port_type = "qrtr0", 10
        with self.assertRaises(DeviceError):
            selected_identity(self.api)

    def test_identity_change_discards_names_and_preview(self):
        self.backend.preview = {"rows": [{"name": "Secret"}]}
        self.backend.observe(None)
        self.assertEqual(self.backend.records, [])
        self.assertIsNone(self.backend.preview)
        self.assertEqual(self.backend.resolve("+15550001"), "")
        self.assertFalse(self.backend.snapshot()["can_add"])

    def test_add_is_queued_deduped_and_only_then_writes(self):
        self.queue("add", name="Bob", number="+15550002")
        self.queue("add", name="Bob", number="+15550002")
        self.assertEqual([op for op, _ in self.calls], ["read"])
        self.assertEqual(self.backend.jobs.qsize(), 1)
        self.assertEqual(self.execute_one()["state"], "succeeded")
        self.assertEqual(self.backend.resolve("+15550002"), "Bob")
        with self.assertRaises(DeviceError):
            self.queue("add", name="Different", number="123")

    def test_changed_sim_queued_action_does_not_write(self):
        self.queue("add", name="Bob", number="123")
        self.bus.iccid = "89999999999999999999"
        with self.assertRaises(DeviceError):
            self.execute_one()
        self.assertFalse(any(op == "add" for op, _ in self.calls))

    def test_import_preview_has_no_write_until_explicit_import(self):
        self.queue("import_preview", file_name="import.vcf")
        preview = self.execute_one()
        self.assertEqual(preview["count"], 1)
        self.assertFalse(any(op.startswith("add") for op, _ in self.calls))
        self.queue("import", rid="import001", preview_id=preview["preview_id"])
        self.assertEqual(self.execute_one()["state"], "succeeded")
        self.assertEqual(self.backend.resolve("+15550002"), "Bob")
        self.assertIsNone(self.backend.preview)

    def test_expired_preview_never_writes(self):
        self.queue("import_preview", file_name="import.vcf")
        preview = self.execute_one()
        self.backend.preview["expires"] = 0
        self.queue("import", rid="import002", preview_id=preview["preview_id"])
        with self.assertRaises(DeviceError):
            self.execute_one()
        self.assertFalse(any(op.startswith("add") for op, _ in self.calls))

    def test_export_goes_only_to_injected_sd_transport(self):
        self.queue("export")
        self.assertEqual(self.execute_one()["state"], "succeeded")
        self.assertEqual(len(self.exports), 1)
        self.assertEqual(import_vcards(self.exports[0][1])[0]["name"], "Alice")


class SDIdentityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.sys, self.dev = self.root / "sys", self.root / "dev"
        self.card = self.sys / "devices/platform/mmc_host/mmc1/mmc1:0001"
        self.parent = self.card / "block/mmcblk1"
        self.part = self.parent / "mmcblk1p1"
        self.part.mkdir(parents=True)
        (self.parent / "device").symlink_to(self.card, target_is_directory=True)
        (self.card / "type").write_text("SD\n")
        (self.card / "cid").write_text("1" * 32)
        (self.parent / "removable").write_text("1\n")
        (self.part / "dev").write_text("179:9\n")
        (self.sys / "class/block").mkdir(parents=True)
        (self.sys / "class/block/mmcblk1").symlink_to(self.parent)
        (self.sys / "class/block/mmcblk1p1").symlink_to(self.part)
        (self.sys / "dev/block").mkdir(parents=True)
        (self.sys / "dev/block/179:9").symlink_to(self.part)
        self.dev.mkdir()
        self.node = self.dev / "mmcblk1p1"
        self.node.write_bytes(b"fixture, not a block device")

    def fixture_identity(self):
        real_lstat, node = Path.lstat, self.node
        def lstat(path, *args, **kwargs):
            if path == node:
                return SimpleNamespace(st_mode=stat.S_IFBLK | 0o600, st_rdev=os.makedev(179, 9))
            return real_lstat(path, *args, **kwargs)
        with patch.object(Path, "lstat", lstat):
            return sd_identity("mmcblk1p1", sys=self.sys, dev=self.dev)

    def test_requires_sd_type_removable_parent_and_real_block_node(self):
        self.assertEqual(self.fixture_identity()[1:3], (179, 9))
        with self.assertRaises(DeviceError):
            sd_identity("mmcblk1p1", sys=self.sys, dev=self.dev)
        for file, invalid in ((self.card / "type", "MMC"), (self.parent / "removable", "0")):
            old = file.read_text(); file.write_text(invalid)
            with self.assertRaises(DeviceError):
                self.fixture_identity()
            file.write_text(old)

    def test_usb_alias_and_arbitrary_paths_are_rejected(self):
        for name in ("sda1", "../mmcblk1p1", "mmcblk1", "loop0", "/dev/mmcblk1p1"):
            with self.assertRaises(DeviceError):
                sd_identity(name, sys=self.sys, dev=self.dev)

    def test_card_replacement_changes_validated_identity(self):
        before = self.fixture_identity()
        (self.card / "cid").write_text("2" * 32)
        self.assertNotEqual(before, self.fixture_identity())

    def test_transfer_io_rejects_symlink_traversal_overwrite_and_oversized_files(self):
        folder = self.root / "transfer"; folder.mkdir()
        transfer = SDTransfer(writable=True)
        transfer.folderfd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
        self.addCleanup(os.close, transfer.folderfd)
        transfer.verify = lambda: None
        (folder / "link.vcf").symlink_to(self.root / "private")
        with self.assertRaises(OSError):
            transfer.read("link.vcf")
        for name in ("../outside.vcf", "/tmp/outside.vcf", "other.txt"):
            with self.assertRaises(DeviceError):
                transfer.write(name, b"test")
        transfer.write("contacts.vcf", b"bounded contact fixture")
        with self.assertRaises(FileExistsError):
            transfer.write("contacts.vcf", b"overwrite")
        self.assertEqual(transfer.read("contacts.vcf"), b"bounded contact fixture")
        (folder / "huge.vcf").write_bytes(b"X" * 262145)
        self.assertNotIn("huge.vcf", transfer.files())


if __name__ == "__main__":
    unittest.main()
