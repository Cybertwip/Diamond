# SPDX-License-Identifier: GPL-2.0-only
"""Reject the old undersized modem buffer and any overlapping replacement."""
from copy import deepcopy
import os
from pathlib import Path
import struct
import unittest

from radio_memory import BASE, SIZE, STOCK_RMTFS, STOCK_RFSA, capture_radio_memory, reserved_memory_dtsi, validate_radio_memory_dtb


def cells(*values):
    return struct.pack(">" + "I" * len(values), *values)


def stock_fixture():
    nodes = {STOCK_RMTFS: {"compatible": b"qcom,sharedmem-uio\0", "reg": cells(BASE, SIZE), "qcom,client-id": cells(1)},
             "/memory/external_image__region@0": {"reg": cells(0, 0x86000000, 0, 0x800000)},
             "/memory/modem_adsp_region@0": {"reg": cells(0, 0x86800000, 0, 0x5500000)}}
    nodes.update({p: {"reg": cells(BASE + SIZE, 0x20000)} for p in STOCK_RFSA})
    return [{"nodes": nodes}, {"nodes": deepcopy(nodes)}]


def compiled_fixture():
    return {"/reserved-memory/rmtfs@86680000": {
        "compatible": b"qcom,rmtfs-mem\0", "reg": cells(0, BASE, 0, SIZE), "no-map": b"", "qcom,client-id": cells(1)},
        "/reserved-memory/rfsa@867e0000": {"reg": cells(0, 0x867e0000, 0, 0x20000)},
        "/reserved-memory/tz@86500000": {"reg": cells(0, 0x86500000, 0, 0x180000)},
        "/reserved-memory/mpss@86800000": {"reg": cells(0, 0x86800000, 0, 0x5500000)}}


class RadioMemory(unittest.TestCase):
    def test_stock_request_fits_exact_captured_region_without_changing_adjacent_memory(self):
        report = capture_radio_memory(stock_fixture())
        self.assertEqual(report["size"], 1441792)
        self.assertEqual(report["base"] + report["size"], 0x867e0000)
        self.assertIn("/delete-node/ reserved@86680000;", "\n".join(reserved_memory_dtsi(report)))
        self.assertFalse(report["writes_oem_nv"])
        self.assertTrue(validate_radio_memory_dtb(b"fixture", lambda _: compiled_fixture())["overlap_checked"])

    def test_capture_disagreement_or_other_client_is_rejected(self):
        for mutation in ("size", "client", "boundary", "missing"):
            entries = stock_fixture()
            if mutation == "size": entries[1]["nodes"][STOCK_RMTFS]["reg"] = cells(BASE, 0xe0000)
            elif mutation == "client":
                for e in entries: e["nodes"][STOCK_RMTFS]["qcom,client-id"] = cells(2)
            elif mutation == "boundary":
                for e in entries: e["nodes"][STOCK_RFSA[0]]["reg"] = cells(0x86800000, 0x20000)
            else: del entries[1]["nodes"][STOCK_RMTFS]
            with self.subTest(mutation=mutation), self.assertRaises(ValueError): capture_radio_memory(entries)

    def test_old_smaller_reservation_and_overlapping_reserved_slice_are_rejected(self):
        for mutation in ("size", "old-slice", "double", "guard-pages", "new-permissions"):
            nodes = compiled_fixture()
            rmtfs = nodes["/reserved-memory/rmtfs@86680000"]
            if mutation == "size": rmtfs["reg"] = cells(0, 0x86700000, 0, 0xe0000)
            elif mutation == "old-slice": nodes["/reserved-memory/reserved@86680000"] = {"reg": cells(0, BASE, 0, 0x80000)}
            elif mutation == "double": nodes["/reserved-memory/rmtfs@86700000"] = deepcopy(rmtfs)
            elif mutation == "guard-pages": rmtfs["qcom,use-guard-pages"] = b""
            else: rmtfs["qcom,vmid"] = cells(15)
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                validate_radio_memory_dtb(b"fixture", lambda _: nodes)

    @unittest.skipUnless(os.environ.get("ALCATEL_TEST_STOCK_BOOT"), "requires actual captured stock boot")
    def test_actual_captured_qcdt_entries_agree(self):
        from captured import stock_tree
        entries = stock_tree(Path(os.environ["ALCATEL_TEST_STOCK_BOOT"]).read_bytes())[2]
        self.assertEqual(capture_radio_memory(entries)["size"], 1441792)

    @unittest.skipUnless(os.environ.get("ALCATEL_TEST_MAINLINE_DTB"), "requires actual compiled board DT")
    def test_actual_compiled_board_memory(self):
        from captured import parse_fdt
        report = validate_radio_memory_dtb(Path(os.environ["ALCATEL_TEST_MAINLINE_DTB"]).read_bytes(), parse_fdt)
        self.assertTrue(report["validated"])


if __name__ == "__main__":
    unittest.main()
