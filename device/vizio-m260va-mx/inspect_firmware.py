#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Find model, version and USB update references in an original Vizio image."""
import argparse
import hashlib
import json
import mmap
from pathlib import Path
import re
import stat
import struct

import lzhs
import stock
import tpv

INPUTS = stock.DEFAULT_INPUT.parent
UTV_MAGIC = b"BDC\tCDB\t" * 2
# Only this exact member of Vizio's 2.0.17MG521.zip has a known release label.
MG521_SHA256 = "1a8255fd6e9451d998ab965b416cfa7d67f92926ddb435ea66c16d9ff7008669"
TCL_FAMILY = "mt5365_sbtvd_tte_verf_out"

# Match only short identifiers. A memory backup may also contain personal
# strings such as a serial number. Keep those and general strings out of logs.
REFERENCE = re.compile(
    rb"(?<![a-z0-9_.-])(?:"
    rb"(?P<model>M[0-9]{3,4}VA(?:-MX|-W)?|715G[0-9]{4}(?:-[a-z0-9]{1,6}){0,3}|MT53[0-9]{2}[a-z]?)|"
    rb"(?P<version>v[0-9]{1,2}(?:\.[0-9]{1,4}){1,3})|"
    rb"(?P<filename>[a-z0-9_][a-z0-9_.-]{0,62}\.(?:utv|bin|img|pkg|upg|rom|fw)|updatelogic\.txt)"
    rb")(?![a-z0-9_.-])", re.IGNORECASE
)
# Wide FAT filenames can begin on either byte. Report the offset of the
# first printable byte without guessing which adjacent NUL belongs to it.
WIDE = re.compile(rb"[ -~](?:\x00[ -~]){3,}")


def tpv_loader(data):
    """Identify an embedded TPV boot area without trusting the file name."""
    trailer = data.find(b"TPV".ljust(16, b"\0") + b"#DH@FiRm".ljust(16, b"\0"))
    if trailer < 0:
        return None
    end = trailer + 128
    if end > len(data):
        raise ValueError("Truncated TPV loader trailer")
    family = data[trailer+32:trailer+64].split(b"\0", 1)[0]
    if not re.fullmatch(rb"[A-Z0-9_-]{1,32}", family):
        return None
    offset = data.rfind(b"X935", 0, trailer)
    if offset < 0 or offset + 64 + lzhs.HEADER.size > trailer:
        return None
    length, codec = struct.unpack_from("<II", data, offset + 4)
    start = offset + 64
    if codec != 2 or start + length > trailer:
        raise ValueError("Invalid embedded X935 header")
    # Known offsets within the boot area, independent of the USB envelope.
    # The AOC package starts the area at an unaligned offset in the file.
    bases = []
    for prefix in (stock.LOADER, 0x4000):
        base = offset - prefix
        if base < 0 or (end - base) % 4 or end - base > stock.NOR_SIZE:
            continue
        if stock.word_sum(data[base:end]) == 0xffffffff:
            bases.append(base)
    if not bases:
        raise ValueError("Embedded boot area checksum mismatch")
    if len(bases) != 1:
        raise ValueError("Ambiguous TPV boot area offset")
    # Some X935 sections contain extra data following the compressed member.
    packed = lzhs.HEADER.unpack_from(data, start)[1] + lzhs.HEADER.size
    if packed > length:
        raise ValueError("LZHS member extends beyond embedded X935 section")
    decoded = lzhs.decode(data[start:start+packed])
    if family + b"\0" not in decoded:
        raise ValueError("TPV loader and trailer disagree on product family")
    result = {"family": family.decode("ascii"), "boot_offset": bases[0], "offset": offset,
              "decoded_bytes": len(decoded), "checksums_verified": ["boot area", "loader LZHS"]}
    if family == b"VIZIO_VA":
        result["project"] = stock.identify_project(decoded)
    return result


