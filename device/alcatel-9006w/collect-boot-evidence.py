#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Collect the Alcatel's current boot and OEM aboot through read-only EDL reads.

Start a fresh Qualcomm 9008 session first. A completed collection produces one
evidence.zip under build/stage/diagnostics/alcatel-pixi7. This is diagnostic evidence,
not a stock-backup replacement or a flashable package.
Use --include-splash to also capture the original GPT-named splash partition.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import zipfile

from gpt import (MAX_BOOT_BYTES, MAX_GPT_BYTES, SECTOR_SIZE, boot_partition,
                 file_sha256, load_capture, parse_table, validate_pair)
from safe_output import aliases, write_new

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
FLASH = REPO / "build/package/tools/flash"
PROGRAMMER = HERE / "firehose/prog_firehose.mbn"
PROGRAMMER_SHA256 = "9da07dbe925d832a93a9aae02b7a3f1837adce443f8af4833d38d65c606c74c4"
MAX_ABOOT_BYTES = 16 * 1024 * 1024
MAX_SPLASH_BYTES = 16 * 1024 * 1024
IDENTITY_FIELDS = ("id", "vendor_id", "product_id", "bus", "address", "interface",
                   "alt_setting", "configuration", "in_endpoint", "out_endpoint",
                   "in_max_packet_size", "out_max_packet_size", "serial", "port_path")
EVIDENCE_FILES = ("gpt_main0.bin", "gpt_backup0.bin", "aboot.bin", "boot-current.img")
OPTIONAL_EVIDENCE_FILES = ("splash.bin",)


def regular_file(path: Path, label: str) -> Path:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"{label} must be a regular file, not a symlink: {path}")
    return path.resolve(strict=True)


def inside(path: Path, directory: Path) -> bool:
    return path == directory or directory in path.parents


def checked_output_parent(baseline: Path, protected: list[Path]) -> Path:
    parent = (REPO / "build/stage/diagnostics/alcatel-pixi7").resolve()
    if inside(parent, baseline) or inside(baseline, parent):
        raise ValueError("diagnostic output directory overlaps the baseline capture")
    for source in protected:
        if inside(source, parent) or aliases(parent, source):
            raise ValueError(f"diagnostic output directory overlaps an input: {source}")
    return parent


def list_devices(flash: Path, runner) -> list[dict]:
    result = runner([str(flash), "_capture-list", "--json"], check=True,
                    capture_output=True, text=True, timeout=30)
    if len(result.stdout) > 1024 * 1024:
        raise ValueError("EDL device listing exceeds the supported limit")
    devices = json.loads(result.stdout)
    if not isinstance(devices, list) or len(devices) > 32:
        raise ValueError("invalid EDL device listing")
    seen = set()
    for device in devices:
        if not isinstance(device, dict):
            raise ValueError("invalid EDL device descriptor")
        for key in IDENTITY_FIELDS:
            if key in ("serial", "port_path"):
                device.setdefault(key, "")
            if key in ("id", "serial", "port_path"):
                valid = isinstance(device.get(key), str)
            else:
                valid = type(device.get(key)) is int and 0 <= device[key] <= 65535
            if not valid:
                raise ValueError(f"invalid EDL descriptor field: {key}")
        identity = device["id"]
        if (not re.fullmatch(r"usb:\d{3}:\d{3}:\d+", identity) or
                identity != f"usb:{device['bus']:03d}:{device['address']:03d}:{device['interface']}" or
                identity in seen):
            raise ValueError("invalid or duplicate EDL USB identity")
        seen.add(identity)
    return devices


def select_device(devices: list[dict], requested: str | None) -> dict:
    matches = devices if requested is None else [d for d in devices if d["id"] == requested]
    if not matches:
        raise ValueError("no matching EDL device; enter a fresh Qualcomm 9008 session and retry")
    if len(matches) != 1:
        raise ValueError("multiple EDL interfaces found; connect only the Alcatel or use --device with its exact USB ID")
    device = matches[0]
    if (device["vendor_id"], device["product_id"]) != (0x05c6, 0x9008):
        raise ValueError("this evidence profile requires the Alcatel's Qualcomm 05c6:9008 interface")
    if device.get("access_error"):
        raise ValueError(f"EDL interface is inaccessible: {device['access_error']}")
    return device


