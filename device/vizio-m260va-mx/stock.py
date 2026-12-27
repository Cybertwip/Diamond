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
PACKAGE_DIR = Path("build/package/armv5te/vizio-m260va-mx")
VGA_NAME = "diamond-vga.p935"
DEFAULT_INPUT = ROOT / "firmware/vizio-m260va-mx/VIZIO_M260VA.bin"
REFERENCE = DEFAULT_INPUT.parent / "reference/upgrade_loader.pkg"
REPORT = ROOT / "build/stage/reports/armv5te/vizio-m260va-mx/stock"
NOR_SIZE = 8 << 20
VA_USB_MAX_BYTES = 64 << 20
LOADER = 0x2740
TRAILER = 0x23780
FIRM = 0x30000
RESOURCES = 0x5e0000
PICTURE = 0x600000
CONFIG = 0x700000
BLOCK_BYTES = 0x10000
HEADER_BYTES = 0x90
WARM_ID = b"Diamond MT5387 warm v1\0"
# The offsets below describe the two decoded programs from the local VA
# backup. The version string alone cannot identify a particular X935 build.
VA_LOADER_SHA256 = "a23d0286be8e51fce9fdb0e10f45486b1404b72b91a8ac04a084287f2916c0cc"
VA_MAIN_SHA256 = "a1a83a3e0b2e467ceb319b7375a7290304d0b74e2cc9e6e34851f2afa72c23f4"


def word_sum(data):
    return sum(n for n, in struct.iter_unpack("<I", data)) & 0xffffffff


def identify_project(*images):
    # A NOR image may contain a replacement loader. Require the same TPV
    # project in both sections, even if both advertise the same SoC.
    marker = re.compile(rb"VIZIO_VA\x00(5387DTD_[a-zA-Z0-9_]{1,48})\x00")
    projects = [set(marker.findall(image)) for image in images]
    if not projects or len(projects[0]) != 1 or any(p != projects[0] for p in projects[1:]):
        raise ValueError("Missing or mismatched Vizio loader and firmware projects")
    return projects[0].pop().decode("ascii")


def firmware_references(main):
    # These describe code compiled into the image, not detected hardware.
    profiles = re.findall(rb"\bFBM_MEM_CFG_MT5387_(\d{1,3})MB Model\b", main)
    return {
        "mt5387_fbm_profiles_mib": sorted({int(size) for size in profiles}),
        "nucleus_plus": b"Nucleus PLUS - Integrator" in main,
    }


def usb_discovery(boot, main):
    """Distinguish startup discovery from the running TV's upgrade view."""
    match = re.search(rb"VIZIO_[A-Z0-9_]+_MT5387_[A-Z0-9_]+\x00", boot)
    result = {
        "filename_prefix": match[0][:-1].decode("ascii") if match else None,
        "default_filename": "upgrade.pkg" if b"upgrade.pkg\0" in boot else None,
        "fat_mount": b"/mnt/usb_0\0" in boot,
    }
    if hashlib.sha256(boot).hexdigest() == VA_LOADER_SHA256:
        # X935 +0x550 calls the USB check before the P935 load at +0x572.
        # The filename comparison at +0x5b32 ends at the sixth underscore.
        # +0x60b8 loads the polling deadline for already detected media.
        result["startup"] = {
            "scan_before_firm": True,
            "medium_wait_ms": struct.unpack_from("<I", boot, 0x6370)[0],
            "directory": "/",
            "search_order": [result["filename_prefix"] + "_*.pkg", result["default_filename"]],
            "maximum_file_bytes": VA_USB_MAX_BYTES,
            "authentication": "HMAC",
        }
    if hashlib.sha256(main).hexdigest() == VA_MAIN_SHA256:
        # P935 at 0x10000. The callback at 0x15d9c0 checks the wake reason
        # before subscribing to USB events. This value is not a key code.
        result["running_tv"] = {"wake_reason": main[0x14d9ce], "log_label": "MENU pressed",
                                "first_filename": "upgrade.pkg"}
    return result