def references(data):
    def matches(text, encoding, base, stride):
        for match in REFERENCE.finditer(text):
            yield {"kind": match.lastgroup, "value": match[0].decode("ascii"),
                   "offset": base + match.start() * stride, "encoding": encoding}

    yield from matches(data, "ascii", 0, 1)
    for run in WIDE.finditer(data):
        yield from matches(run[0][::2], "wide-ascii", run.start(), 2)


def inspect_firm(data):
    # Reject this foreign target by identity even if its package was renamed.
    # Its P935 section includes trailing data outside the LZHS member.
    if data.startswith(TCL_FAMILY.encode() + b"\0", 48):
        payload = data[stock.HEADER_BYTES:]
        if (len(payload) < lzhs.HEADER.size or len(payload) % 4 or
                struct.unpack_from("<4sIII", data) != (b"P935", len(payload), 2, 0x10000) or
                not data.startswith(b"mtk\0", 32) or not data.startswith(b"IDTV", 80)):
            raise ValueError("Invalid MT5365 P935 header")
        if stock.word_sum(payload) != struct.unpack_from("<I", data, 24)[0]:
            raise ValueError("MT5365 P935 firmware checksum mismatch")
        end = lzhs.HEADER.size + lzhs.HEADER.unpack_from(payload)[1]
        decoded = lzhs.decode(payload[:end])
        return {"format": "P935", "family": TCL_FAMILY, "decoded_bytes": len(decoded),
                "checksums_verified": ["P935 payload", "firmware LZHS"]}
    decoded = stock.decode_p935(data)
    if decoded[4:4+len(stock.WARM_ID)] == stock.WARM_ID:
        return {"format": "Diamond MT5387 warm P935", "decoded_bytes": len(decoded),
                "checksums_verified": ["P935 payload", "firmware LZHS"],
                "note": "ARM926 launcher. Stock USB authentication has not been verified."}
    decoded, models, version = stock.stock_identity(decoded)
    return {"format": "P935", "software_version": version, "models_in_firmware": models,
            "project": stock.identify_project(decoded), "decoded_bytes": len(decoded),
            "checksums_verified": ["P935 payload", "firmware LZHS"]}


def inspect_records(data, offset):
    result = tpv.inventory(data, offset)
    result.update({"format": "TPV component records", "envelope_bytes": offset,
                   "flashable": False, "note": "USB envelope and board compatibility unverified."
                   if offset else "Unwrapped records for offline comparison only."})
    if offset:
        result["envelope_sha256"] = hashlib.sha256(data[:offset]).hexdigest()
    for item in result["records"]:
        start = item["payload_offset"]
        end = start + item["payload_bytes"]
        if item["tag"] == "firm" and data[start:start+4] == b"P935":
            result["firm"] = inspect_firm(data[start:end])
        if item["tag"] != "load":
            continue
        loader = tpv_loader(data[start:end])
        if loader:
            loader["boot_offset"] += start
            loader["offset"] += start
            result["loader"] = loader
            if loader["family"] != "VIZIO_VA":
                result["note"] = "Incompatible product family. Expected VIZIO_VA."
    loader = result.get("loader", {})
    if loader.get("family") == "VIZIO_VA" and "firm" not in result and any(
            item["tag"] == "firm" for item in result["records"]):
        raise ValueError("Expected P935 firmware for VIZIO_VA")
    if loader and "firm" in result:
        project = result["firm"].get("project")
        if not project or loader.get("project") != project:
            raise ValueError("TPV loader and P935 project mismatch")
    if result.get("firm", {}).get("family") == TCL_FAMILY:
        result["note"] = "Incompatible MT5365 firmware. The Vizio VA uses MT5387. Do not install."
    elif result.get("envelope_sha256") == tpv.TCL_ENVELOPE_SHA256:
        result["note"] = "TCL 32M150 header on different firmware. Do not install."
    return result