def checked_partition(primary, name: str) -> dict:
    if name == "boot":
        return boot_partition(primary)
    if name not in ("aboot", "splash"):
        raise ValueError("only aboot, boot and splash are diagnostic partition inputs")
    parts = [part for part in primary.partitions if part["name"] == name]
    if len(parts) != 1:
        raise ValueError(f"live GPT must contain exactly one partition named {name}")
    if name == "aboot" and not 2048 <= parts[0]["num_sectors"] * SECTOR_SIZE <= MAX_ABOOT_BYTES:
        raise ValueError("aboot partition exceeds the supported 2 KiB to 16 MiB range")
    if name == "splash" and not SECTOR_SIZE <= parts[0]["num_sectors"] * SECTOR_SIZE <= MAX_SPLASH_BYTES:
        raise ValueError("splash partition exceeds the supported 512-byte to 16 MiB range")
    return parts[0]


def make_archive(output: Path, records: dict, extra_files: tuple[str, ...] = ()) -> Path:
    if extra_files:
        from kernel_log_capture import ARCHIVE_NAMES
        from emmc_log_capture import ARCHIVE_NAMES as EMMC_ARCHIVE_NAMES
        allowed = ARCHIVE_NAMES | EMMC_ARCHIVE_NAMES | set(OPTIONAL_EVIDENCE_FILES)
        if len(set(extra_files)) != len(extra_files) or not set(extra_files) <= allowed:
            raise ValueError("unsupported additional diagnostic archive member")
    captured_names = (*EVIDENCE_FILES, *extra_files)
    names = (*captured_names, "evidence.json")
    for name in captured_names:
        path = regular_file(output / name, "evidence")
        if path.stat().st_size != records[name]["size_bytes"] or file_sha256(path) != records[name]["sha256"]:
            raise ValueError(f"evidence changed before archive creation: {name}")
    manifest = regular_file(output / "evidence.json", "evidence manifest")
    expected_hashes = {name: records[name]["sha256"] for name in captured_names}
    expected_hashes["evidence.json"] = file_sha256(manifest)
    partial, archive = output / "evidence.zip.partial", output / "evidence.zip"
    with partial.open("xb") as destination:
        with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as bundle:
            for name in names:
                bundle.write(output / name, arcname=name)
    with zipfile.ZipFile(partial) as bundle:
        if tuple(bundle.namelist()) != names:
            raise ValueError("evidence archive validation failed; partial archive was retained")
        for name in names:
            digest = hashlib.sha256()
            with bundle.open(name) as source:
                for chunk in iter(lambda: source.read(1024 * 1024), b""):
                    digest.update(chunk)
            if digest.hexdigest() != expected_hashes[name]:
                raise ValueError(f"archived evidence SHA-256 differs: {name}; partial archive retained")
    # Publish without replacing any existing destination, including a link.
    os.link(partial, archive)
    partial.unlink()
    return archive


