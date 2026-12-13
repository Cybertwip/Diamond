#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Actions recovery USB identification for the J13. No loader, reset or NAND access."""
from __future__ import annotations

import json
from pathlib import Path
import runpy
import struct
import sys

probe = runpy.run_path(str(Path(__file__).with_name("adfu-probe.py")))
# Actions ROM inquiry, common framing in ilyakurdyukov/actions_flash
# (actions_dump.c, adfu_info) and sonigeez/actions-adfu (rom_inquiry_cbw).
# It is a separate operation from the standard USB descriptor probe.
CBW = struct.Struct("<4sIIBBB16s")
CSW = struct.Struct("<4sIIB")
INFO_LENGTH = 18
TIMEOUT = 3000
OBSERVED = json.loads(Path(__file__).with_name("device.json").read_text())["boot"]["recovery_usb"]["inquiry_reply_hex"]


def inquiry_packet():
    command = bytearray(16)
    command[0] = 0xcc
    struct.pack_into("<H", command, 7, INFO_LENGTH)
    return CBW.pack(b"USBC", 0, INFO_LENGTH, 0x80, 0, len(command), command)


def inquiry(device):
    info = probe["describe"](device)
    if not info["descriptor_match"]:
        raise ValueError("unexpected Actions USB descriptor layout")
    # No configuration changes or kernel driver detach. A short transfer is
    # terminal. Never retry, clear a halt, or send a different command.
    if device.get_active_configuration().bConfigurationValue != 1:
        raise ValueError("expected active recovery configuration 1")
    if device.write(0x01, inquiry_packet(), TIMEOUT) != CBW.size:
        raise ValueError("incomplete ADFU inquiry")
    data = bytes(device.read(0x82, 512, TIMEOUT))
    if len(data) == CSW.size and data.startswith(b"USBS"):
        status, data = data, b""
    else:
        status = bytes(device.read(0x82, 512, TIMEOUT))
    if len(status) != CSW.size:
        raise ValueError("missing ADFU command status")
    signature, tag, residue, result = CSW.unpack(status)
    if signature != b"USBS" or tag != 0 or result or residue + len(data) != INFO_LENGTH or not data:
        raise ValueError(f"invalid ADFU inquiry response (status {result}, length {len(data)}, residue {residue})")
    return dict(schema="diamond.j13-adfu-inquiry.v1", vid_pid=info["vid_pid"],
                matches_observed_inquiry=data.hex() == OBSERVED,
                reply_hex=data.hex(), reply_ascii="".join(chr(b) if 32 <= b < 127 else "." for b in data),
                board_identity_verified=False, flash_enabled=False)


def connected_inquiry():
    import usb.core
    import usb.util
    devices = list(usb.core.find(find_all=True, idVendor=probe["VID"], idProduct=probe["PID"]))
    if len(devices) != 1:
        raise ValueError("connect exactly one J13 in ADFU mode")
    device = devices[0]
    try:
        return inquiry(device)
    finally:
        usb.util.dispose_resources(device)


if __name__ == "__main__":
    if len(sys.argv) != 1:
        sys.exit("Usage: ./flash joinet-j13 adfu info")
    try:
        report = connected_inquiry()
        print(json.dumps(report, indent=2))
        if not report["matches_observed_inquiry"]:
            sys.exit("Unexpected J13 ADFU inquiry response.")
    except (ImportError, OSError, ValueError, RuntimeError) as exc:
        sys.exit(f"ADFU identification failed: {exc}")
