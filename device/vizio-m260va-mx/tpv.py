# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""TPV component records. The manufacturer's outer envelope stays opaque."""
from dataclasses import dataclass
import hashlib
import re
import struct

# The VA loader reads 120 then 32 bytes. The first component in the
# LE32D3330 package also starts at byte 152.
ENVELOPE_BYTES = 120 + 32
HEADER = struct.Struct("<4sII")
MEDIA = struct.Struct("<4sI")
TAG = re.compile(rb"[A-Za-z0-9]{4}")
# The TCL 32M150 sample has one four-byte version string before P935.
# This tells us the framing, not which versions a Vizio will accept.
VERSIONED_FIRM = re.compile(rb"iMtK\x08\0\0\0\x04\0\0\0(v[0-9]{3})(?=P935)")
TCL_ENVELOPE_SHA256 = "114f2369e2bf0c5f1a2b35ad57a3b1a62fb2bfc283995c4c09b3a9769d88ea01"


def record_offsets(data):
    """Find bounded, framed components even when embedded in a larger image.

    A P935 header, a bare storage map or strings in a loader's parser do
    not identify a distribution record. Check the framing and payload.
    """
    matches = {}
    for match in re.finditer(rb"cfig|load|firm|pqda", data):
        offset = match.start()
        start = offset + HEADER.size
        if start > len(data):
            continue
        tag, _, length = HEADER.unpack_from(data, offset)
        if not length or length > len(data)-start:
            continue
        if tag == b"cfig":
            if not data.startswith(b"START", start) or length > 65536:
                continue
            try:
                storage_map(data[start:start+length])
            except ValueError:
                continue
        elif tag == b"firm" and VERSIONED_FIRM.match(data, start, start+length):
            pass
        else:
            if length <= MEDIA.size or MEDIA.unpack_from(data, start) != (b"iMtK", 0):
                continue
            magic = {b"firm": b"P935", b"pqda": b"PQHD"}.get(tag)
            if magic and (length < MEDIA.size+4 or not data.startswith(magic, start+MEDIA.size)):
                continue
        matches.setdefault(tag.decode("ascii"), []).append(offset)
    return matches


@dataclass(frozen=True)
class Record:
    tag: bytes
    body: bytes
    flags: int = 0

    def encode(self):
        if not TAG.fullmatch(self.tag) or not self.body:
            raise ValueError("Invalid TPV component")
        return HEADER.pack(self.tag, self.flags, len(self.body)) + self.body

    def media_version(self):
        match = VERSIONED_FIRM.match(self.body) if self.tag == b"firm" else None
        return match[1].decode("ascii") if match else None

    def payload(self):
        if not self.body.startswith(b"iMtK"):
            return self.body
        if len(self.body) < MEDIA.size:
            raise ValueError("Truncated iMtK header")
        _, extra = MEDIA.unpack_from(self.body)
        if extra and not self.media_version():
            raise ValueError("Unknown iMtK extended header")
        if len(self.body) <= MEDIA.size + extra:
            raise ValueError("Missing iMtK payload")
        return self.body[MEDIA.size + extra:]


def records(data, offset=0):
    """Read complete records with no alignment or padding between tags."""
    if not 0 <= offset < len(data):
        raise ValueError("Missing TPV records")
    seen = set()
    while offset < len(data):
        if len(data) - offset < HEADER.size:
            raise ValueError("Truncated TPV record header")
        tag, flags, size = HEADER.unpack_from(data, offset)
        if not TAG.fullmatch(tag) or tag in seen:
            raise ValueError("Invalid or duplicate TPV tag")
        seen.add(tag)
        start = offset + HEADER.size
        if not 0 < size <= len(data) - start:
            raise ValueError("Invalid TPV record length")
        yield Record(tag, data[start:start+size], flags)
        offset = start + size


def storage_map(payload):
    lines = payload.splitlines()
    if (len(lines) < 5 or lines[0] != b"START" or lines[-1] != b"END" or
            (len(lines) - 2) % 3):
        raise ValueError("Invalid TPV storage map")
    result = {}
    for i in range(1, len(lines)-1, 3):
        tag, medium, slot = lines[i:i+3]
        if (not TAG.fullmatch(tag) or medium not in (b"nor", b"nand") or
                not re.fullmatch(rb"[0-9]{1,5}", slot)):
            raise ValueError("Invalid TPV storage mapping")
        name = tag.decode("ascii")
        if name in result:
            raise ValueError("Duplicate TPV storage mapping")
        result[name] = {"medium": medium.decode("ascii"), "index": int(slot)}
    return result


def inventory(data, offset=0):
    """Index the inner records. Neither their hashes nor the tags validate the envelope."""
    items = []
    result = {"records": items}
    for record in records(data, offset):
        payload = record.payload()
        start = offset + HEADER.size + len(record.body) - len(payload)
        items.append({"tag": record.tag.decode("ascii"), "flags": record.flags,
                      "payload_offset": start, "payload_bytes": len(payload),
                      "sha256": hashlib.sha256(payload).hexdigest()})
        version = record.media_version()
        if version:
            items[-1]["media_version"] = version
        if record.tag == b"cfig":
            result["storage_map"] = storage_map(payload)
        offset = start + len(payload)
    return result
