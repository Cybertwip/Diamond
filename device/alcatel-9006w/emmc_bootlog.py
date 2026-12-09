# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Decode the fixed Alcatel BOOT-tail pstore console without device access.

The format is upstream Linux fs/pstore/zone.c's ARM32 little-endian
psz_buffer: u32 signature, signed atomic32 datalen, signed atomic32 start.
There is no CRC or per-write transaction identifier. Structural validation
cannot prove that a power-interrupted record is intact or recent.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import stat
import struct
import uuid

from gpt import boot_partition, load_capture, parse_table

HERE = Path(__file__).resolve().parent
PROFILE = json.loads((HERE / "bootlog_profile.json").read_text())
MAX_GPT_PREFIX_BYTES = 65536
HEADER_BYTES = 2048
RESULT_SCHEMA = "diamond.alcatel.emmc-bootlog-result.v1"
_DYNAMIC = {"partition_number", "partition_start_sector", "partition_uuid",
            "disk_guid", "disk_num_sectors", "gpt_prefix_bytes", "gpt_prefix_sha256"}
_GUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
_ID = re.compile(r"[0-9a-f]{32}")
_ACTIVATION = re.compile(
    rb"^(?:<[0-9]{1,3}>)?(?:\[ *[0-9]+\.[0-9]+\] *)?"
    rb"(?:diamond_bootlog: )?DIAMOND_BOOTLOG_ACTIVE id=([0-9a-f]{32})$"
)


def validate_profile(profile: dict) -> dict:
    """Validate the fixed format and a capture-derived partition binding."""
    if not isinstance(profile, dict) or set(profile) - (set(PROFILE) | _DYNAMIC | {"image_role"}):
        raise ValueError("unknown or malformed Alcatel boot-log profile")
    if not (set(PROFILE) | _DYNAMIC) <= set(profile):
        raise ValueError("incomplete Alcatel boot-log profile")
    for name, expected in PROFILE.items():
        if type(profile[name]) is not type(expected) or profile[name] != expected:
            raise ValueError(f"boot-log profile differs from the fixed {name}")
    for name in ("partition_number", "partition_start_sector", "disk_num_sectors", "gpt_prefix_bytes"):
        if type(profile[name]) is not int:
            raise ValueError(f"boot-log profile {name} must be an integer")
    for name in ("partition_uuid", "disk_guid"):
        value = profile[name]
        if not isinstance(value, str) or not _GUID.fullmatch(value) or uuid.UUID(value).int == 0:
            raise ValueError(f"boot-log profile {name} is not a nonzero canonical GUID")
    digest = profile["gpt_prefix_sha256"]
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("boot-log profile lacks a primary-GPT SHA-256")
    if not (1 <= profile["partition_number"] <= 512 and
            1536 <= profile["gpt_prefix_bytes"] <= MAX_GPT_PREFIX_BYTES and
            profile["gpt_prefix_bytes"] % 512 == 0 and
            profile["gpt_prefix_bytes"] // 512 <= profile["partition_start_sector"] and
            profile["partition_start_sector"] + profile["partition_num_sectors"] < profile["disk_num_sectors"] < 2**32):
        raise ValueError("boot-log profile partition/GPT geometry is outside its bounds")
    role = profile.get("image_role", "diamond")
    if role not in ("diamond", "recovery"):
        raise ValueError("boot-log image_role must be diamond or recovery")
    return {**profile, "image_role": role}


def profile_for_capture(capture_path: Path) -> dict:
    """Derive the BOOT UUID from the already revalidated primary GPT.

    No offsets are inferred from a donor tree. The original input files are
    opened only for reading; this function does not create or modify files.
    """
    capture_path = Path(capture_path)
    if capture_path.is_dir():
        capture_path = capture_path / "capture.json"
    capture = load_capture(capture_path)
    directory = capture_path.resolve().parent
    primary_bytes = (directory / "gpt_main0.bin").read_bytes()
    if not 1536 <= len(primary_bytes) <= MAX_GPT_PREFIX_BYTES:
        raise ValueError("captured primary GPT exceeds the bounded boot-log prefix")
    primary = parse_table(primary_bytes)
    boot = boot_partition(primary)
    if boot["num_sectors"] != PROFILE["partition_num_sectors"]:
        raise ValueError("persistent console requires the measured 32 MiB BOOT partition")
    entry_size = primary.header["entry_size"]
    matches = []
    for index in range(primary.header["entry_count"]):
        entry = primary.entries[index * entry_size:(index + 1) * entry_size]
        if entry[:16] != bytes(16) and entry[56:128].decode("utf-16-le").split("\0", 1)[0] == "boot":
            matches.append((index + 1, str(uuid.UUID(bytes_le=entry[16:32]))))
    if len(matches) != 1:
        raise ValueError("validated GPT does not identify one BOOT partition UUID")
    number, part_uuid = matches[0]
    with (directory / "stock-boot.img").open("rb") as source:
        header = source.read(HEADER_BYTES)
    _header_identity(header)  # Reject malformed layout or payload/tail overlap.
    return validate_profile({
        **PROFILE, "partition_number": number,
        "partition_start_sector": boot["start_sector"], "partition_uuid": part_uuid,
        "disk_guid": capture["disk_guid"], "disk_num_sectors": capture["disk_sectors"],
        "gpt_prefix_bytes": len(primary_bytes),
        "gpt_prefix_sha256": hashlib.sha256(primary_bytes).hexdigest(),
        "image_role": "diamond",
    })


