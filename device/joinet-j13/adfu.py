#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Read the J13 recovery identity and check for standard storage support."""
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


# Only fixed, data-IN operations. A successful vendor inquiry alone does
# not establish that the device implements standard mass-storage commands.
QUERIES = {
    "ADFU inquiry": (b"\xcc" + bytes(6) + struct.pack("<H", INFO_LENGTH) + bytes(7), INFO_LENGTH),
    "SCSI inquiry": (bytes.fromhex("12 00 00 00 24 00"), 36),
    "read capacity": (b"\x25" + bytes(9), 8),
}


def read_query(device, operation):
    command, length = QUERIES[operation]
    packet = CBW.pack(b"USBC", 0, length, 0x80, 0, len(command), command)
    if device.write(0x01, packet, TIMEOUT) != CBW.size:
        raise ValueError(f"incomplete {operation}")
    data = bytes(device.read(0x82, 512, TIMEOUT))
    if len(data) == CSW.size and data.startswith(b"USBS"):
        status, data = data, b""
    else:
        status = bytes(device.read(0x82, 512, TIMEOUT))
    if len(status) != CSW.size:
        raise ValueError(f"missing {operation} command status")
    signature, tag, residue, result = CSW.unpack(status)
    if signature != b"USBS" or tag != 0 or result or residue or len(data) != length:
        raise ValueError(f"invalid {operation} response (status {result}, length {len(data)}, residue {residue})")
    return data


def inquiry(device):
    info = probe["describe"](device)
    if not info["descriptor_match"]:
        raise ValueError("unexpected Actions USB descriptor layout")
    # No configuration changes or kernel driver detach. A short transfer is
    # terminal. Never retry, clear a halt, or send a different command.
    if device.get_active_configuration().bConfigurationValue != 1:
        raise ValueError("expected active recovery configuration 1")
    data = read_query(device, "ADFU inquiry")
    return dict(schema="diamond.j13-adfu-inquiry.v1", vid_pid=info["vid_pid"],
                product_code=data[7:9].hex() if data.startswith(b"\0CADFUD") else None,
                matches_observed_inquiry=data.hex() == OBSERVED,
                reply_hex=data.hex(), reply_ascii="".join(chr(b) if 32 <= b < 127 else "." for b in data),
                board_identity_verified=False, flash_enabled=False)


def storage_info(device):
    report = inquiry(device)
    if not report["matches_observed_inquiry"]:
        raise ValueError("unexpected J13 recovery response")
    report.update(schema="diamond.j13-adfu-storage.v1", direct_access=False, capacity_bytes=None)
    operation = "SCSI inquiry"
    try:
        data = read_query(device, operation)
        if data[0] != 0 or data[4] < 31 or not data[8:32].strip(b"\x00 "):
            raise ValueError("no direct-access logical unit identified")
        report.update(vendor=data[8:16].decode("ascii").strip(), product=data[16:32].decode("ascii").strip())
        operation = "read capacity"
        last, sector = struct.unpack(">II", read_query(device, operation))
        if last in (0, 0xffffffff) or sector not in (512, 1024, 2048, 4096):
            raise ValueError("unrecognized logical disk geometry")
        report.update(direct_access=True, sector_bytes=sector, capacity_bytes=(last + 1) * sector)
    except (OSError, ValueError) as exc:
        report.update(stopped_at=operation, reason=str(exc))
    return report


def connected_inquiry(*, storage=False):
    import usb.core
    import usb.util
    devices = list(usb.core.find(find_all=True, idVendor=probe["VID"], idProduct=probe["PID"]))
    if len(devices) != 1:
        raise ValueError("connect exactly one J13 in ADFU mode")
    device = devices[0]
    try:
        return storage_info(device) if storage else inquiry(device)
    finally:
        usb.util.dispose_resources(device)


if __name__ == "__main__":
    if sys.argv[1:] not in (["info"], ["storage"]):
        sys.exit("Usage: ./flash joinet-j13 adfu {info,storage}")
    try:
        report = connected_inquiry(storage=sys.argv[1] == "storage")
        print(json.dumps(report, indent=2))
        if not report["matches_observed_inquiry"]:
            sys.exit("Unexpected J13 ADFU inquiry response.")
        if report.get("direct_access") is False:
            sys.exit("No verified storage access. No partition data read.")
    except (ImportError, OSError, ValueError, RuntimeError) as exc:
        sys.exit(f"ADFU identification failed: {exc}")
