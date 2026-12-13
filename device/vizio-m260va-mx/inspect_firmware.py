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

import stock

ROOT = Path(__file__).resolve().parents[2]
INPUTS = ROOT / "firmware/vizio-m260va-mx"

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


def references(data):
    def matches(text, encoding, base, stride):
        for match in REFERENCE.finditer(text):
            yield {"kind": match.lastgroup, "value": match[0].decode("ascii"),
                   "offset": base + match.start() * stride, "encoding": encoding}

    yield from matches(data, "ascii", 0, 1)
    for run in WIDE.finditer(data):
        yield from matches(run[0][::2], "wide-ascii", run.start(), 2)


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
        for item in references(data):
            found.setdefault((item["value"], item["encoding"]), item)
    return {"file": path.name, "bytes": info.st_size, "sha256": digest,
            "references": sorted(found.values(), key=lambda item: item["offset"]),
            "flashable": False,
            "note": "String references alone cannot establish the update format or board compatibility."}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="*", type=Path, help="Local, unpacked stock firmware or memory backup")
    args = parser.parse_args()
    files = args.files or sorted(p for p in INPUTS.glob("*") if p.suffix.lower() in
                                 (".bin", ".utv", ".img", ".rom", ".pkg", ".upg", ".fw"))
    if not files:
        parser.error(f"Place an original image in {INPUTS} or specify a file")
    try:
        print(json.dumps([inspect_image(path) for path in files], indent=2))
    except (OSError, ValueError) as error:
        parser.exit(1, f"Firmware inspection failed: {error}\n")
