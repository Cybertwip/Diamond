#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Verify and extract the stock Vizio VA firmware component from a NOR backup."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import struct
import tempfile

import lzhs
import tpv

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_INPUT = ROOT / "firmware/vizio-m260va-mx/VIZIO_M260VA.bin"
REPORT = ROOT / "build/reports/armv5te/vizio-m260va-mx/stock"
NOR_SIZE = 8 << 20
LOADER = 0x2740
TRAILER = 0x23780
FIRM = 0x30000
RESOURCES = 0x5e0000
PICTURE = 0x600000
CONFIG = 0x700000
BLOCK_BYTES = 0x10000
HEADER_BYTES = 0x90


def word_sum(data):
    return sum(n for n, in struct.iter_unpack("<I", data)) & 0xffffffff


def identify_project(boot, main):
    # A NOR image may contain a replacement loader. Require the same TPV
    # project in both sections, even if both advertise the same SoC.
    marker = re.compile(rb"VIZIO_VA\x00(5387DTD_[a-zA-Z0-9_]{1,48})\x00")
    projects = set(marker.findall(boot))
    if len(projects) != 1 or projects != set(marker.findall(main)):
        raise ValueError("Missing or mismatched Vizio loader and firmware projects")
    return projects.pop().decode("ascii")


def firmware_references(main):
    # These describe code compiled into the image, not detected hardware.
    profiles = re.findall(rb"\bFBM_MEM_CFG_MT5387_(\d{1,3})MB Model\b", main)
    return {
        "mt5387_fbm_profiles_mib": sorted({int(size) for size in profiles}),
        "nucleus_plus": b"Nucleus PLUS - Integrator" in main,
    }


def parse_backup(data):
    if len(data) != NOR_SIZE:
        raise ValueError("Expected an 8 MiB VA NOR backup")
    # The raw boot area has a TPV trailer. The first stage and the X935
    # loader together, including that trailer, sum to all ones.
    magic, length, codec = struct.unpack_from("<4sII", data, LOADER)
    if magic != b"X935" or codec != 2 or LOADER + 64 + length > TRAILER:
        raise ValueError("Invalid X935 loader header")
    if word_sum(data[:TRAILER + 128]) != 0xffffffff:
        raise ValueError("Loader region checksum mismatch")
    if data[TRAILER + 16:TRAILER + 24] != b"#DH@FiRm":
        raise ValueError("Missing MediaTek loader trailer")
    boot = lzhs.decode(data[LOADER + 64:LOADER + 64 + length])

    magic, size, codec, address, _, _, checksum, _ = struct.unpack_from("<4s7I", data, FIRM)
    start = FIRM + HEADER_BYTES
    end = start + size
    if magic != b"P935" or codec != 2 or address != 0x10000 or end > RESOURCES:
        raise ValueError("Invalid P935 firmware header")
    # The loader adds complete little-endian words, including the final
    # partial word's padding from flash, even though size excludes padding.
    if word_sum(data[start:(end + 3) & ~3]) != checksum:
        raise ValueError("P935 firmware checksum mismatch")
    for offset, copy, name in [(32, 0, b"TPV"), (48, 32, b"VIZIO_VA"), (80, 64, b"IDTV")]:
        for at in (FIRM + offset, TRAILER + copy):
            if not data.startswith(name + b"\0", at):
                raise ValueError("Inconsistent TPV / VIZIO_VA / IDTV identification")
    main = lzhs.decode(data[start:end])
    version = re.search(rb"VIZIO_VA\x00+(V[0-9]+\.[0-9]+)\x00+IDTV\x00", main)
    models = [model for model in ("M260VA", "M260VA-MX") if model.encode() + b"\0" in main]
    if not version or len(models) != 2:
        raise ValueError("Could not identify the M260VA family in the decoded firmware")
    if data[PICTURE:PICTURE + 4] != b"PQHD":
        raise ValueError("Missing picture settings header")

    match = re.search(rb"VIZIO_[A-Z0-9_]+_MT5387_[A-Z0-9_]+\x00", boot)
    component = data[FIRM:end]
    report = {
        "format": "VIZIO_VA NOR", "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
        "models_in_firmware": models, "software_version": version[1].decode("ascii"),
        "project": identify_project(boot, main),
        "firmware_references": firmware_references(main),
        "loader": {"offset": LOADER, "format": "X935", "decoded_bytes": len(boot)},
        "firm": {"offset": FIRM, "format": "P935", "bytes": len(component),
                 "decoded_bytes": len(main), "sha256": hashlib.sha256(component).hexdigest()},
        "picture_settings_offset": PICTURE,
        "usb_loader": {
            "filename_prefix": match[0][:-1].decode("ascii") if match else None,
            "default_filename": "upgrade.pkg" if b"upgrade.pkg\0" in boot else None,
            "fat_mount": b"/mnt/usb_0\0" in boot,
        },
        "checksums_verified": ["boot area", "loader LZHS", "P935 payload", "firmware LZHS"],
        "flashable": False,
        "note": "Stock inner firmware only. No USB package or signature has been validated.",
    }
    return report, component


def component_records(data, component):
    """Reconstruct a candidate record stream for offline comparison only."""
    config = data[CONFIG:CONFIG+BLOCK_BYTES].rstrip(b"\xff")
    if tpv.storage_map(config) != {"pqda": {"medium": "nor", "index": 5}}:
        raise ValueError("Unrecognized NOR component map")
    # Preserve the entire final occupied PQHD block. The exact length in
    # an original Vizio distribution is unknown.
    picture_bytes = len(data[PICTURE:CONFIG].rstrip(b"\xff"))
    picture_bytes = (picture_bytes + BLOCK_BYTES - 1) // BLOCK_BYTES * BLOCK_BYTES
    sections = [(b"load", data[:TRAILER+128]), (b"firm", component),
                (b"pqda", data[PICTURE:PICTURE+picture_bytes])]
    records = [tpv.Record(b"cfig", config)]
    for tag, payload in sections:
        records.append(tpv.Record(tag, tpv.MEDIA.pack(b"iMtK", 0) + payload))
    stream = b"".join(record.encode() for record in records)
    if [(record.tag, record.payload()) for record in tpv.records(stream)] != [
            (b"cfig", config), *sections]:
        raise ValueError("Reconstructed TPV records failed byte comparison")
    return stream


def extract(source, *, include_records=False):
    info = source.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_size != NOR_SIZE:
        raise ValueError("Expected a regular 8 MiB NOR backup file")
    data = source.read_bytes()
    report, component = parse_backup(data)
    artifacts = {"stock-firm.p935": component}
    if include_records:
        stream = component_records(data, component)
        artifacts["stock.tpv-records"] = stream
        report["candidate_records"] = {
            "source": "Vizio NOR components in the observed TPV record layout",
            "note": "No USB envelope. Order and PQHD extent inferred. Offline comparison only.",
            "sha256": hashlib.sha256(stream).hexdigest(), **tpv.inventory(stream),
        }
    artifacts["report.json"] = (json.dumps(report, indent=2) + "\n").encode()
    REPORT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=REPORT) as tmp:
        for name, content in artifacts.items():
            path = Path(tmp) / name
            path.write_bytes(content)
            os.replace(path, REPORT / name)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, nargs="?", default=DEFAULT_INPUT)
    parser.add_argument("--records", action="store_true",
                        help="Reconstruct unwrapped component records for offline comparison")
    args = parser.parse_args()
    try:
        print(json.dumps(extract(args.input, include_records=args.records), indent=2))
    except (OSError, ValueError) as error:
        parser.exit(1, f"Stock firmware extraction failed: {error}\n")
