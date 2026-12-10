#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Inspect local OEM Actions compound firmware files, without opening USB.

The directory layout is documented by 96boards-bubblegum/linaro-adfu-tool,
 tools/extract_actions_fw.py. That project targets S900, not ATM7029B.
Recognition of its container format is not board or protocol verification.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import struct
import sys

MAGIC = b"WFDNUOPMOCSTCA"
ENTRY_SIZE = 64
MAX_ENTRIES = 4096
CHUNK = 1024 * 1024
LABEL = re.compile(rb"[A-Za-z0-9_.-]+")


class PackageError(ValueError):
    pass


def read_exact(stream, count):
    data = stream.read(count)
    if len(data) != count:
        raise PackageError("truncated firmware directory or member")
    return data


def label(raw, *, allow_empty=False):
    value = raw.rstrip(b"\0")
    if not value and allow_empty:
        return ""
    if not LABEL.fullmatch(value) or value in (b".", b".."):
        raise PackageError("invalid directory label")
    return value.decode("ascii")


def digest_range(stream, offset, size):
    stream.seek(offset)
    h = hashlib.sha256()
    while size:
        n = min(CHUNK, size)
        h.update(read_exact(stream, n))
        size -= n
    return h.hexdigest()


def file_identity(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def inspect_package(path, expected_sha256=None):
    if expected_sha256 is not None and not re.fullmatch(r"[a-fA-F0-9]{64}", expected_sha256):
        raise PackageError("expected SHA-256 must contain exactly 64 hexadecimal characters")
    # Reject special files before opening; never inspect a device node or pipe.
    if not stat.S_ISREG(path.stat().st_mode):
        raise PackageError("firmware input must be a regular local file")
    with path.open("rb") as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode):
            raise PackageError("firmware input must be a regular local file")
        size = before.st_size
        header = read_exact(stream, ENTRY_SIZE)
        if not header.startswith(MAGIC):
            raise PackageError("unrecognized Actions container. No offsets inferred; exact format documentation required.")
        directory_size = struct.unpack_from("<Q", header, 16)[0]
        if not (2 * ENTRY_SIZE <= directory_size <= min(size, (MAX_ENTRIES + 1) * ENTRY_SIZE)) or directory_size % ENTRY_SIZE:
            raise PackageError("invalid compound firmware directory length")
        members = []
        names = set()
        for _ in range(directory_size // ENTRY_SIZE - 1):
            entry = read_exact(stream, ENTRY_SIZE)
            name = label(entry[:16])
            fs = label(entry[16:24], allow_empty=True)
            offset, length = struct.unpack_from("<QQ", entry, 24)
            if name.casefold() in names:
                raise PackageError("duplicate directory member name")
            names.add(name.casefold())
            if not length or offset < directory_size or offset > size or length > size - offset:
                raise PackageError(f"member {name} is outside the package or empty")
            members.append({"name": name, "filesystem_label": fs,
                            "package_offset_bytes": offset, "size_bytes": length})
        end = directory_size
        for member in sorted(members, key=lambda m: m["package_offset_bytes"]):
            offset = member["package_offset_bytes"]
            if offset < end:
                raise PackageError("overlapping package members")
            end = offset + member["size_bytes"]
        whole_hash = digest_range(stream, 0, size)
        if expected_sha256 is not None and whole_hash != expected_sha256.lower():
            raise PackageError("firmware SHA-256 differs from supplied digest")
        for member in members:
            member["sha256"] = digest_range(stream, member["package_offset_bytes"], member["size_bytes"])
        if file_identity(before) != file_identity(os.fstat(stream.fileno())):
            raise PackageError("firmware changed during inspection")
    return {
        "schema": "diamond.actions-compound-package.v1",
        "expected_board": "joinet-j13",
        "format": "actions-compound-directory-reference",
        "source_file": path.name,
        "size_bytes": size,
        "sha256": whole_hash,
        "supplied_digest_matched": expected_sha256 is not None,
        "directory_bytes": directory_size,
        "members": members,
        "offset_kind": "local-container-file-offsets-only",
        "board_identity_verified": False,
        "firmware_signature_verified": False,
        "recovery_protocol_verified": False,
        "physical_offsets_verified": False,
        "flash_enabled": False,
        "note": "Structural inspection only; member names and hashes do not establish storage locations or hardware compatibility.",
    }


def main(argv=None):
    p = argparse.ArgumentParser(prog="./flash joinet-j13 adfu package-info", description=__doc__)
    p.add_argument("firmware", type=Path)
    p.add_argument("--sha256", help="compare against a separately obtained trusted package digest")
    args = p.parse_args(argv)
    try:
        report = inspect_package(args.firmware, args.sha256)
    except (OSError, PackageError) as exc:
        print(f"J13 package inspection stopped: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