def panel_profiles(data, boot, main):
    """Correlate the VA loader's panel IDs, the TV application and PQHD."""
    if (hashlib.sha256(boot).hexdigest() != VA_LOADER_SHA256 or
            hashlib.sha256(main).hexdigest() != VA_MAIN_SHA256):
        return None
    # At X935 +0xabc0 the name lookup uses a Thumb halfword jump table.
    # The last four IDs are not in the order of the strings in the BIN.
    profiles = []
    for index in (126, 130, 133, 134, 135, 136):
        jump = struct.unpack_from("<H", boot, 0xabd4+2*index)[0]
        entry = 0xabd6+2*jump
        adr = struct.unpack_from("<H", boot, entry)[0]
        if adr >> 8 != 0xa0:
            raise ValueError("Unexpected VA panel lookup")
        start = ((entry+4) & ~3) + 4*(adr & 255)
        name = boot[start:boot.index(b"\0", start)]
        first, second = 0x4a6ac+64*index, 0x4b0d14+64*index
        row = boot[first:first+64]
        if row != main[second:second+64]:
            raise ValueError("VA loader and application panel timings disagree")
        width, height = struct.unpack_from("<HH", row)
        # The GAID records use an additional separator for the TPV 26.
        picture_name = name.replace(b"TPV26_", b"TPV_26_")
        picture = data.find(b"GAID" + bytes(4) + picture_name + b"\0", PICTURE, CONFIG)
        profiles.append({
            "index": index, "name": name.decode("ascii"), "width": width, "height": height,
            "loader_table_offset": first, "main_table_offset": second,
            "picture_data_offset": picture if picture >= 0 else None,
        })
    return {"profiles": profiles, "selected": None,
            "note": "Compiled choices only. The live panel ID is not established by the NOR backup."}


def decode_p935(component, padding=None):
    if len(component) < HEADER_BYTES:
        raise ValueError("Truncated P935 firmware header")
    magic, size, codec, address, _, _, checksum, _ = struct.unpack_from("<4s7I", component)
    if (magic != b"P935" or codec != 2 or address != 0x10000 or
            HEADER_BYTES + size != len(component) or len(component) > RESOURCES - FIRM):
        raise ValueError("Invalid P935 firmware header")
    # On NOR the last word includes erased bytes outside the component.
    # Standalone records omit those bytes.
    if padding is None:
        padding = b"\xff" * (-size % 4)
    payload = component[HEADER_BYTES:]
    if len(padding) != -size % 4 or word_sum(payload + padding) != checksum:
        raise ValueError("P935 firmware checksum mismatch")
    for at, name in [(32, b"TPV"), (48, b"VIZIO_VA"), (80, b"IDTV")]:
        if not component.startswith(name + b"\0", at):
            raise ValueError("Inconsistent TPV / VIZIO_VA / IDTV identification")
    return lzhs.decode(payload)


def decode_firm(component, padding=None):
    main = decode_p935(component, padding)
    return stock_identity(main)


def stock_identity(main):
    version = re.search(rb"VIZIO_VA\x00+(V[0-9]+\.[0-9]+)\x00+IDTV\x00", main)
    models = [model for model in ("M260VA", "M260VA-MX") if model.encode() + b"\0" in main]
    if not version or len(models) != 2:
        raise ValueError("Could not identify the M260VA family in the decoded firmware")
    return main, models, version[1].decode("ascii")


def warm_record(original, program):
    """Build an unwrapped firmware record using a previously checked NOR header."""
    if program[4:4+len(WARM_ID)] != WARM_ID:
        raise ValueError("Expected the linked Diamond warm entry")
    header = bytearray(original[:HEADER_BYTES])
    member = lzhs.encode(program)
    if HEADER_BYTES + len(member) > RESOURCES - FIRM:
        raise ValueError("Encoded program exceeds the Vizio firmware area")
    struct.pack_into("<I", header, 4, len(member))
    struct.pack_into("<I", header, 24, word_sum(member + b"\xff" * (-len(member) % 4)))
    return tpv.Record(b"firm", tpv.MEDIA.pack(b"iMtK", 0) + header + member).encode()


