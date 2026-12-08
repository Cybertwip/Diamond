#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Read the 9006W GPT pair and stock boot through Diamond's native Go qdl."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shlex
import subprocess

from gpt import (MAX_BOOT_BYTES, MAX_GPT_BYTES, SCHEMA, SECTOR_SIZE, boot_partition,
                 file_sha256, parse_header, parse_table, validate_capture_data, validate_pair)
from safe_output import check_output_paths, write_new

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
EXPECTED_PROGRAMMER_SHA256 = "9da07dbe925d832a93a9aae02b7a3f1837adce443f8af4833d38d65c606c74c4"


def capture_device(qdl: Path, programmer: Path, device: str, output: Path,
                   already_firehose: bool = False, *, run=None,
                   expected_programmer_sha256: str = EXPECTED_PROGRAMMER_SHA256,
                   debug: bool = False, read_mode: str = "standard") -> dict:
    """Perform five bounded reads and publish capture.json only after validation.

    run is injectable for the simulated-qdl tests. All production invocations
    go through subprocess.run with an argument list and no shell.
    """
    if read_mode not in ("standard", "direct"):
        raise ValueError("read mode must be standard or direct")
    device = device.strip()
    if not device or device == "auto":
        raise ValueError("--device requires the explicit USB ID shown by qdl list; for example usb:020:009:0")
    qdl, programmer = qdl.resolve(strict=True), programmer.resolve(strict=True)
    if not qdl.is_file() or not os.access(qdl, os.X_OK):
        raise ValueError(f"qdl is not executable: {qdl}; build it with make tools-qualcomm")
    if not programmer.is_file() or file_sha256(programmer) != expected_programmer_sha256:
        raise ValueError("programmer does not match the verified Pixi2-7TMO loader included for this capture profile")
    output = output.resolve()
    filenames = ["gpt_header.bin", "gpt_main0.bin", "gpt_backup_header.bin",
                 "gpt_backup0.bin", "stock-boot.img", "capture.json"]
    destinations = [output / name for name in filenames]
    check_output_paths(destinations, [qdl, programmer])
    for path in destinations:
        if path.exists() or path.is_symlink() or Path(str(path) + ".partial").exists():
            raise ValueError(f"capture output already exists and was preserved: {path}; select a new --output directory")
    output.mkdir(parents=True, exist_ok=True)
    runner = run or subprocess.run
    first_read = True

    def read_region(name: str, start: int, count: int, max_bytes: int) -> tuple[Path, dict]:
        nonlocal first_read
        if start < 0 or count <= 0 or count * SECTOR_SIZE > max_bytes:
            raise ValueError("capture read range exceeds its validated limit")
        destination = output / name
        command = [str(qdl), "read", "-device", device, "-storage", "emmc",
                   "-read-mode", read_mode,
                   "-physical-partition", "0", "-sector-size", str(SECTOR_SIZE),
                   "-start-sector", str(start), "-num-sectors", str(count),
                   "-max-payload", "8192", "-timeout", "30s", "-wait", "5s",
                   "-output", str(destination)]
        if first_read and not already_firehose:
            command.extend(["-programmer", str(programmer)])
        else:
            command.append("-firehose")
        if debug:
            command.append("-debug")
        print("+ " + shlex.join(command), flush=True)
        runner(command, check=True)
        first_read = False
        if not destination.is_file() or destination.is_symlink() or destination.stat().st_size != count * SECTOR_SIZE:
            raise ValueError(f"qdl did not produce a complete read: {destination}")
        return destination, {"filename": name, "start_sector": start,
                             "num_sectors": count, "sha256": file_sha256(destination)}

    # A fixed 64-sector dump is not generally sufficient: 256 GPT entries need
    # 66 sectors including the MBR and header. Read and validate the header first.
    probe_path, _ = read_region("gpt_header.bin", 0, 2, MAX_GPT_BYTES)
    probe = probe_path.read_bytes()
    header = parse_header(probe[SECTOR_SIZE:2 * SECTOR_SIZE], 1)
    primary_count = header["entries_lba"] + header["array_sectors"]
    primary_path, primary_record = read_region("gpt_main0.bin", 0, primary_count, MAX_GPT_BYTES)
    primary_data = primary_path.read_bytes()
    if primary_data[:2 * SECTOR_SIZE] != probe:
        raise ValueError("primary GPT header changed between reads; reconnect and capture again")
    primary = parse_table(primary_data)
    boot = boot_partition(primary)

    backup_header_path, _ = read_region("gpt_backup_header.bin", header["alternate_lba"], 1, MAX_GPT_BYTES)
    backup_header_data = backup_header_path.read_bytes()
    backup_header = parse_header(backup_header_data, header["alternate_lba"])
    for key in ("disk_guid", "first_usable_lba", "last_usable_lba", "entry_count", "entry_size", "entries_crc32"):
        if header[key] != backup_header[key]:
            raise ValueError(f"primary/backup GPT disagree on {key}; no boot capture or flash was attempted")
    backup_start = backup_header["entries_lba"]
    backup_count = backup_header["current_lba"] - backup_start + 1
    backup_path, backup_record = read_region("gpt_backup0.bin", backup_start, backup_count, MAX_GPT_BYTES)
    backup_data = backup_path.read_bytes()
    if backup_data[-SECTOR_SIZE:] != backup_header_data:
        raise ValueError("backup GPT header changed between reads")
    backup = parse_table(backup_data, base_lba=backup_start, header_lba=header["alternate_lba"])
    validate_pair(primary, backup)

    boot_path, boot_record = read_region("stock-boot.img", boot["start_sector"], boot["num_sectors"], MAX_BOOT_BYTES)
    with boot_path.open("rb") as source:
        if source.read(8) != b"ANDROID!":
            raise ValueError("captured boot partition lacks the Android boot image magic; dump retained for inspection")
    boot_record["partition_size_bytes"] = boot["num_sectors"] * SECTOR_SIZE
    capture = {
        "schema": SCHEMA, "source": "qdl-gpt",
        "captured_utc": datetime.now(timezone.utc).isoformat(),
        "device_id": device,
        "device": {"selector": device, "storage": "emmc",
                   "programmer_filename": programmer.name,
                   "programmer_sha256": expected_programmer_sha256,
                   "programmer_uploaded": not already_firehose},
        "sector_size": SECTOR_SIZE, "physical_partition": 0,
        "disk_sectors": primary.disk_sectors,
        "disk_guid": header["disk_guid"],
        "partitions": primary.partitions,
        "gpt": {"primary": primary_record, "backup": backup_record,
                "primary_header_crc32": header["header_crc32"],
                "backup_header_crc32": backup.header["header_crc32"],
                "partition_array_crc32": header["entries_crc32"]},
        "boot": boot_record,
        "device_write_operations": [],
    }
    capture_path = output / "capture.json"
    validate_capture_data(capture, output)
    write_new(capture_path, (json.dumps(capture, indent=2) + "\n").encode())
    return capture


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--device", required=True, help="Explicit USB ID from qdl list (not auto)")
    parser.add_argument("--qdl", type=Path, default=REPO / "build/package/tools/qdl")
    parser.add_argument("--programmer", type=Path, default=HERE / "firehose/prog_firehose.mbn")
    parser.add_argument("--output", type=Path, default=REPO / "firmware/alcatel-9006w")
    parser.add_argument("--firehose", action="store_true", help="Use the programmer already running after an earlier successful qdl read")
    parser.add_argument("--debug", action="store_true", help="Show qdl Sahara status and exact Firehose TX/RX XML on every read")
    parser.add_argument("--read-mode", choices=("standard", "direct"), default="standard",
                        help="Firehose read framing: standard waits for an initial ACK; direct receives raw data first")
    args = parser.parse_args()
    try:
        capture = capture_device(args.qdl, args.programmer, args.device, args.output, args.firehose,
                                 debug=args.debug, read_mode=args.read_mode)
        print(f"Captured and validated both GPTs and stock boot in {args.output}")
        print(f"boot: sector {capture['boot']['start_sector']}, {capture['boot']['partition_size_bytes']} bytes")
        print("No flash writes were requested. Firehose remains running; subsequent qdl operations can use -firehose.")
        return 0
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"device capture failed: {exc}\nExisting dumps were preserved. If USB re-enumerated, run qdl list and use its new ID.\n")


if __name__ == "__main__":
    raise SystemExit(main())
