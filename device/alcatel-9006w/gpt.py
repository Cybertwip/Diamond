# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Validate measured eMMC GPTs and the 9006W read-only capture contract.

No partition offsets or disk capacities are inferred from the Android tree.
GPT format: UEFI specification, GUID Partition Table disk layout.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import struct
import uuid
import zlib

SECTOR_SIZE = 512
MAX_GPT_BYTES = 64 * 1024 * 1024
MAX_BOOT_BYTES = 256 * 1024 * 1024
SCHEMA = "diamond.qualcomm.capture.v1"


def _check(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def parse_header(sector: bytes, expected_lba: int, sector_size: int = SECTOR_SIZE) -> dict:
    """Check one GPT header sector, including CRC and bounded array geometry."""
    sector = bytes(sector)
    _check(sector_size == SECTOR_SIZE and len(sector) == sector_size,
           "9006W GPT parsing requires one complete 512-byte sector")
    _check(sector[:8] == b"EFI PART", "GPT signature is missing")
    revision, size, crc, reserved = struct.unpack_from("<4I", sector, 8)
    _check(revision == 0x00010000, "unsupported GPT revision")
    _check(92 <= size <= sector_size and reserved == 0, "invalid GPT header size/reserved field")
    checked = bytearray(sector[:size])
    checked[16:20] = bytes(4)
    _check(zlib.crc32(checked) & 0xffffffff == crc, "GPT header CRC32 mismatch")
    current, alternate, first, last = struct.unpack_from("<4Q", sector, 24)
    entries_lba, entry_count, entry_size, entries_crc = struct.unpack_from("<Q3I", sector, 72)
    _check(current == expected_lba and current != alternate and alternate > 0,
           "GPT header is at the wrong LBA or has an invalid alternate header")
    _check(1 <= entry_count <= 16384 and 128 <= entry_size <= 4096 and entry_size % 128 == 0,
           "GPT entry count/size is unsupported or excessive")
    entry_bytes = entry_count * entry_size
    _check(entry_bytes <= MAX_GPT_BYTES, "GPT partition array exceeds the capture limit")
    array_sectors = (entry_bytes + sector_size - 1) // sector_size
    _check(2 <= first <= last < (1 << 64) - 1, "GPT usable-sector bounds are invalid")
    _check(entries_lba >= 2 and entries_lba + array_sectors < (1 << 64),
           "GPT array sector range is invalid")
    _check(sector[56:72] != bytes(16), "GPT disk GUID is empty")
    if current == 1:
        _check(alternate > last and alternate < (1 << 64) - 1,
               "primary GPT alternate header does not follow usable storage")
        _check(entries_lba + array_sectors <= first,
               "primary GPT partition array overlaps usable storage")
        _check((entries_lba + array_sectors) * sector_size <= MAX_GPT_BYTES,
               "primary GPT prefix exceeds the capture limit")
    else:
        _check(alternate == 1 and last < entries_lba and entries_lba + array_sectors <= current,
               "backup GPT header/array overlaps usable storage or has an invalid primary pointer")
        _check((current - entries_lba + 1) * sector_size <= MAX_GPT_BYTES,
               "backup GPT range exceeds the capture limit")
    return {
        "revision": revision, "header_size": size, "header_crc32": crc,
        "current_lba": current, "alternate_lba": alternate,
        "first_usable_lba": first, "last_usable_lba": last,
        "disk_guid": str(uuid.UUID(bytes_le=sector[56:72])),
        "entries_lba": entries_lba, "entry_count": entry_count,
        "entry_size": entry_size, "entries_crc32": entries_crc,
        "entry_bytes": entry_bytes, "array_sectors": array_sectors,
    }


@dataclass
class GPT:
    header: dict
    partitions: list[dict]
    entries: bytes

    @property
    def disk_sectors(self) -> int:
        return max(self.header["current_lba"], self.header["alternate_lba"]) + 1


def parse_table(data: bytes, *, base_lba: int = 0, header_lba: int = 1) -> GPT:
    _check(0 < len(data) <= MAX_GPT_BYTES and len(data) % SECTOR_SIZE == 0,
           "GPT dump is empty, unaligned, or exceeds the capture limit")
    data = bytes(data)
    offset = (header_lba - base_lba) * SECTOR_SIZE
    _check(0 <= offset and offset + SECTOR_SIZE <= len(data), "GPT dump lacks its header sector")
    header = parse_header(data[offset:offset + SECTOR_SIZE], header_lba)
    if header_lba == 1:
        _check(base_lba == 0 and data[510:512] == b"\x55\xaa",
               "primary GPT dump lacks a valid protective MBR")
        _check(any(data[446 + i * 16 + 4] == 0xee for i in range(4)),
               "primary GPT dump lacks a protective MBR partition")
    entry_offset = (header["entries_lba"] - base_lba) * SECTOR_SIZE
    _check(entry_offset >= 0 and entry_offset + header["entry_bytes"] <= len(data),
           "GPT dump does not contain its complete partition array")
    entries = data[entry_offset:entry_offset + header["entry_bytes"]]
    _check(zlib.crc32(entries) & 0xffffffff == header["entries_crc32"],
           "GPT partition-array CRC32 mismatch")
    partitions, names, identifiers, ranges = [], set(), set(), []
    for index in range(header["entry_count"]):
        entry = entries[index * header["entry_size"]:(index + 1) * header["entry_size"]]
        if entry[:16] == bytes(16):
            continue
        first, last, _ = struct.unpack_from("<3Q", entry, 32)
        _check(header["first_usable_lba"] <= first <= last <= header["last_usable_lba"],
               f"GPT partition {index + 1} is outside usable storage")
        _check(entry[16:32] != bytes(16) and entry[16:32] not in identifiers,
               "GPT has empty or duplicate unique partition GUIDs")
        identifiers.add(entry[16:32])
        try:
            decoded = entry[56:128].decode("utf-16-le")
        except UnicodeDecodeError as exc:
            raise ValueError("GPT partition name is not valid UTF-16") from exc
        name, _, padding = decoded.partition("\0")
        _check(name and not padding.strip("\0") and all(ord(c) >= 32 for c in name),
               "GPT partition has an empty or malformed name")
        _check(name.casefold() not in names, "GPT partition labels are ambiguous")
        names.add(name.casefold())
        ranges.append((first, last, name))
        partitions.append({"name": name, "start_sector": first, "num_sectors": last - first + 1})
    _check(partitions, "GPT contains no used partitions")
    ranges.sort()
    for previous, current in zip(ranges, ranges[1:]):
        _check(previous[1] < current[0],
               f"GPT partitions overlap: {previous[2]} and {current[2]}")
    return GPT(header, partitions, entries)


def validate_pair(primary: GPT, backup: GPT) -> None:
    _check(primary.header["current_lba"] == 1, "expected primary GPT")
    _check(backup.header["current_lba"] == primary.header["alternate_lba"] and
           backup.header["alternate_lba"] == 1, "primary and backup GPT locations disagree")
    for key in ("revision", "disk_guid", "first_usable_lba", "last_usable_lba",
                "entry_count", "entry_size", "entries_crc32"):
        _check(primary.header[key] == backup.header[key], f"primary and backup GPT disagree on {key}")
    _check(primary.entries == backup.entries and primary.partitions == backup.partitions,
           "primary and backup GPT partition arrays differ")


def boot_partition(gpt: GPT) -> dict:
    matches = [part for part in gpt.partitions if part["name"] == "boot"]
    _check(len(matches) == 1, "GPT must contain exactly one partition named boot")
    part = matches[0]
    _check(2048 <= part["num_sectors"] * SECTOR_SIZE <= MAX_BOOT_BYTES,
           "boot partition is outside the supported 2 KiB to 256 MiB capture range")
    return part


def _capture_file(directory: Path, record: dict, expected_name: str, max_bytes: int) -> Path:
    _check(isinstance(record, dict) and record.get("filename") == expected_name,
           f"capture must reference {expected_name}")
    path = directory / expected_name
    _check(path.is_file() and not path.is_symlink(), f"missing regular capture file: {path}")
    _check(0 < path.stat().st_size <= max_bytes, f"invalid capture file size: {path}")
    _check(file_sha256(path) == record.get("sha256"), f"capture SHA-256 mismatch: {path}")
    return path


def load_capture(capture_path: Path) -> dict:
    """Revalidate the complete measured GPT and stock-boot capture before use."""
    capture_path = Path(capture_path)
    _check(capture_path.is_file() and capture_path.stat().st_size <= 4 * 1024 * 1024,
           "capture.json is missing or too large")
    capture = json.loads(capture_path.read_text())
    return validate_capture_data(capture, capture_path.resolve().parent)


def validate_capture_data(capture: dict, directory: Path) -> dict:
    """Validate an in-memory manifest against existing files before publishing."""
    directory = Path(directory).resolve()
    _check(isinstance(capture, dict) and capture.get("schema") == SCHEMA and
           capture.get("source") == "qdl-gpt", "expected a qdl-gpt 9006W capture")
    _check(type(capture.get("sector_size")) is int and capture["sector_size"] == SECTOR_SIZE and
           type(capture.get("physical_partition")) is int and capture["physical_partition"] == 0,
           "capture must describe 512-byte eMMC USER sectors (physical partition 0)")
    _check(isinstance(capture.get("device_id"), str) and
           capture["device_id"].strip() not in ("", "auto"),
           "capture lacks an explicit device selector")
    records = capture.get("gpt", {})
    _check(isinstance(records, dict), "capture GPT records are missing")
    primary_record, backup_record = records.get("primary", {}), records.get("backup", {})
    primary_path = _capture_file(directory, primary_record, "gpt_main0.bin", MAX_GPT_BYTES)
    primary = parse_table(primary_path.read_bytes())
    primary_count = primary.header["entries_lba"] + primary.header["array_sectors"]
    _check(type(primary_record.get("start_sector")) is int and primary_record["start_sector"] == 0 and
           type(primary_record.get("num_sectors")) is int and primary_record["num_sectors"] == primary_count and
           primary_path.stat().st_size == primary_count * SECTOR_SIZE, "primary GPT capture geometry differs")
    backup_path = _capture_file(directory, backup_record, "gpt_backup0.bin", MAX_GPT_BYTES)
    backup_start = backup_record.get("start_sector")
    _check(type(backup_start) is int and 2 <= backup_start < primary.header["alternate_lba"],
           "invalid backup GPT capture start")
    backup = parse_table(backup_path.read_bytes(), base_lba=backup_start,
                         header_lba=primary.header["alternate_lba"])
    validate_pair(primary, backup)
    backup_count = backup.header["current_lba"] - backup.header["entries_lba"] + 1
    _check(backup_start == backup.header["entries_lba"] and
           type(backup_record.get("num_sectors")) is int and backup_record["num_sectors"] == backup_count and
           backup_path.stat().st_size == backup_count * SECTOR_SIZE, "backup GPT capture geometry differs")
    _check(type(capture.get("disk_sectors")) is int and capture["disk_sectors"] == primary.disk_sectors,
           "capture disk capacity disagrees with measured GPT")
    _check(capture.get("disk_guid") == primary.header["disk_guid"],
           "capture disk GUID disagrees with measured GPT")
    for key, value in (("primary_header_crc32", primary.header["header_crc32"]),
                       ("backup_header_crc32", backup.header["header_crc32"]),
                       ("partition_array_crc32", primary.header["entries_crc32"])):
        _check(type(records.get(key)) is int and records[key] == value,
               f"capture {key} differs from measured GPT")
    listed_partitions = capture.get("partitions")
    _check(isinstance(listed_partitions, list) and
           all(isinstance(part, dict) and isinstance(part.get("name"), str) and
               type(part.get("start_sector")) is int and type(part.get("num_sectors")) is int
               for part in listed_partitions) and listed_partitions == primary.partitions,
           "capture partition metadata differs from measured GPT")
    boot = boot_partition(primary)
    boot_record = capture.get("boot", {})
    boot_path = _capture_file(directory, boot_record, "stock-boot.img", MAX_BOOT_BYTES)
    size = boot["num_sectors"] * SECTOR_SIZE
    _check(type(boot_record.get("partition_size_bytes")) is int and boot_record["partition_size_bytes"] == size and
           boot_path.stat().st_size == size and type(boot_record.get("start_sector")) is int and
           boot_record["start_sector"] == boot["start_sector"] and type(boot_record.get("num_sectors")) is int and
           boot_record["num_sectors"] == boot["num_sectors"], "captured boot size/geometry differs from measured GPT")
    with boot_path.open("rb") as source:
        _check(source.read(8) == b"ANDROID!", "captured stock boot lacks the Android boot image magic")
    return capture


# Keep both descriptive names available to callers. This function validates the
# files themselves, not merely the values in an untrusted JSON manifest.
validate_capture = load_capture
