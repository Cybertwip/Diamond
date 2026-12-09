# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Synthetic bounded snapshots only; no hardware or captured dump bytes."""
import hashlib
import importlib.util
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch


SPEC = importlib.util.spec_from_file_location(
    "pixi7_printk_tested", Path(__file__).resolve().parents[1] / "printk_log.py")
printk = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(printk)
COUNT, TEXT_SIZE, ID_MASK, U32 = 4096, 131072, 0x3fffffff, 0xffffffff
FINGERPRINT = b"synthetic immutable code fixture".ljust(492, b"\0")


def record_id(sequence):
    return (sequence - COUNT) & ID_MASK


class Snapshot:
    def __init__(self):
        self.records = bytearray(409600)
        self.text = bytearray(TEXT_SIZE)
        self.fields = dict(printk.PROFILE["expected"])
        self.fields.update(head_id=0x3fffefff, tail_id=0x3fffefff,
                           last_finalized_seq=0, text_head_lpos=0xfffe0000,
                           text_tail_lpos=0xfffe0000, fail=0)
        struct.pack_into("<Q", self.records, 0, (1 << 64) - COUNT)
        struct.pack_into("<III", self.records, 360448 + 4095 * 12, 0xffffefff, 1, 1)

    def add(self, sequence, message=b"test", *, state=2, begin=None, no_data=None):
        rid, index = record_id(sequence), sequence % COUNT
        if no_data is not None:
            begin = end = no_data
        elif message == b"":
            begin = end = 3
        else:
            begin = self.fields["text_head_lpos"] if begin is None else begin
            block_bytes = (len(message) + 4 + 3) & ~3
            end = (begin + block_bytes) & U32
            if begin >> 17 != end >> 17:
                end = ((end & ~(TEXT_SIZE - 1)) + block_bytes) & U32
                text_offset = 4
                struct.pack_into("<I", self.text, 0, rid)
            else:
                text_offset = (begin & (TEXT_SIZE - 1)) + 4
            struct.pack_into("<I", self.text, begin & (TEXT_SIZE - 1), rid)
            self.text[text_offset:text_offset + len(message)] = message
            self.fields["text_head_lpos"] = end
        struct.pack_into("<III", self.records, 360448 + index * 12,
                         rid | state << 30, begin, end)
        struct.pack_into("<QQHBBI", self.records, index * 88,
                         sequence, 1234567000 + sequence, len(message), 0, 6 << 5, 1)
        self.fields["head_id"] = rid
        if state == 2:
            self.fields["last_finalized_seq"] = sequence & U32
        return begin, end

    def bounds(self, first_sequence, last_sequence):
        self.fields["tail_id"] = record_id(first_sequence)
        self.fields["head_id"] = record_id(last_sequence)

    def files(self):
        raw = {"fingerprint.bin": FINGERPRINT,
               "prb.bin": struct.pack("<I", self.fields["prb"]),
               "length.bin": struct.pack("<I", self.fields["log_buf_len"]),
               "ring.bin": struct.pack("<12I", *(self.fields[name] for name in
                                                 printk.PROFILE["layout"]["ring_field_names"])),
               "records.bin": bytes(self.records), "text.bin": bytes(self.text)}
        raw.update({item["filename"]: raw[item["repeat_of"]]
                    for item in printk.PROFILE["repeated_ranges"]})
        return raw


class PrintkLogTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)
        # Only the fingerprint digest is replaced for these synthetic snapshots.
        # Production ranges, pointers, sizes, layouts and decoder remain exact.
        fingerprint = patch.object(printk, "_FINGERPRINT_SHA256", hashlib.sha256(FINGERPRINT).hexdigest())
        fingerprint.start()
        self.addCleanup(fingerprint.stop)
        self.snapshot = Snapshot()

    def write(self, files=None):
        files = self.snapshot.files() if files is None else files
        for name, data in files.items():
            (self.directory / name).write_bytes(data)
        return files

    def decode(self):
        self.write()
        return printk.decode_snapshot(self.directory)

    def test_finalized_messages_decode_in_sequence_and_preserve_every_raw_byte(self):
        self.snapshot.add(0, b"Linux test")
        self.snapshot.add(1, b"display probe")
        files = self.write()
        text, report = printk.decode_snapshot(self.directory)
        self.assertEqual(text, "[    1.234567] Linux test\n[    1.234567] display probe\n")
        self.assertEqual(report["status"], "decoded")
        self.assertEqual(report["finalized_records"], 2)
        self.assertEqual(report["omitted_records"], 0)
        self.assertEqual(report["bootstrap_descriptors"], 1)
        self.assertEqual((report["first_sequence"], report["last_sequence"]), (0, 1))
        self.assertEqual(sum(printk.SNAPSHOT_FILES.values()), 541276)
        self.assertEqual({path.name for path in self.directory.iterdir()}, set(files))
        for name, data in files.items():
            self.assertEqual((self.directory / name).read_bytes(), data)
            self.assertEqual(report["raw_files"][name]["sha256"], hashlib.sha256(data).hexdigest())

    def test_initial_bootstrap_is_empty_and_does_not_claim_linux_never_ran(self):
        text, report = self.decode()
        self.assertEqual(text, "")
        self.assertEqual(report["status"], "no-finalized-records")
        self.assertEqual(report["finalized_records"], 0)
        self.assertEqual(report["omitted_records"], 0)
        self.assertEqual(report["bootstrap_descriptors"], 1)
        self.assertIn("does not distinguish", report["diagnostic"])
        self.assertTrue(any("earlier boot" in line for line in report["freshness_limitations"]))

    def test_unfinalized_reusable_and_lost_records_are_counted_and_not_invented(self):
        self.snapshot.add(0, b"finished")
        self.snapshot.add(1, b"reserved secret", state=0)
        self.snapshot.add(2, b"committed secret", state=1)
        self.snapshot.add(3, b"reused secret", state=3)
        self.snapshot.add(4, b"lost secret", no_data=1)
        text, report = self.decode()
        self.assertIn("finished", text)
        self.assertNotIn("secret", text)
        self.assertEqual(report["omitted_records"], 4)
        for reason in ("reserved", "committed", "reusable", "lost_text"):
            self.assertEqual(report["skipped"][reason], 1)

    def test_descriptor_id_mismatch_omits_only_affected_record(self):
        self.snapshot.add(0, b"bad")
        self.snapshot.add(1, b"good")
        struct.pack_into("<I", self.snapshot.records, 360448, (2 << 30) | record_id(4096))
        text, report = self.decode()
        self.assertNotIn("bad", text)
        self.assertIn("good", text)
        self.assertEqual(report["skipped"]["descriptor_id_mismatch"], 1)

    def test_sequence_index_and_id_must_match(self):
        self.snapshot.add(0, b"bad")
        struct.pack_into("<Q", self.snapshot.records, 0, 1)
        text, report = self.decode()
        self.assertEqual(text, "")
        self.assertEqual(report["skipped"]["invalid_sequence"], 1)

    def test_64_bit_sequence_coherence_rejects_outlier_with_same_low_id(self):
        for sequence in range(3):
            self.snapshot.add(sequence, f"message{sequence}".encode())
        struct.pack_into("<Q", self.snapshot.records, 88, (1 << 30) + 1)
        text, report = self.decode()
        self.assertIn("message0", text)
        self.assertNotIn("message1", text)
        self.assertIn("message2", text)
        self.assertEqual(report["skipped"]["inconsistent_sequence"], 1)

    def test_tied_sequence_contradiction_is_not_guessed(self):
        self.snapshot.add(0, b"one")
        self.snapshot.add(1, b"two")
        struct.pack_into("<Q", self.snapshot.records, 88, (1 << 30) + 1)
        text, report = self.decode()
        self.assertEqual(text, "")
        self.assertEqual(report["skipped"]["inconsistent_sequence"], 2)

    def test_descriptor_id_wrap_is_valid(self):
        self.snapshot.add(4095, b"before ID wrap")
        self.snapshot.add(4096, b"after ID wrap")
        self.snapshot.bounds(4095, 4096)
        text, report = self.decode()
        self.assertEqual(report["metadata"]["active_descriptors"], 2)
        self.assertEqual(report["finalized_records"], 2)
        self.assertLess(text.index("before"), text.index("after"))

    def test_text_wrap_and_32_bit_logical_position_overflow(self):
        self.snapshot.fields["text_tail_lpos"] = 0xfffffff8
        self.snapshot.add(0, b"wrapped message", begin=0xfffffff8)
        text, report = self.decode()
        self.assertIn("wrapped message", text)
        self.assertEqual(report["finalized_records"], 1)
        self.assertLess(report["metadata"]["text_head_lpos"], 64)

    def test_text_wrap_without_integer_overflow(self):
        self.snapshot.fields["text_tail_lpos"] = TEXT_SIZE - 8
        self.snapshot.add(0, b"normal wrap", begin=TEXT_SIZE - 8)
        text, report = self.decode()
        self.assertIn("normal wrap", text)
        self.assertEqual(report["finalized_records"], 1)

    def test_empty_finalized_line_is_a_record(self):
        self.snapshot.add(0, b"")
        text, report = self.decode()
        self.assertEqual(text, "[    1.234567] \n")
        self.assertEqual(report["finalized_records"], 1)

    def test_payload_length_cannot_exceed_block(self):
        self.snapshot.add(0, b"short")
        struct.pack_into("<H", self.snapshot.records, 16, 65535)
        text, report = self.decode()
        self.assertEqual(text, "")
        self.assertEqual(report["skipped"]["invalid_text_length"], 1)

    def test_block_id_mismatch_is_not_decoded(self):
        self.snapshot.add(0, b"wrong owner")
        struct.pack_into("<I", self.snapshot.text, 0, 123)
        text, report = self.decode()
        self.assertEqual(text, "")
        self.assertEqual(report["skipped"]["block_id_mismatch"], 1)

    def test_wrapped_original_and_relocated_id_both_must_match(self):
        self.snapshot.fields["text_tail_lpos"] = 0xfffffff8
        self.snapshot.add(0, b"wrapped message", begin=0xfffffff8)
        struct.pack_into("<I", self.snapshot.text, TEXT_SIZE - 8, 123)
        text, report = self.decode()
        self.assertEqual(text, "")
        self.assertEqual(report["skipped"]["block_id_mismatch"], 1)

    def test_unaligned_and_multiring_blocks_are_omitted(self):
        self.snapshot.add(0, b"bad")
        for begin, end in ((0xfffe0001, 0xfffe0008), (0xfffa0000, 8), (1, 3)):
            with self.subTest(begin=begin, end=end):
                struct.pack_into("<II", self.snapshot.records, 360448 + 4, begin, end)
                text, report = self.decode()
                self.assertEqual(text, "")
                self.assertEqual(report["skipped"]["invalid_block"], 1)

    def test_record_outside_live_text_window_is_omitted(self):
        self.snapshot.add(0, b"discarded")
        self.snapshot.fields["text_tail_lpos"] += 4
        text, report = self.decode()
        self.assertEqual(text, "")
        self.assertEqual(report["skipped"]["outside_text_window"], 1)

    def test_control_and_invalid_utf8_bytes_are_escaped(self):
        self.snapshot.add(0, b"line\n\x1b[2J\xff\r\x00\\" + " café".encode())
        text, _ = self.decode()
        self.assertEqual(text, "[    1.234567] line\n[    1.234567] \\x1b[2J\\xff\\x0d\\x00\\\\ café\n")
        self.assertNotIn("\x1b", text)

    def test_required_files_missing_truncated_oversized_or_linked_are_rejected(self):
        original = self.write()
        for name in printk.SNAPSHOT_FILES:
            for mode in ("missing", "truncated", "oversized", "symlink"):
                with self.subTest(name=name, mode=mode):
                    self.write(original)
                    path = self.directory / name
                    if mode == "missing":
                        path.unlink()
                    elif mode == "truncated":
                        path.write_bytes(original[name][:-1])
                    elif mode == "oversized":
                        path.write_bytes(original[name] + b"x")
                    else:
                        path.unlink()
                        path.symlink_to(self.directory / "not-a-snapshot")
                    with self.assertRaises(ValueError):
                        printk.decode_snapshot(self.directory)
                    if path.is_symlink():
                        path.unlink()

    def test_wrong_fingerprint_stops_before_ring_files(self):
        files = self.write()
        (self.directory / "fingerprint.bin").write_bytes(b"x" * 492)
        with patch.object(printk, "_read_exact", wraps=printk._read_exact) as reader:
            with self.assertRaisesRegex(ValueError, "fingerprint mismatch"):
                printk.decode_snapshot(self.directory)
            self.assertEqual([call.args[1] for call in reader.call_args_list], ["fingerprint.bin"])
        self.assertEqual((self.directory / "records.bin").read_bytes(), files["records.bin"])

    def test_every_profile_pointer_and_size_is_checked(self):
        for field in printk.PROFILE["expected"]:
            with self.subTest(field=field):
                original = self.snapshot.fields[field]
                self.snapshot.fields[field] ^= 4
                self.write()
                with patch.object(printk, "_read_exact", wraps=printk._read_exact) as reader:
                    with self.assertRaisesRegex(ValueError, "unsupported or unretained"):
                        printk.decode_snapshot(self.directory)
                    self.assertNotIn("records.bin", [call.args[1] for call in reader.call_args_list])
                self.snapshot.fields[field] = original

    def test_any_changed_repeated_metadata_is_rejected(self):
        for name in ("prb-after.bin", "length-after.bin", "ring-after.bin"):
            with self.subTest(name=name):
                files = self.write()
                changed = bytearray(files[name])
                changed[-1] ^= 1
                (self.directory / name).write_bytes(changed)
                with self.assertRaisesRegex(ValueError, "unstable printk metadata"):
                    printk.decode_snapshot(self.directory)

    def test_impossible_metadata_ranges_are_rejected_before_text(self):
        cases = ({"head_id": 0x80000000}, {"head_id": 4096, "tail_id": 0},
                 {"text_head_lpos": 1}, {"text_head_lpos": TEXT_SIZE + 4, "text_tail_lpos": 0})
        for changes in cases:
            with self.subTest(changes=changes):
                original = dict(self.snapshot.fields)
                self.snapshot.fields.update(changes)
                self.write()
                with self.assertRaises(ValueError):
                    printk.decode_snapshot(self.directory)
                self.snapshot.fields = original


if __name__ == "__main__":
    unittest.main()
