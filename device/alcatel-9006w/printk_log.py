# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Decode only the fixed printk snapshot of the independently profiled r15 kernel.

This module is offline: it opens only named local snapshot files, never a device.
The source profile is also embedded by the restricted Go transport. It is not a
user-selectable memory map. Raw inputs are retained unchanged by this decoder.
"""
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import stat
import struct


PROFILE_PATH = Path(__file__).resolve().parents[2] / "tools/internal/qdl/pixi7_printk_profile.json"
PROFILE = json.loads(PROFILE_PATH.read_text())
if PROFILE.get("schema") != "diamond.alcatel.printk-profile.v1":
    raise ValueError("unsupported bundled printk profile")

EXPECTED_ZIMAGE_SHA256 = PROFILE["image"]["zimage_sha256"]
_FINGERPRINT_SHA256 = PROFILE["fingerprint"]["sha256"]
SNAPSHOT_FILES = {PROFILE["fingerprint"]["filename"]: PROFILE["fingerprint"]["size_bytes"]}
SNAPSHOT_FILES.update({item["filename"]: item["size_bytes"] for item in PROFILE["ranges"]})
SNAPSHOT_FILES.update({item["filename"]: SNAPSHOT_FILES[item["repeat_of"]]
                       for item in PROFILE["repeated_ranges"]})

_U32 = (1 << 32) - 1
_U64 = (1 << 64) - 1
_ID_MASK = PROFILE["layout"]["descriptor_id_mask"]
_COUNT = PROFILE["layout"]["descriptor_count"]
_TEXT_SIZE = PROFILE["layout"]["text_bytes"]
_INFO_BYTES = PROFILE["layout"]["info_bytes"]
_DESC_BYTES = PROFILE["layout"]["descriptor_bytes"]
_DESC_OFFSET = PROFILE["layout"]["info_array_bytes"]
_BOOTSTRAP_ID = (-(_COUNT + 1)) & _ID_MASK
_SKIP_REASONS = (
    "bootstrap", "reserved", "committed", "reusable", "descriptor_id_mismatch",
    "invalid_sequence", "inconsistent_sequence", "lost_text", "invalid_block",
    "outside_text_window", "block_id_mismatch", "invalid_text_length",
)


def _read_exact(directory: Path, name: str) -> bytes:
    """Read a bounded regular file without following its final symlink."""
    size = SNAPSHOT_FILES[name]
    path = directory / name
    try:
        before = path.lstat()
        if not stat.S_ISREG(before.st_mode):
            raise ValueError(f"printk snapshot {name} is not a regular file")
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        descriptor = os.open(path, flags)
        with os.fdopen(descriptor, "rb") as source:
            opened = os.fstat(source.fileno())
            if (not stat.S_ISREG(opened.st_mode) or opened.st_size != size
                    or (before.st_dev, before.st_ino) != (opened.st_dev, opened.st_ino)):
                raise ValueError(f"printk snapshot {name} must be a stable {size}-byte regular file")
            data = source.read(size + 1)
        if len(data) != size:
            raise ValueError(f"printk snapshot {name} must contain exactly {size} bytes")
        return data
    except OSError as error:
        raise ValueError(f"cannot read required printk snapshot {name}: {error}") from error


def _metadata(raw: dict) -> dict:
    expected = PROFILE["expected"]
    values = {"prb": struct.unpack("<I", raw["prb.bin"])[0],
              "log_buf_len": struct.unpack("<I", raw["length.bin"])[0]}
    values.update(zip(PROFILE["layout"]["ring_field_names"],
                      struct.unpack("<12I", raw["ring.bin"])))
    for name, value in expected.items():
        if values[name] != value:
            raise ValueError(f"unsupported or unretained printk metadata: {name} "
                             f"is 0x{values[name]:x}, expected 0x{value:x}; no pointer following")
    head, tail = values["head_id"], values["tail_id"]
    if head > _ID_MASK or tail > _ID_MASK:
        raise ValueError("invalid printk descriptor ID bits")
    values["active_descriptors"] = ((head - tail) & _ID_MASK) + 1
    if values["active_descriptors"] > _COUNT:
        raise ValueError("invalid printk descriptor head/tail span")
    text_head, text_tail = values["text_head_lpos"], values["text_tail_lpos"]
    if text_head % 4 or text_tail % 4:
        raise ValueError("unaligned printk text head/tail")
    values["occupied_text_bytes"] = (text_head - text_tail) & _U32
    if values["occupied_text_bytes"] > _TEXT_SIZE:
        raise ValueError("invalid printk text head/tail span")
    return values


def _record_text(data: bytes, metadata: dict, record_id: int,
                 begin: int, end: int, length: int) -> tuple[bytes, str | None]:
    """Source get_data()/copy_data() rules, plus bounded snapshot coherence."""
    if (begin, end) == (1, 1):
        return b"", "lost_text"
    if (begin, end) == (3, 3):
        return (b"", None) if length == 0 else (b"", "invalid_text_length")
    if begin % 4 or end % 4:
        return b"", "invalid_block"
    begin_wrap, end_wrap = begin >> 17, end >> 17
    if begin_wrap == end_wrap and begin < end:
        offset, block_bytes = begin & (_TEXT_SIZE - 1), end - begin
    elif (((begin + _TEXT_SIZE) & _U32) >> 17) == end_wrap:
        offset, block_bytes = 0, end & (_TEXT_SIZE - 1)
    else:
        return b"", "invalid_block"
    if block_bytes < 4 or offset + block_bytes > _TEXT_SIZE:
        return b"", "invalid_block"
    tail = metadata["text_tail_lpos"]
    begin_distance, end_distance = (begin - tail) & _U32, (end - tail) & _U32
    if not 0 <= begin_distance < end_distance <= metadata["occupied_text_bytes"]:
        return b"", "outside_text_window"
    # The allocator stores the ID at the original and wrapped positions.
    # Both must match before treating any bytes as text from this descriptor.
    original_offset = begin & (_TEXT_SIZE - 1)
    if (struct.unpack_from("<I", data, offset)[0] != record_id
            or struct.unpack_from("<I", data, original_offset)[0] != record_id):
        return b"", "block_id_mismatch"
    if length > block_bytes - 4:
        return b"", "invalid_text_length"
    return data[offset + 4:offset + 4 + length], None


def _safe_text(data: bytes) -> str:
    """Preserve readable UTF-8 and escape controls/invalid bytes for terminals."""
    result = []
    for char in data.decode("utf-8", errors="surrogateescape"):
        code = ord(char)
        if char in ("\n", "\t") or (char.isprintable() and char != "\\"):
            result.append(char)
        elif char == "\\":
            result.append("\\\\")
        elif 0xdc80 <= code <= 0xdcff:
            result.append(f"\\x{code - 0xdc00:02x}")
        elif code <= 0xff:
            result.append(f"\\x{code:02x}")
        else:
            result.append(f"\\u{code:04x}")
    return "".join(result)


def decode_snapshot(directory: Path) -> tuple[str, dict]:
    """Return (dmesg-like text, JSON summary) without altering the raw snapshot.

    Missing/wrong-sized files, profile mismatch or changed repeated controls
    raise ValueError. Individual incomplete/torn records are counted and omitted.
    A valid empty result is not evidence that Linux never ran or that DDR survived.
    """
    directory = Path(directory)
    raw = {"fingerprint.bin": _read_exact(directory, "fingerprint.bin")}
    if hashlib.sha256(raw["fingerprint.bin"]).hexdigest() != _FINGERPRINT_SHA256:
        raise ValueError("kernel code fingerprint mismatch: unsupported kernel or DDR not retained")
    for name in ("prb.bin", "length.bin", "ring.bin"):
        raw[name] = _read_exact(directory, name)
    metadata = _metadata(raw)
    for repeated in PROFILE["repeated_ranges"]:
        name, original = repeated["filename"], repeated["repeat_of"]
        raw[name] = _read_exact(directory, name)
        if raw[name] != raw[original]:
            raise ValueError(f"unstable printk metadata: {name} differs from {original}")
    raw["records.bin"] = _read_exact(directory, "records.bin")
    raw["text.bin"] = _read_exact(directory, "text.bin")

    skipped = Counter({name: 0 for name in _SKIP_REASONS})
    records, candidates = [], []
    for distance in range(metadata["active_descriptors"]):
        record_id = (metadata["tail_id"] + distance) & _ID_MASK
        index = record_id & (_COUNT - 1)
        state_var, begin, end = struct.unpack_from("<3I", raw["records.bin"],
                                                   _DESC_OFFSET + index * _DESC_BYTES)
        if state_var & _ID_MASK != record_id:
            skipped["descriptor_id_mismatch"] += 1
            continue
        state = state_var >> 30
        if state in (0, 1):
            skipped[("reserved", "committed")[state]] += 1
            continue
        sequence, timestamp, length, facility, flags_level = struct.unpack_from(
            "<QQHBB", raw["records.bin"], index * _INFO_BYTES)
        if (record_id == _BOOTSTRAP_ID and state == 3 and sequence == 0
                and begin == end == 1):
            skipped["bootstrap"] += 1
            continue
        if state == 3:
            skipped["reusable"] += 1
            continue
        if index != sequence & (_COUNT - 1) or record_id != (sequence - _COUNT) & _ID_MASK:
            skipped["invalid_sequence"] += 1
            continue
        message, reason = _record_text(raw["text.bin"], metadata, record_id, begin, end, length)
        if reason:
            skipped[reason] += 1
            continue
        candidates.append({"sequence": sequence, "timestamp_ns": timestamp,
                           "level": flags_level >> 5, "facility": facility,
                           "text": _safe_text(message),
                           "sequence_base": (sequence - distance) & _U64})

    # ID wrap is only 30-bit; require the independently stored 64-bit sequences
    # to describe one consecutive interval as well. A tied contradiction gives
    # no trustworthy interval, so retain raw data and omit all conflicting text.
    bases = Counter(record["sequence_base"] for record in candidates)
    if bases:
        ranked = bases.most_common()
        base = ranked[0][0] if len(ranked) == 1 or ranked[0][1] > ranked[1][1] else None
        for record in candidates:
            if record.pop("sequence_base") != base:
                skipped["inconsistent_sequence"] += 1
            else:
                records.append(record)

    lines = []
    for record in records:
        seconds, nanoseconds = divmod(record["timestamp_ns"], 1_000_000_000)
        prefix = f"[{seconds:5d}.{nanoseconds // 1000:06d}] "
        # Prefix each physical line so a multi-line message remains attributable.
        lines.extend(prefix + line for line in record["text"].split("\n"))
    text = "\n".join(lines) + ("\n" if lines else "")
    omitted = sum(skipped.values()) - skipped["bootstrap"]
    summary = {
        "schema": "diamond.alcatel.printk-decoded.v1",
        "profile_id": PROFILE["profile_id"],
        "status": "decoded" if records else "no-finalized-records",
        "expected_zimage_sha256": EXPECTED_ZIMAGE_SHA256,
        "fingerprint_matches": True,
        "repeated_controls_match": True,
        "finalized_records": len(records),
        "omitted_records": omitted,
        "bootstrap_descriptors": skipped["bootstrap"],
        "skipped": dict(skipped),
        "first_sequence": records[0]["sequence"] if records else None,
        "last_sequence": records[-1]["sequence"] if records else None,
        "metadata": metadata,
        "raw_files": {name: {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
                      for name, data in raw.items()},
        "decoded_text_sha256": hashlib.sha256(text.encode()).hexdigest(),
        "raw_inputs_modified": False,
        "freshness_limitations": list(PROFILE["limitations"]),
        "diagnostic": ("Only finalized, bounded records are included; see omitted counts."
                       if records else "No valid finalized record was recovered. This does not "
                       "distinguish early boot failure, a still-empty ring or lost DDR contents."),
    }
    return text, summary
