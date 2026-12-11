# SPDX-License-Identifier: GPL-2.0-only
"""Verify the compiled production DT cannot probe unverified Pixi hardware."""
import copy
import os
from pathlib import Path
import struct
import unittest

from camera_wiring import validate_unbound_camera_dtb
from captured import parse_fdt

CCI = "/soc@0/cci@1b0c000"
CAMSS = "/soc@0/camss@1b0ac00"


def block(compatible, address, size):
    return {"compatible": compatible + b"\0", "status": b"disabled\0",
            "reg": struct.pack(">II", address, size)}


class CameraWiringTests(unittest.TestCase):
    def setUp(self):
        self.nodes = {CCI: block(b"qcom,msm8916-cci", 0x1b0c000, 0x1000),
                      CAMSS: block(b"qcom,msm8916-camss", 0x1b0ac00, 0x200),
                      CCI+"/i2c-bus@0": {}, CAMSS+"/ports": {}, CAMSS+"/ports/port@0": {}}

    def verify(self, nodes=None):
        return validate_unbound_camera_dtb(b"", lambda _: self.nodes if nodes is None else nodes)

    def test_named_controllers_are_inert(self):
        receipt = self.verify()
        self.assertFalse(receipt["sensor_activation_verified"])
        self.assertEqual(receipt["camss"], {"path": CAMSS, "status": "disabled"})
        self.assertEqual(receipt["cci"], {"path": CCI, "status": "disabled"})

    def test_rejects_enabled_missing_duplicate_or_mismatched_controller(self):
        for state in (None, b"okay\0", b"reserved\0"):
            for controller in (CCI, CAMSS):
                with self.subTest(state=state, controller=controller):
                    nodes = copy.deepcopy(self.nodes)
                    nodes[controller]["status"] = state
                    with self.assertRaisesRegex(ValueError, "must stay disabled"):
                        self.verify(nodes)
        for duplicate in (False, True):
            nodes = copy.deepcopy(self.nodes)
            entry = nodes.pop(CCI)
            if duplicate:
                nodes[CCI] = entry
                nodes[CCI+"duplicate"] = entry
            with self.assertRaisesRegex(ValueError, "exactly one"):
                self.verify(nodes)
        nodes = copy.deepcopy(self.nodes)
        nodes[CAMSS]["reg"] = b"\0"*8
        with self.assertRaisesRegex(ValueError, "SoC address"):
            self.verify(nodes)

    def test_rejects_wiring_even_hidden_beneath_disabled_blocks(self):
        for path, properties in (
            (CCI+"/i2c-bus@0/camera@2", {"compatible": b"example,sensor\0"}),
            (CAMSS+"/ports/port@0/endpoint", {"remote-endpoint": b"\0\0\0\1"}),
            (CAMSS+"/ports/port@0", {"remote-endpoint": b"\0\0\0\1"}),
        ):
            with self.subTest(path=path):
                nodes = dict(self.nodes)
                nodes[path] = properties
                with self.assertRaisesRegex(ValueError, "sensor or connected endpoint"):
                    self.verify(nodes)

    @unittest.skipUnless(os.environ.get("ALCATEL_TEST_MAINLINE_DTB"), "no compiled Pixi DTB fixture")
    def test_actual_compiled_board_dtb(self):
        path = Path(os.environ["ALCATEL_TEST_MAINLINE_DTB"])
        result = validate_unbound_camera_dtb(path.read_bytes(), parse_fdt)
        self.assertEqual(result["cci"]["path"], CCI)
        self.assertEqual(result["camss"]["path"], CAMSS)