def inspect_image(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("Use a local regular file, without symlinks or devices")
    if not info.st_size:
        raise ValueError("Empty firmware input")
    if info.st_size == stock.NOR_SIZE:
        with path.open("rb") as stream:
            stream.seek(stock.LOADER)
            if stream.read(4) == b"X935":
                report, _ = stock.parse_backup(path.read_bytes())
                return {"file": path.name, **report}
    found = {}
    with path.open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
        digest = hashlib.sha256(data).hexdigest()
        if data[:len(UTV_MAGIC)] == UTV_MAGIC:
            # Avoid treating incidental strings in the UTV payload as model IDs.
            if len(data) < 32:
                raise ValueError("Truncated BDC/CDB header")
            report = {"file": path.name, "bytes": len(data), "sha256": digest,
                      "format": "UpdateLogic UTV (BDC/CDB)", "flashable": False,
                      "va_maximum_file_bytes": stock.VA_USB_MAX_BYTES,
                      "note": "Incompatible with the M260VA-MX V2.19 TPV package format."}
            if digest == MG521_SHA256:
                report.update(release="2.0.17MG521", software_version="V2.0.17")
            if len(data) > stock.VA_USB_MAX_BYTES:
                report["note"] += " Exceeds the V2.19 loader's 64 MiB file limit."
            return report
        if data[:8] in (b"DMLX0001", b"DMTV0001"):
            if len(data) <= 128 or struct.unpack_from("<I", data, 28)[0] != len(data)-128:
                raise ValueError("Invalid Diamond TV package length")
            if hashlib.sha256(memoryview(data)[128:]).digest() != data[32:64]:
                raise ValueError("Diamond TV package payload hash mismatch")
            return {"file": path.name, "bytes": info.st_size, "sha256": digest,
                    "format": "Diamond TV CTW", "ram_only": data[:8] == b"DMLX0001",
                    "board": data[8:24].rstrip(b"\0").decode("ascii"),
                    "version": struct.unpack_from("<I", data, 24)[0], "flashable": False,
                    "note": "Requires a running Diamond loader. Stock Vizio cannot install this file."}
        if data[:4] == b"P935":
            firm = inspect_firm(data[:])
            return {"file": path.name, "bytes": info.st_size, "sha256": digest,
                    **firm, "flashable": False,
                    "note": "Incompatible MT5365 firmware." if firm.get("family") == TCL_FAMILY
                    else "Standalone component without a USB envelope."}
        for offset in (0, tpv.ENVELOPE_BYTES):
            if data[offset:offset+4] in (b"cfig", b"load", b"firm", b"pqda"):
                return {"file": path.name, "bytes": info.st_size, "sha256": digest,
                        **inspect_records(data, offset)}
        loader = tpv_loader(data)
        if loader:
            wrong_family = loader["family"] != "VIZIO_VA"
            return {"file": path.name, "bytes": info.st_size, "sha256": digest,
                    "format": "Embedded TPV X935", "loader": loader, "flashable": False,
                    "note": ("Incompatible product family. Expected VIZIO_VA." if wrong_family else
                             "VIZIO_VA loader found. USB package and panel compatibility unverified.")}
        for item in references(data):
            found.setdefault((item["value"], item["encoding"]), item)
    return {"file": path.name, "bytes": info.st_size, "sha256": digest,
            "references": sorted(found.values(), key=lambda item: item["offset"]),
            "flashable": False,
            "note": "String references alone cannot establish the update format or board compatibility."}


def default_images(folder):
    extensions = {".bin", ".utv", ".img", ".rom", ".pkg", ".upg", ".fw", ".ctw"}
    return sorted(path for root in (folder, folder / "reference") if not root.is_symlink()
                  for path in root.glob("*") if path.suffix.lower() in extensions)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="*", type=Path, help="Local, unpacked stock firmware or memory backup")
    args = parser.parse_args()
    files = args.files or default_images(INPUTS)
    if not files:
        parser.error(f"Place an original image in {INPUTS} or specify a file")
    try:
        print(json.dumps([inspect_image(path) for path in files], indent=2))
    except (OSError, ValueError) as error:
        parser.exit(1, f"Firmware inspection failed: {error}\n")