def collect_boot_evidence(input_dir: Path, device: str | None = None, *, run=None,
                          kernel_log: bool = False, include_splash: bool = False) -> Path:
    """Read both GPTs, aboot, boot and optional splash/log; never flash or reset."""
    if device is not None and not re.fullmatch(r"usb:\d{3}:\d{3}:\d+", device):
        raise ValueError("--device must be the exact usb:BUS:ADDR:IFACE from ./flash list alcatel-pixi7")
    baseline_dir = input_dir.expanduser().resolve(strict=True)
    capture_path = regular_file(baseline_dir / "capture.json", "baseline capture")
    baseline = load_capture(capture_path)
    flash = regular_file(FLASH, "built flash tool (run make tools)")
    if not os.access(flash, os.X_OK):
        raise ValueError("built flash tool is not executable; run make tools")
    programmer = regular_file(PROGRAMMER, "bundled OEM programmer")
    if file_sha256(programmer) != PROGRAMMER_SHA256:
        raise ValueError("bundled OEM programmer does not match the verified Alcatel profile")
    protected = [capture_path, *(baseline_dir / name for name in
                 ("gpt_main0.bin", "gpt_backup0.bin", "stock-boot.img")), flash, programmer]
    original_hashes = {path: file_sha256(path) for path in protected}
    parent = checked_output_parent(baseline_dir, protected)
    runner = run or subprocess.run
    selected = select_device(list_devices(flash, runner), device)
    parent.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    output = Path(tempfile.mkdtemp(prefix=stamp + "-", dir=parent))
    print(f"Evidence directory: {output}", flush=True)
    print(f"Selected Alcatel EDL: {selected['id']}; no storage writes or reboot", flush=True)
    records: dict[str, dict] = {}
    stage = "GPT reads"
    readable_files = EVIDENCE_FILES + (OPTIONAL_EVIDENCE_FILES if include_splash else ())

    def read_region(name: str, start: int, count: int, maximum: int) -> Path:
        if (name not in readable_files or type(start) is not int or type(count) is not int or
                start < 0 or count <= 0 or count * SECTOR_SIZE > maximum or
                start + count > baseline["disk_sectors"]):
            raise ValueError("diagnostic read exceeds validated geometry or its size limit")
        observed = select_device(list_devices(flash, runner), selected["id"])
        if any(selected[key] != observed[key] for key in IDENTITY_FIELDS):
            raise ValueError("selected EDL identity changed; no other device will be selected")
        destination = output / name
        if destination.exists() or destination.is_symlink() or Path(str(destination) + ".partial").exists():
            raise ValueError(f"existing diagnostic output preserved: {destination}")
        command = [str(flash), "_capture-read", "--device", selected["id"],
                   "--start-sector", str(start), "--num-sectors", str(count),
                   "--output", str(destination), "--direct"]
        if records:
            command.append("--resident")
        print(f"Reading {name}: LUN 0, sector {start}, {count} x 512 bytes", flush=True)
        runner(command, check=True)
        regular_file(destination, "completed diagnostic read")
        if any(aliases(destination, source) for source in protected):
            raise ValueError("diagnostic output aliases a protected input")
        if destination.stat().st_size != count * SECTOR_SIZE:
            raise ValueError(f"incomplete diagnostic read retained: {destination}")
        records[name] = {"start_sector": start, "num_sectors": count,
                         "size_bytes": count * SECTOR_SIZE, "sha256": file_sha256(destination)}
        return destination

    try:
        # The baseline itself is CRC/hash/geometry validated by load_capture.
        # Read its two bounded GPT extents before deriving any live partition.
        primary_record, backup_record = baseline["gpt"]["primary"], baseline["gpt"]["backup"]
        primary_path = read_region("gpt_main0.bin", primary_record["start_sector"],
                                   primary_record["num_sectors"], MAX_GPT_BYTES)
        backup_path = read_region("gpt_backup0.bin", backup_record["start_sector"],
                                  backup_record["num_sectors"], MAX_GPT_BYTES)
        stage = "GPT validation"
        primary = parse_table(primary_path.read_bytes())
        backup = parse_table(backup_path.read_bytes(), base_lba=backup_record["start_sector"],
                             header_lba=primary.header["alternate_lba"])
        validate_pair(primary, backup)
        if (primary.disk_sectors != baseline["disk_sectors"] or
                primary.header["disk_guid"] != baseline["disk_guid"] or
                primary.partitions != baseline["partitions"] or
                primary.header["entries_lba"] + primary.header["array_sectors"] != primary_record["num_sectors"] or
                backup.header["entries_lba"] != backup_record["start_sector"] or
                backup.header["current_lba"] - backup.header["entries_lba"] + 1 != backup_record["num_sectors"] or
                records["gpt_main0.bin"]["sha256"] != primary_record["sha256"] or
                records["gpt_backup0.bin"]["sha256"] != backup_record["sha256"]):
            raise ValueError("live GPT identity, geometry or SHA-256 differs from the validated baseline; no partition reads attempted")
        # Check all requested names and limits before reading any partition.
        aboot, boot = checked_partition(primary, "aboot"), checked_partition(primary, "boot")
        splash = checked_partition(primary, "splash") if include_splash else None
        stage = "aboot read"
        read_region("aboot.bin", aboot["start_sector"], aboot["num_sectors"], MAX_ABOOT_BYTES)
        stage = "current boot read"
        boot_path = read_region("boot-current.img", boot["start_sector"], boot["num_sectors"], MAX_BOOT_BYTES)
        additional_files: tuple[str, ...] = ()
        if splash is not None:
            stage = "splash read"
            read_region("splash.bin", splash["start_sector"], splash["num_sectors"], MAX_SPLASH_BYTES)
            additional_files = OPTIONAL_EVIDENCE_FILES
        from emmc_log_capture import add_emmc_log
        stage = "offline persistent boot log"
        emmc_log_summary, emmc_additions = add_emmc_log(output, capture_path)
        records.update(emmc_additions)
        kernel_log_summary = None
        additional_files += tuple(emmc_additions)
        if kernel_log:
            from kernel_log_capture import add_kernel_log
            stage = "optional retained kernel log"

            def recheck_identity():
                observed = select_device(list_devices(flash, runner), selected["id"])
                if any(selected[key] != observed[key] for key in IDENTITY_FIELDS):
                    raise ValueError("selected EDL identity changed before the diagnostic read")

            kernel_log_summary, additions = add_kernel_log(
                output, flash, selected["id"], runner, recheck_identity)
            records.update(additions)
            additional_files += tuple(additions)
        stage = "final validation"
        if (any(file_sha256(path) != digest for path, digest in original_hashes.items()) or
                load_capture(capture_path) != baseline):
            raise ValueError("a protected input changed during collection")
        # A corrupt installed image is useful evidence. Its format observation
        # does not invalidate a complete, bounded and hashed partition read.
        with boot_path.open("rb") as source:
            boot_magic = source.read(8) == b"ANDROID!"
        summary = {
            "schema": "diamond.alcatel.boot-evidence.v3",
            "status": "complete",
            "captured_utc": datetime.now(timezone.utc).isoformat(), "board": "alcatel-pixi7",
            "device": {key: selected[key] for key in IDENTITY_FIELDS},
            "device_identity_checked": "selection and before every read; no automatic reselection",
            "storage": "emmc", "physical_partition": 0, "sector_size": SECTOR_SIZE,
            "programmer_sha256": PROGRAMMER_SHA256, "programmer_uploaded": True,
            "read_mode": "direct", "flash_sha256": original_hashes[flash],
            "baseline": {"capture_sha256": original_hashes[capture_path],
                         "stock_boot_sha256": baseline["boot"]["sha256"],
                         "disk_guid": baseline["disk_guid"], "disk_sectors": baseline["disk_sectors"]},
            "live_gpt_matches_validated_baseline": True,
            "gpt_checks": ["header CRC32", "partition-array CRC32", "primary/backup agreement",
                           "partition bounds and non-overlap", "geometry", "full-copy SHA-256 identity"],
            "files": records, "boot_current_has_android_magic": boot_magic,
            "emmc_bootlog": emmc_log_summary,
            "device_write_operations": [], "device_reset_requested": False,
            "scope": "Complete reads of current boot, OEM aboot and both GPT copies; no userdata, modem, key partitions or stock-backup replacement. This does not prove kernel entry or identify the boot failure by itself.",
        }
        if kernel_log:
            summary["kernel_log"] = kernel_log_summary
        if include_splash:
            summary["splash"] = {"partition_name": "splash", "filename": "splash.bin", "read_only": True}
            summary["scope"] += " The original splash partition was also read from its validated GPT extent."
        write_new(output / "evidence.json", (json.dumps(summary, indent=2) + "\n").encode())
        stage = "archive creation"
        archive = make_archive(output, records, additional_files)
    except (OSError, ValueError, TypeError, KeyError, zipfile.BadZipFile,
            subprocess.SubprocessError, KeyboardInterrupt) as exc:
        failure = {"schema": "diamond.alcatel.boot-evidence.v1", "status": "incomplete",
                   "stage": stage, "error": str(exc) or type(exc).__name__, "completed_reads": records,
                   "device_write_operations": [], "device_reset_requested": False}
        try:
            write_new(output / "incomplete.json", (json.dumps(failure, indent=2) + "\n").encode())
        except (OSError, ValueError):
            pass
        if isinstance(exc, KeyboardInterrupt):
            print(f"Interrupted; existing and partial evidence retained in {output}", flush=True)
            raise
        raise ValueError(f"{exc}; incomplete evidence retained in {output}") from exc
    print(f"Complete evidence archive: {archive}", flush=True)
    print(f"SHA-256: {file_sha256(archive)}", flush=True)
    print("The original capture is unchanged. EDL remains running; no reboot was requested.", flush=True)
    return archive


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", type=Path,
                        default=Path(os.environ.get("ALCATEL_INPUT_DIR", REPO / "firmware/alcatel-9006w")),
                        help="Existing validated capture directory (default: ALCATEL_INPUT_DIR or firmware/alcatel-9006w)")
    parser.add_argument("--device", help="Exact EDL USB ID; otherwise exactly one connected EDL interface is required")
    parser.add_argument("--kernel-log", action="store_true",
                        help="Also try the exact known kernel's bounded retained printk log; no storage write or reboot")
    parser.add_argument("--include-splash", action="store_true",
                        help="Also read the original, exactly named splash partition from the matched GPT (maximum 16 MiB); no write or reboot")
    args = parser.parse_args()
    try:
        options = {"kernel_log": True} if args.kernel_log else {}
        if args.include_splash:
            options["include_splash"] = True
        collect_boot_evidence(args.input_dir, args.device, **options)
        return 0
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"boot evidence collection failed: {exc}\nStart a fresh EDL session before retrying; prior captures are preserved.\n")


if __name__ == "__main__":
    raise SystemExit(main())
