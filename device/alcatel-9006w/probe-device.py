#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Collect read-only Android identity and eMMC geometry; never starts adb root/su."""
from __future__ import annotations

import argparse
import datetime
import json
import re
import subprocess
from pathlib import Path

from safe_output import check_output_paths, write_atomic

SCRIPT = r'''
for p in ro.product.device ro.product.model ro.product.manufacturer ro.board.platform ro.hardware ro.boot.serialno; do
    printf 'PROP\t%s\t%s\n' "$p" "$(getprop "$p")"
done
printf 'KERNEL\t%s\n' "$(uname -a)"
printf 'ARCH\t%s\n' "$(uname -m)"
for d in /dev/block/bootdevice/by-name /dev/block/platform/*/by-name /dev/block/platform/*/*/by-name; do
    [ -d "$d" ] || continue
    for f in "$d"/*; do
        [ -e "$f" ] || continue
        real=$(readlink -f "$f")
        node=${real##*/}
        sys=$(readlink -f "/sys/class/block/$node")
        [ -r "$sys/start" ] && [ -r "$sys/size" ] || continue
        parent=${sys%/*}
        disk=${parent##*/}
        label=${f##*/}
        start=$(cat "$sys/start")
        count=$(cat "$sys/size")
        capacity=$(cat "$parent/size" 2>/dev/null)
        logical=$(cat "$parent/queue/logical_block_size" 2>/dev/null)
        printf 'PART\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$label" "$node" "$disk" "$start" "$count" "$capacity" "$logical"
    done
done
'''


def parse_probe(text: str, serial: str) -> dict:
    props, parts = {}, {}
    kernel, arch = "", ""
    for line in text.splitlines():
        cols = line.rstrip("\r").split("\t")
        if cols[0] == "PROP" and len(cols) == 3:
            props[cols[1]] = cols[2]
        elif cols[0] == "KERNEL" and len(cols) == 2:
            kernel = cols[1]
        elif cols[0] == "ARCH" and len(cols) == 2:
            arch = cols[1]
        elif cols[0] == "PART" and len(cols) == 8:
            _, label, node, disk, start, count, capacity, logical = cols
            if not re.fullmatch(r"[A-Za-z0-9_.-]+", label):
                raise ValueError(f"invalid partition label: {label!r}")
            try:
                start, count, capacity, logical = map(int, (start, count, capacity, logical))
            except ValueError:
                continue  # inaccessible sysfs is not trustworthy geometry
            if min(start, count, capacity) <= 0 or start + count > capacity or logical not in (512, 4096):
                raise ValueError(f"invalid sysfs geometry for {label}")
            item = {"name": label, "node": node, "disk": disk,
                    "start_sector_512": start, "num_sectors_512": count,
                    "disk_num_sectors_512": capacity, "logical_block_size": logical}
            if label in parts and parts[label] != item:
                raise ValueError(f"ambiguous by-name partition {label}")
            parts[label] = item
    return {"schema": "diamond.qualcomm.geometry.v1", "source": "adb-sysfs",
            "captured_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "serial": serial, "properties": props, "kernel": kernel, "kernel_machine": arch,
            "sector_unit_bytes": 512, "partitions": sorted(parts.values(), key=lambda p: (p["disk"], p["start_sector_512"])),
            "geometry_available": bool(parts),
            "note": "Live sysfs observation, not a stock XML or independent model verification. No data was written to the device."}


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--adb", default="adb")
    p.add_argument("--serial", help="Select an adb device explicitly")
    p.add_argument("--output", required=True, type=Path)
    args = p.parse_args()
    adb = [args.adb] + (["-s", args.serial] if args.serial else [])
    try:
        check_output_paths([args.output], [])
        serial = subprocess.check_output(adb + ["get-serialno"], text=True, timeout=15).strip()
        if not serial or serial == "unknown":
            raise ValueError("adb did not return a device serial")
        run = subprocess.run(adb + ["shell", "sh"], input=SCRIPT, text=True, capture_output=True, timeout=45, check=True)
        result = parse_probe(run.stdout, serial)
        write_atomic(args.output, (json.dumps(result, indent=2) + "\n").encode())
        print(f"Captured {len(result['partitions'])} partition observations for {serial}: {args.output}")
        if not result["geometry_available"]:
            print("Partition geometry was unavailable. Use a recovery with readable by-name/sysfs or obtain the matching OEM XML.")
        return 0
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        p.exit(1, f"probe failed: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
