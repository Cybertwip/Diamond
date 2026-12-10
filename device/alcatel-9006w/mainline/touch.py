# SPDX-License-Identifier: GPL-2.0-only
"""Verify the GT967 mounting transform recovered from this board's stock kernel."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import struct

HERE = Path(__file__).resolve().parent
STOCK_SHA256 = "3ef71674442952d1b7ad1725debec3769406c3edfa9662206b02479d297fce90"
KERNEL_SHA256 = "6e6d2ff5f34b3c281afe3281e22c69f2fb251db9ee09f71be7bcb73a1d09e899"
BASE = 0xC0008000


def capture_touch_mount(stock: bytes) -> dict:
    """The DT dimensions alone do not identify the controller mounting."""
    if hashlib.sha256(stock).hexdigest() != STOCK_SHA256:
        raise ValueError("GT967 mounting is verified only for the captured 9006W stock boot SHA256; inspect another stock kernel before applying this transform")
    evidence = json.loads((HERE / "touch-mount-evidence.json").read_text())
    if (evidence["captured_inputs"]["stock_boot_sha256"] != STOCK_SHA256
            or evidence["captured_inputs"]["decompressed_kernel_sha256"] != KERNEL_SHA256):
        raise ValueError("GT967 mounting evidence identity differs")
    return {"evidence": "touch-mount-evidence.json", "stock_boot_sha256": STOCK_SHA256,
            "raw_controller_dimensions": [1024, 600],
            "kernel_evdev_dimensions": [600, 1024],
            "kernel_transform": "native_x = controller_y; native_y = 1023 - controller_x",
            "display_rotation_applied_in_userspace": True,
            "hardware_touch_tested": False}


def verify_stock_touch_kernel(kernel: bytes) -> dict:
    """Read-only, fixed-hash proof; no extracted stock bytes enter the release."""
    if hashlib.sha256(kernel).hexdigest() != KERNEL_SHA256:
        raise ValueError("stock kernel differs from the verified GT967 capture")
    # These are instruction facts in the supplied kernel, not an inference
    # from the generic gt9xx source (the stock model-specific source is absent).
    expected = {
        0xC059484C: 0xE26BBB01,  # rsb fp, fp, #1024 (controller X)
        0xC059486C: 0xE3A02035,  # ABS_MT_POSITION_X
        0xC0594870: 0xE59D3010,  # controller Y previously saved at sp+16
        0xC0594874: 0xEBFFBA37,  # input_event
        0xC0594880: 0xE3A02036,  # ABS_MT_POSITION_Y
        0xC0594884: 0xE1A0300B,  # fp = 1024 - controller X
        0xC0594888: 0xEBFFBA32,  # input_event
        0xC0595864: 0xE1D428B4,  # read stored raw X maximum
        0xC0595868: 0xE1D438B6,  # read stored raw Y maximum
        0xC0595870: 0xE1C428B6,  # swap maxima before input_set_abs_params
        0xC0595878: 0xE1C438B4,
    }
    for address, instruction in expected.items():
        if struct.unpack_from("<I", kernel, address - BASE)[0] != instruction:
            raise ValueError(f"GT967 stock instruction changed at {address:#x}")
    config_address = struct.unpack_from("<I", kernel, 0xC0594568 - BASE)[0]
    config = kernel[config_address - BASE:config_address - BASE + 228]
    if (config_address != 0xC0A5E38E or struct.unpack_from("<HH", config, 1) != (1024, 600)
            or hashlib.sha256(config).hexdigest() != "601cb1c88a7ed24271f5e234888063e0534ddf5a82af30d931ab2721e7d904d5"):
        raise ValueError("GT967 stock embedded configuration changed")
    return {"validated": True, "kernel_sha256": KERNEL_SHA256,
            "stock_transform": "native_x = controller_y; native_y = 1024 - controller_x",
            "raw_controller_dimensions": [1024, 600], "instruction_checks": len(expected)}


def validate_touch_dtb(dtb: bytes, parse) -> dict:
    nodes = parse(dtb)
    matching = [(path, props) for path, props in nodes.items()
                if b"goodix,gt967" in props.get("compatible", b"").split(b"\0")]
    if len(matching) != 1:
        raise ValueError("compiled DT must have exactly one GT967 touchscreen")
    path, props = matching[0]
    def cell(name, default=None):
        data = props.get(name)
        if data is None and default is not None:
            return default
        if data is None or len(data) != 4:
            raise ValueError("GT967 property must be one cell: " + name)
        return struct.unpack(">I", data)[0]
    if (cell("reg") != 0x5D or cell("touchscreen-size-x") != 1024
            or cell("touchscreen-size-y") != 600
            or cell("touchscreen-min-x", 0) != 0 or cell("touchscreen-min-y", 0) != 0
            or props.get("touchscreen-inverted-x") != b""
            or props.get("touchscreen-swapped-x-y") != b""
            or "touchscreen-inverted-y" in props):
        raise ValueError("GT967 controller ranges and invert-before-swap mounting differ from the verified stock driver")
    ancestor = path
    while ancestor:
        if nodes.get(ancestor, {}).get("status", b"okay\0") not in (b"okay\0", b"ok\0"):
            raise ValueError("GT967 touchscreen or its bus is disabled")
        ancestor = ancestor.rpartition("/")[0]
    return {"validated": True, "path": path, "raw_controller_dimensions": [1024, 600],
            "evdev_x_range": [0, 599], "evdev_y_range": [0, 1023],
            "invert_before_swap": True, "calibration_encoding": "v3-kernel-native-panel"}