def _header_identity(header: bytes) -> tuple[str | None, str]:
    if len(header) < HEADER_BYTES or header[:8] != b"ANDROID!":
        raise ValueError("missing complete legacy Android boot header")
    kernel, kaddr, ramdisk, raddr, second, _, tags, page, dt, reserved = struct.unpack_from("<10I", header, 8)
    if (page not in (2048, 4096, 8192, 16384) or reserved or second or
            not kernel or not ramdisk or min(kaddr, raddr, tags) == 0 or 1 <= dt <= 4):
        raise ValueError("unsupported legacy Android boot header")
    align = lambda size: (size + page - 1) // page * page
    end = page + align(kernel) + align(ramdisk) + align(dt)
    if end > PROFILE["tail_offset_bytes"]:
        raise ValueError("Android boot payload overlaps the reserved console tail")
    raw = header[64:576].split(b"\0", 1)[0] + header[608:1632].split(b"\0", 1)[0]
    try:
        cmdline = raw.decode("ascii", "strict")
    except UnicodeDecodeError as exc:
        raise ValueError("boot command line is not ASCII") from exc
    if any(ord(char) < 32 or ord(char) == 127 for char in cmdline):
        raise ValueError("boot command line contains control characters")
    prefix = PROFILE["boot_id_parameter"]
    tokens = [value for name, value in _kernel_parameters(cmdline) if name.replace("-", "_") == prefix]
    if not tokens:
        return None, cmdline
    if len(tokens) != 1 or tokens[0] is None:
        raise ValueError("boot-log ID is duplicated or malformed")
    value = tokens[0]
    if not _ID.fullmatch(value) or value == "0" * 32:
        raise ValueError("boot-log ID must be one nonzero lowercase 32-hex token")
    return value, cmdline


def _kernel_parameters(cmdline: str):
    """Read next_arg-style double quoting, stopping before init arguments.

    Backslash and single quote are not shell escapes in the kernel parser.
    Unclosed quotes are treated as an invalid identity, never guessed.
    """
    position = 0
    while position < len(cmdline):
        while position < len(cmdline) and cmdline[position] == " ":
            position += 1
        begin, quoted = position, False
        while position < len(cmdline):
            char = cmdline[position]
            if char == '"':
                quoted = not quoted
            if char == " " and not quoted:
                break
            position += 1
        if quoted:
            raise ValueError("boot command line contains an unclosed double quote")
        token = cmdline[begin:position]
        if not token:
            return
        if token.startswith('"') and token.endswith('"'):
            token = token[1:-1]
        name, equals, value = token.partition("=")
        if not equals and name == "--":
            return
        if equals and value.startswith('"') and value.endswith('"'):
            value = value[1:-1]
        yield name, value if equals else None


def safe_console_text(data: bytes) -> str:
    """Preserve line breaks; visibly escape every other control/non-ASCII byte."""
    return "".join("\n" if value == 10 else "\\\\" if value == 92 else
                   chr(value) if 32 <= value <= 126 else f"\\x{value:02x}" for value in data)