def fit_report(data, original, component):
    """Measure erase-block usage. Never write a NOR image or claim a free partition."""
    start = (FIRM + len(original) + BLOCK_BYTES - 1) // BLOCK_BYTES * BLOCK_BYTES
    rounded = (len(component) + BLOCK_BYTES - 1) // BLOCK_BYTES * BLOCK_BYTES
    if start > RESOURCES or rounded > RESOURCES - FIRM:
        raise ValueError("Firmware would cross the resource boundary")
    erased = data[start:RESOURCES]
    if len(erased) != RESOURCES-start or erased.strip(b"\xff"):
        raise ValueError("Unexpected data between the original firmware and resources")
    return {"stock_end": FIRM+len(original), "firmware_area_bytes": RESOURCES-FIRM,
            "resource_offset": RESOURCES, "erased_tail_start": start,
            "erased_tail_bytes": len(erased), "component_bytes": len(component),
            "rounded_bytes": rounded, "fits_erased_tail": rounded <= len(erased),
            "erase_block_bytes": BLOCK_BYTES}


def decode_loader(data):
    if len(data) != NOR_SIZE:
        raise ValueError("Expected an 8 MiB VA NOR backup")
    # The raw boot area has a TPV trailer. The first stage and the X935
    # loader together, including that trailer, sum to all ones.
    magic, length, codec = struct.unpack_from("<4sII", data, LOADER)
    if magic != b"X935" or codec != 2 or LOADER + 64 + length > TRAILER:
        raise ValueError("Invalid X935 loader header")
    if word_sum(data[:TRAILER + 128]) != 0xffffffff:
        raise ValueError("Loader region checksum mismatch")
    for at, name in [(0, b"TPV"), (16, b"#DH@FiRm"), (32, b"VIZIO_VA"), (64, b"IDTV")]:
        if not data.startswith(name + b"\0", TRAILER + at):
            raise ValueError("Inconsistent MediaTek loader trailer")
    return lzhs.decode(data[LOADER + 64:LOADER + 64 + length])


def parse_backup(data):
    boot = decode_loader(data)
    end = FIRM + HEADER_BYTES + struct.unpack_from("<I", data, FIRM + 4)[0]
    if end > RESOURCES:
        raise ValueError("P935 component extends into the resource area")
    component = data[FIRM:end]
    main, models, version = decode_firm(component, data[end:(end+3) & ~3])
    if data[PICTURE:PICTURE + 4] != b"PQHD":
        raise ValueError("Missing picture settings header")

    report = {
        "format": "VIZIO_VA NOR", "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
        "models_in_firmware": models, "software_version": version,
        "project": identify_project(boot, main),
        "firmware_references": firmware_references(main),
        "display": panel_profiles(data, boot, main),
        "loader": {"offset": LOADER, "format": "X935", "decoded_bytes": len(boot),
                   "decoded_sha256": hashlib.sha256(boot).hexdigest()},
        "firm": {"offset": FIRM, "format": "P935", "bytes": len(component),
                 "decoded_bytes": len(main), "sha256": hashlib.sha256(component).hexdigest()},
        "picture_settings_offset": PICTURE,
        "usb_loader": usb_discovery(boot, main),
        "distribution_record_offsets": {
            "nor": tpv.record_offsets(data),
            "decoded_loader": tpv.record_offsets(boot),
            "decoded_firmware": tpv.record_offsets(main),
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


def compare_reference(path, candidate):
    """Check the reference layout without transferring its header or hardware data."""
    if path.parent.is_symlink() or not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError("Expected a regular TPV reference package")
    data = path.read_bytes()
    digest = hashlib.sha256(data[:tpv.ENVELOPE_BYTES])
    tags = []
    mapping = {}
    for record in tpv.records(data, tpv.ENVELOPE_BYTES):
        digest.update(record.encode())
        tags.append(record.tag.decode("ascii"))
        if record.tag == b"cfig":
            mapping = tpv.storage_map(record.payload())
    if digest.digest() != hashlib.sha256(data).digest():
        raise ValueError("TPV reference failed byte-for-byte reconstruction")
    return {
        "file": f"reference/{path.name}", "sha256": digest.hexdigest(),
        "distribution_record_offsets": tpv.record_offsets(data),
        "record_round_trip": "identical", "tags": tags,
        "candidate_only": [item["tag"] for item in candidate["records"] if item["tag"] not in tags],
        "reference_pqda": mapping.get("pqda"), "candidate_pqda": candidate["storage_map"]["pqda"],
        "note": "Layout comparison only. No reference components or header copied.",
    }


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
        if REFERENCE.exists():
            report["reference_comparison"] = compare_reference(REFERENCE, report["candidate_records"])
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
