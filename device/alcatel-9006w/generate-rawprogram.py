#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Generate Firehose XML from observed eMMC geometry, without touching hardware."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import struct
import xml.etree.ElementTree as ET
from pathlib import Path

from safe_output import check_output_paths, write_atomic

INSTALL_PARTITIONS = {"boot", "system", "recovery"}


def make_rawprogram(probe: dict, expected_serial: str, images: dict[str, Path], output: Path) -> tuple[bytes, dict]:
    if probe.get("schema") != "diamond.qualcomm.geometry.v1" or probe.get("source") != "adb-sysfs":
        raise ValueError("geometry must be a probe-device.py snapshot")
    if not expected_serial or probe.get("serial") != expected_serial:
        raise ValueError("--expected-serial must match the probed device")
    if probe.get("sector_unit_bytes") != 512 or not probe.get("geometry_available"):
        raise ValueError("snapshot does not contain usable sysfs geometry")
    if not images:
        raise ValueError("at least one --image PARTITION=PATH is required")
    parts = {}
    for part in probe.get("partitions", []):
        name = part.get("name")
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+", name) or name in parts:
            raise ValueError("ambiguous or malformed partition labels in snapshot")
        parts[name] = part
    root = ET.Element("data")
    entries, ranges = [], []
    disk_signature = None
    for name, source in images.items():
        if name not in INSTALL_PARTITIONS:
            raise ValueError(f"{name!r} is outside the boot/system/recovery install profile")
        if name not in parts:
            raise ValueError(f"partition {name!r} was not observed")
        part = parts[name]
        if part.get("disk") != "mmcblk0" or not re.fullmatch(r"mmcblk0p[1-9][0-9]*", part.get("node", "")):
            raise ValueError(f"{name}: this helper only maps eMMC USER (mmcblk0); use OEM XML for other devices/LUNs")
        keys = ("start_sector_512", "num_sectors_512", "disk_num_sectors_512", "logical_block_size")
        if any(type(part.get(key)) is not int for key in keys):
            raise ValueError(f"{name}: non-integer geometry")
        start, count, capacity, sector = (part[key] for key in keys)
        if sector not in (512, 4096) or min(start, count, capacity) <= 0 or start + count > capacity:
            raise ValueError(f"{name}: invalid or out-of-device range")
        if (start * 512) % sector or (count * 512) % sector:
            raise ValueError(f"{name}: sysfs range is not aligned to the Firehose logical sector size")
        if disk_signature is not None and disk_signature != (capacity, sector):
            raise ValueError("inconsistent whole-disk geometry")
        disk_signature = capacity, sector
        for other_start, other_end, other_name in ranges:
            if start < other_end and other_start < start + count:
                raise ValueError(f"overlapping partitions: {name} and {other_name}")
        ranges.append((start, start + count, name))
        source = source.resolve(strict=True)
        if not source.is_file():
            raise ValueError(f"not a regular file: {source}")
        size = source.stat().st_size
        with source.open("rb") as f:
            if f.read(4) == struct.pack("<I", 0xED26FF3A):
                raise ValueError(f"{source.name}: expand Android sparse images with simg2img before this helper")
        sectors = (size + sector - 1) // sector
        if size <= 0 or sectors * sector > count * 512:
            raise ValueError(f"{name}: image ({size} bytes) exceeds partition or is empty")
        relative = os.path.relpath(source, output.parent.resolve())
        if relative.startswith(".." + os.sep) or relative == "..":
            raise ValueError("place XML beside or above the selected images; parent-directory image paths are refused")
        relative = Path(relative).as_posix()
        digest = hashlib.sha256()
        with source.open("rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                digest.update(chunk)
        ET.SubElement(root, "program", {
            "SECTOR_SIZE_IN_BYTES": str(sector), "file_sector_offset": "0",
            "filename": relative, "label": name, "num_partition_sectors": str(sectors),
            "physical_partition_number": "0", "start_sector": str(start * 512 // sector),
            "sparse": "false"})
        entries.append({"partition": name, "filename": relative, "size_bytes": size,
                        "sha256": digest.hexdigest(), "start_sector": start * 512 // sector,
                        "sector_size": sector, "num_partition_sectors": sectors,
                        "partition_size_bytes": count * 512})
    ET.indent(root)
    xml = ET.tostring(root, encoding="utf-8", xml_declaration=True) + b"\n"
    manifest = {"schema": "diamond.rawprogram-provenance.v1", "device_serial": expected_serial,
                "probe_captured_utc": probe.get("captured_utc"), "memory": "emmc", "entries": entries,
                "note": "Generated from observed device geometry. Confirm the same device remains attached before flashing."}
    return xml, manifest


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--probe", required=True, type=Path)
    p.add_argument("--expected-serial", required=True)
    p.add_argument("--image", action="append", default=[], metavar="PARTITION=PATH")
    p.add_argument("--output", required=True, type=Path)
    args = p.parse_args()
    try:
        images = {}
        for item in args.image:
            name, sep, filename = item.partition("=")
            if not sep or not filename or name in images:
                raise ValueError("each --image requires a unique PARTITION=PATH")
            images[name] = Path(filename)
        metadata_path = args.output.with_suffix(args.output.suffix + ".json")
        check_output_paths([args.output, metadata_path], [args.probe] + list(images.values()))
        xml, manifest = make_rawprogram(json.loads(args.probe.read_text()), args.expected_serial, images, args.output)
        write_atomic(args.output, xml)
        write_atomic(metadata_path, (json.dumps(manifest, indent=2) + "\n").encode())
        print(f"Created {args.output} for {len(images)} images; no device writes performed")
        return 0
    except (OSError, ValueError, KeyError, TypeError) as exc:
        p.exit(1, f"rawprogram generation failed: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