def decode_parts(header: bytes, zone: bytes, expected_profile: dict | None = None) -> tuple[str, dict]:
    profile = validate_profile(expected_profile) if expected_profile is not None else PROFILE
    report = {
        "schema": RESULT_SCHEMA, "status": "unavailable",
        "format": PROFILE["format"], "image_role": profile.get("image_role", "unknown"),
        "installed_image_id": None, "activation_id": None, "activation_ids": [],
        "freshness": "unknown", "same_image_id": False,
        "freshness_limit": "An image ID identifies a build, not a boot attempt; a matching marker may belong to an earlier attempt of that image.",
        "integrity": "not-validated",
        "integrity_limit": "Upstream pstore/zone has no checksum or atomic-write guarantee; valid structure cannot exclude torn or stale payload bytes.",
        "scope": "Saved console after the storage backend became usable; missing logs do not prove Linux never ran.",
        "device_write_operations": [], "device_reset_requested": False,
    }
    try:
        image_id, _ = _header_identity(header)
        report["installed_image_id"] = image_id
        report["header_identity"] = "valid" if image_id else "no-bootlog-id"
    except ValueError as exc:
        report["header_identity"] = "invalid"
        report["header_reason"] = str(exc)
        image_id = None
    if len(zone) != PROFILE["tail_size_bytes"]:
        report.update(status="invalid", reason="truncated or oversized fixed console zone", integrity="invalid-or-torn")
        return "", report
    report["zone_sha256"] = hashlib.sha256(zone).hexdigest()
    signature, length, start = struct.unpack_from("<Iii", zone)
    capacity = len(zone) - PROFILE["zone_header_bytes"]
    report["zone"] = {"signature": signature, "datalen": length, "start": start, "capacity": capacity}
    if signature != PROFILE["zone_signature"]:
        report.update(reason="no supported console signature", integrity="unavailable")
        return "", report
    if not (0 <= length <= capacity and 0 <= start <= capacity) or (length < capacity and start != length):
        report.update(status="invalid", reason="inconsistent console length/cursor; possibly torn or another layout", integrity="invalid-or-torn")
        return "", report
    report["integrity"] = "structure-only-no-checksum"
    if not length:
        report.update(status="empty", reason="console header is valid but contains no saved bytes")
        return "", report
    data = zone[PROFILE["zone_header_bytes"]:]
    payload = data[:length] if length < capacity else data[start:] + data[:start]
    markers, marker_count, malformed = [], 0, 0
    for line in payload.split(b"\n"):
        if b"DIAMOND_BOOTLOG_ACTIVE" not in line:
            continue
        match = _ACTIVATION.fullmatch(line)
        if match and match[1] != b"0" * 32:
            marker_count += 1
            if len(markers) < 16:
                markers.append(match[1].decode("ascii"))
        else:
            malformed += 1
    report.update(status="decoded", decoded_bytes=len(payload), wrapped=length == capacity,
                  activation_ids=markers, activation_marker_count=marker_count,
                  activation_ids_truncated=marker_count > len(markers),
                  malformed_activation_markers=malformed)
    if marker_count == 1 and malformed == 0:
        report["activation_id"] = markers[0]
        if image_id is None:
            report["freshness"] = "saved-image-unbound"
        elif image_id == markers[0]:
            report["freshness"] = "matching-image-unknown-boot-attempt"
            report["same_image_id"] = True
        else:
            report["freshness"] = "different-image-stale-for-installed-image"
    elif markers or malformed:
        report["freshness"] = "ambiguous-activation-markers"
    else:
        report["freshness"] = "unknown-no-activation-marker"
    return safe_console_text(payload), report


def decode_boot_partition(path: Path, expected_profile: dict | None = None) -> tuple[str, dict]:
    """Read only a regular captured whole-BOOT file, never a device node."""
    if expected_profile is not None:
        validate_profile(expected_profile)
    path = Path(path)
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("offline boot-log input must be a regular capture file")
    if info.st_size != PROFILE["partition_size_bytes"]:
        text, report = decode_parts(b"", b"", expected_profile)
        report["reason"] = "input is not a complete 32 MiB BOOT capture"
        report["input_bytes"] = info.st_size
        return text, report
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as source:
        opened = os.fstat(source.fileno())
        if not stat.S_ISREG(opened.st_mode) or (opened.st_dev, opened.st_ino, opened.st_size) != (info.st_dev, info.st_ino, info.st_size):
            raise ValueError("offline input changed before its bounded read")
        header = source.read(HEADER_BYTES)
        source.seek(PROFILE["tail_offset_bytes"])
        zone = source.read(PROFILE["tail_size_bytes"] + 1)
    after = path.lstat()
    if (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns) != (
            after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns):
        raise ValueError("captured BOOT file changed while it was decoded")
    return decode_parts(header, zone, expected_profile)
