#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Build a read-only OEM firmware partition contract from the measured GPT."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from gpt import load_capture

NAMES = ("modem", "persist", "modemst1", "modemst2", "fsg", "fsc", "tctpersist")


def profile_for_capture(capture_path: Path) -> dict:
    capture = load_capture(capture_path)
    partitions = {}
    for name in NAMES:
        matches = [p for p in capture["partitions"] if p["name"] == name]
        if len(matches) != 1:
            raise ValueError("firmware requires exactly one measured GPT partition: " + name)
        part = matches[0]
        if not 1 <= part["num_sectors"] <= 512 * 1024:
            raise ValueError("OEM firmware/NV partition exceeds the bounded profile: " + name)
        partitions[name] = {"start_sector": part["start_sector"], "num_sectors": part["num_sectors"]}
    primary = capture["gpt"]["primary"]
    return {
        "schema": "diamond.pixi7.oem-firmware.v1", "board": "alcatel-pixi7",
        "disk_sectors": capture["disk_sectors"], "sector_size": 512,
        "gpt_prefix_sectors": primary["num_sectors"], "gpt_prefix_sha256": primary["sha256"],
        "stock_boot_sha256": capture["boot"]["sha256"], "partitions": partitions,
        "mount_policy": {"modem": "vfat:ro,nodev,nosuid,noexec,shortname=lower",
                         "persist": "ext4:ro,noload,nodev,nosuid,noexec",
                         "tctpersist": "ext4:ro,noload,nodev,nosuid,noexec"},
        "firmware_view": "/run/mixos-firmware/files",
        "firmware_families": ["wcnss", "mba", "modem"],
        "nv_policy": "Same-device persist or modem only; imported Android-tree NV is not verified and is not a fallback.",
        "wifi_address_source": "Same-device tctpersist/data/param/macaddr, as used by the captured board's wcnss_qmi_client.c; validate unicast address before use.",
        "modem_start_policy": "Explicit modem-start after the remote-filesystem service is ready; start never starts the modem.",
        "device_write_operations": [],
    }


def render_profile(profile: dict) -> str:
    if profile.get("schema") != "diamond.pixi7.oem-firmware.v1":
        raise ValueError("unexpected firmware profile")
    values = {"SCHEMA": profile["schema"], "DISK_SECTORS": profile["disk_sectors"],
              "GPT_PREFIX_SECTORS": profile["gpt_prefix_sectors"],
              "GPT_PREFIX_SHA256": profile["gpt_prefix_sha256"]}
    if len(values["GPT_PREFIX_SHA256"]) != 64 or any(c not in "0123456789abcdef" for c in values["GPT_PREFIX_SHA256"]):
        raise ValueError("firmware profile has invalid GPT hash")
    if (type(values["DISK_SECTORS"]) is not int or not 34 < values["DISK_SECTORS"] < 2**32
            or type(values["GPT_PREFIX_SECTORS"]) is not int or not 2 <= values["GPT_PREFIX_SECTORS"] <= 131072):
        raise ValueError("firmware profile has invalid disk geometry")
    for name in NAMES:
        part = profile["partitions"][name]
        if (type(part.get("start_sector")) is not int or type(part.get("num_sectors")) is not int
                or part["start_sector"] < 34 or not 1 <= part["num_sectors"] <= 512 * 1024
                or part["start_sector"] + part["num_sectors"] >= values["DISK_SECTORS"]):
            raise ValueError("firmware profile partition is outside measured disk bounds")
        for suffix, field in (("START", "start_sector"), ("SECTORS", "num_sectors")):
            value = part[field]
            if type(value) is not int or value <= 0:
                raise ValueError("firmware profile has invalid measured geometry")
            values[name.upper() + "_" + suffix] = value
    return "# Capture-bound OEM firmware; parsed as data, never sourced as shell.\n" + "".join(
        f"{key}={value}\n" for key, value in values.items())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    profile = profile_for_capture(args.capture)
    content = render_profile(profile)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(content)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        profile["profile_sha256"] = hashlib.sha256(content.encode()).hexdigest()
        args.report.write_text(json.dumps(profile, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
