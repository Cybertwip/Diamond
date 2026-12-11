# SPDX-License-Identifier: GPL-2.0-only
"""Build guard: no unverified Pixi camera device may start probing."""
from __future__ import annotations

import struct


BLOCKS = {
    b"qcom,msm8916-cci": (0x01B0C000, 0x1000, "cci"),
    b"qcom,msm8916-camss": (0x01B0AC00, 0x200, "camss"),
}


def validate_unbound_camera_dtb(dtb, parse_fdt):
    nodes = parse_fdt(dtb)
    result = {"sensor_activation_verified": False}
    for compatible, (base, size, label) in BLOCKS.items():
        matches = [(path, props) for path, props in nodes.items()
                   if compatible in props.get("compatible", b"").split(b"\0")]
        if len(matches) != 1:
            raise ValueError(f"9006W camera requires exactly one MSM8916 {label} controller")
        path, props = matches[0]
        root_reg = props.get("reg", b"")
        if len(root_reg) < 8 or len(root_reg) % 8 or struct.unpack_from(">II", root_reg) != (base, size):
            raise ValueError(f"9006W camera {label} controller does not match its SoC address")
        if props.get("status") != b"disabled\0":
            raise ValueError(f"9006W camera {label} must stay disabled until wiring is verified")
        for child, properties in nodes.items():
            if not child.startswith(path + "/"):
                continue
            leaf = child.rsplit("/", 1)[-1].split("@", 1)[0]
            if (leaf not in {"ports", "port", "i2c-bus"} or
                    "compatible" in properties or "remote-endpoint" in properties):
                raise ValueError(f"9006W camera {label} cannot declare a sensor or connected endpoint yet")
        result[label] = {"path": path, "status": "disabled"}
    return result
