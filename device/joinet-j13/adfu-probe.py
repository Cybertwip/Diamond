#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Inspect standard USB descriptors for the observed J13 recovery interface.

No interface claim, endpoint traffic, vendor request, reset, or storage access.
The observed USB identity is shared by Actions devices and cannot identify the
J13 board by itself. Native ADFU firmware operations remain disabled.
"""
from __future__ import annotations
import argparse
import json
import sys
import time

VID = PID = 0x10D6
EXPECTED = {
    "configuration": 1,
    "interface": 0,
    "alternate_setting": 0,
    "class": 0xFF,
    "subclass": 0xFF,
    "protocol": 0xFF,
    "endpoints": [
        {"address": 0x01, "direction": "OUT", "type": "bulk", "max_packet_bytes": 512},
        {"address": 0x82, "direction": "IN", "type": "bulk", "max_packet_bytes": 512},
    ],
}
USB_TYPES = ("control", "isochronous", "bulk", "interrupt")

class ProbeError(Exception):
    pass


def describe(dev):
    interfaces = []
    for cfg in dev:
        for intf in cfg:
            endpoints = [
                {"address": int(ep.bEndpointAddress),
                 "direction": "IN" if int(ep.bEndpointAddress) & 0x80 else "OUT",
                 "type": USB_TYPES[int(ep.bmAttributes) & 3],
                 "max_packet_bytes": int(ep.wMaxPacketSize)}
                for ep in intf
            ]
            interfaces.append({"configuration": int(cfg.bConfigurationValue),
                               "interface": int(intf.bInterfaceNumber),
                               "alternate_setting": int(intf.bAlternateSetting),
                               "class": int(intf.bInterfaceClass),
                               "subclass": int(intf.bInterfaceSubClass),
                               "protocol": int(intf.bInterfaceProtocol),
                               "endpoints": sorted(endpoints, key=lambda e: e["address"])})
    # Reject extra interfaces/configurations, not just a matching endpoint pair.
    matches = (int(dev.idVendor) == VID and int(dev.idProduct) == PID and
               int(dev.bNumConfigurations) == 1 and interfaces == [EXPECTED])
    return {"schema": "diamond.j13-adfu-descriptors.v1",
            "expected_board": "joinet-j13",
            "transport": "usb-standard-descriptors-only",
            "vid_pid": f"{int(dev.idVendor):04x}:{int(dev.idProduct):04x}",
            "configuration_count": int(dev.bNumConfigurations),
            "interfaces": interfaces,
            "descriptor_match": matches,
            "board_identity_verified": False,
            "recovery_protocol_verified": False,
            "physical_offsets_verified": False,
            "partition_access_supported": False,
            "flash_enabled": False,
            "reboot_supported": False,
            "note": "Descriptor match is consistent with the observed Actions recovery interface, not proof of board identity."}


def probe(find, wait=0, *, now=time.monotonic, sleep=time.sleep):
    deadline = now() + wait
    while True:
        devices = list(find(find_all=True, idVendor=VID, idProduct=PID))
        if len(devices) > 1:
            raise ProbeError("Multiple Actions devices detected. Disconnect all except the J13.")
        if devices:
            return describe(devices[0])
        remaining = deadline - now()
        if remaining <= 0:
            raise ProbeError("Actions USB device not detected. Power off J13, hold Volume Up, then connect its USB data cable.")
        sleep(min(0.25, remaining))


def wait_seconds(value):
    try:
        value = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("wait must be an integer from 0 to 120") from exc
    if not 0 <= value <= 120:
        raise argparse.ArgumentTypeError("wait must be an integer from 0 to 120")
    return value


def main(argv=None, *, find=None):
    p = argparse.ArgumentParser(prog="./flash joinet-j13 adfu", description=__doc__)
    p.add_argument("action", nargs="?", default="probe", choices=("probe", "status"))
    p.add_argument("--wait", type=wait_seconds, default=0, help="wait for recovery USB detection (0–120 seconds)")
    args = p.parse_args(argv)
    try:
        if find is None:
            try:
                import usb.core
            except ImportError as exc:
                raise ProbeError("PyUSB is required: python3 -m pip install pyusb. Install libusb if its backend is missing.") from exc
            find = usb.core.find
        if args.wait:
            print("Waiting for Actions USB recovery enumeration...", file=sys.stderr, flush=True)
        report = probe(find, args.wait)
        print(json.dumps(report, indent=2))
        if not report["descriptor_match"]:
            print("Unexpected USB descriptor layout; no board identity or firmware operation authorized.", file=sys.stderr)
            return 2
        return 0
    except (ProbeError, OSError, ValueError) as exc:
        print(f"J13 ADFU detection stopped: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        # PyUSB backend errors vary by platform. No privileged fallback.
        print(f"J13 ADFU descriptor query failed ({type(exc).__name__}): {exc}", file=sys.stderr)
        return 1

if __name__ == "__main__":
    raise SystemExit(main())
