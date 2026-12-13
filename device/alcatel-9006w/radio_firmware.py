#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Build a read-only OEM firmware partition contract from the measured GPT."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from gpt import load_capture
from device_profile import binding, is_device, load_device, load_layout

NAMES = ("modem", "persist", "modemst1", "modemst2", "fsg", "fsc", "tctpersist", "tunning")


def profile_for_capture(capture_path: Path) -> dict:
    return profile_for_inputs(capture_path)


def profile_for_inputs(capture_path: Path) -> dict:
    model_mode = is_device(capture_path)
    capture = load_layout(capture_path)
    partitions = {}
    for name in NAMES:
        matches = [p for p in capture["partitions"] if p["name"] == name]
        if len(matches) != 1:
            raise ValueError("firmware requires exactly one measured GPT partition: " + name)
        part = matches[0]
        if not 1 <= part["num_sectors"] <= 512 * 1024:
            raise ValueError("OEM firmware/NV partition exceeds the bounded profile: " + name)
        partitions[name] = {"start_sector": part["start_sector"], "num_sectors": part["num_sectors"]}
    primary = None if model_mode else capture["gpt"]["primary"]
    model = load_device(capture_path) if model_mode else None
    profile = {
        "schema": "diamond.pixi7.oem-firmware.v2" if model_mode else "diamond.pixi7.oem-firmware.v1", "board": "alcatel-pixi7",
        "disk_sectors": capture["disk_sectors"], "sector_size": 512,
        "stock_boot_sha256": model["provenance"]["stock_boot_sha256"] if model_mode else capture["boot"]["sha256"], "partitions": partitions,
        "mount_policy": {"modem": "vfat:ro,nodev,nosuid,noexec,shortname=lower",
                         "persist": "ext4:ro,noload,nodev,nosuid,noexec",
                         "tctpersist": "ext4:ro,noload,nodev,nosuid,noexec"},
        "firmware_view": "/run/diamond-firmware/files",
        "firmware_families": ["wcnss", "mba", "modem"],
        "nv_policy": "Same-device persist or modem only; imported Android-tree NV is not verified and is not a fallback.",
        "wifi_address_source": "Same-device tctpersist/data/param/macaddr, as used by the captured board's wcnss_qmi_client.c; validate unicast address before use.",
        "modem_start_policy": "Explicit modem-start after the remote-filesystem service is ready; start never starts the modem.",
        "device_write_operations": [],
    }
    if model_mode:
        profile.update(binding(capture_path), layout_validation="model-crc",
                       gpt_prefix_sectors=capture["gpt"]["primary_entries_lba"] +
                       (capture["gpt"]["entry_count"] * capture["gpt"]["entry_size"] + 511) // 512)
    else:
        profile.update(gpt_prefix_sectors=primary["num_sectors"], gpt_prefix_sha256=primary["sha256"])
    return profile


def render_profile(profile: dict) -> str:
    if profile.get("schema") not in ("diamond.pixi7.oem-firmware.v1", "diamond.pixi7.oem-firmware.v2"):
        raise ValueError("unexpected firmware profile")
    values = {"SCHEMA": profile["schema"], "DISK_SECTORS": profile["disk_sectors"],
              "GPT_PREFIX_SECTORS": profile["gpt_prefix_sectors"]}
    if profile["schema"] == "diamond.pixi7.oem-firmware.v2":
        if profile.get("layout_validation") != "model-crc" or profile.get("input_kind") != "device-model":
            raise ValueError("portable firmware profile must require full live GPT CRC/model validation")
        values["LAYOUT_MODE"] = "model-crc"
    else:
        values["GPT_PREFIX_SHA256"] = profile["gpt_prefix_sha256"]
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
    return "# Checked OEM firmware layout; parsed as data, never sourced as shell.\n" + "".join(
        f"{key}={value}\n" for key, value in values.items())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--capture", type=Path)
    selection.add_argument("--device", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    from device_profile import DEFAULT
    profile = profile_for_inputs(args.capture or args.device or DEFAULT)
    content = render_profile(profile)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(content)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        profile["profile_sha256"] = hashlib.sha256(content.encode()).hexdigest()
        args.report.write_text(json.dumps(profile, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
