#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Cross-check the VA components with a separate OpenLGTV epk2extract build."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import stock
import tpv

STAGE = stock.ROOT / "build/stage/armv5te/vizio-m260va-mx/warm"
REPORT = stock.REPORT.parent / "warm"
AOC_REFERENCE = "efbb0ddb0195387fa1d8350c2895934c0e820a4efb27cd926c214c848eebea38"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def extract(tool, work, name, data):
    folder = work / name
    folder.mkdir()
    # Some upstream handlers write next to the input regardless of -c.
    (folder / name).write_bytes(data)
    run = subprocess.run([tool, "-c", "-n", name], cwd=folder, timeout=90, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT)
    if run.returncode or b"Checksum mismatch" in run.stdout:
        raise ValueError(f"epk2extract failed to decode {name} cleanly")
    return folder


def check(tool, work):
    backup = stock.DEFAULT_INPUT.read_bytes()
    info, firmware = stock.parse_backup(backup)
    fit = json.loads((REPORT / "report.json").read_text())
    stream = (STAGE / "diamond.tpv-records").read_bytes()
    if fit["source_sha256"] != info["sha256"] or fit["record_sha256"] != sha(stream):
        raise ValueError("Run make vizio-fit for the current backup and launcher")
    record, = tpv.records(stream)
    if record.tag != b"firm":
        raise ValueError("Expected only the Diamond firmware component")
    start = stock.LOADER + 64
    size = int.from_bytes(backup[stock.LOADER+4:stock.LOADER+8], "little")
    diamond = record.payload()
    items = {}
    for name, packed, output, expected in (
            ("loader.lzhs", backup[start:start+size], "loader.lzhs.unlzhs", stock.decode_loader(backup)),
            ("stock.p935", firmware, "firm.unlzhs", stock.decode_p935(firmware)),
            ("diamond.p935", diamond, "firm.unlzhs", stock.decode_p935(diamond))):
        folder = extract(tool, work, name, packed)
        data = (folder / output).read_bytes()
        if data != expected or (name == "diamond.p935" and sha(data) != fit["program_sha256"]):
            raise ValueError(f"epk2extract output differs for {name}")
        items[name] = {"packed_bytes": len(packed), "packed_sha256": sha(packed),
                       "bytes": len(data), "sha256": sha(data)}
        print(f"{name} matches all {len(data)} decoded bytes")

    result = {"tool_sha256": sha(tool.read_bytes()), "components": items, "flashable": False,
              "note": "Extraction only. No stock USB package has been authenticated."}
    if stock.REFERENCE.is_file() and not stock.REFERENCE.is_symlink():
        reference = stock.REFERENCE.read_bytes()
        if sha(reference) == AOC_REFERENCE:
            folder = extract(tool, work, stock.REFERENCE.name, reference) / stock.REFERENCE.stem
            # Only hash the original AOC envelope here. It never enters a Diamond record.
            rebuilt = hashlib.sha256(reference[:tpv.ENVELOPE_BYTES])
            tags = []
            for item in tpv.records(reference, tpv.ENVELOPE_BYTES):
                tag = item.tag.decode("ascii")
                extracted = (folder / f"{tag}.pak").read_bytes()
                if extracted != item.body:
                    raise ValueError(f"Reference component mismatch for {tag}")
                rebuilt.update(tpv.Record(item.tag, extracted, item.flags).encode())
                tags.append(tag)
            if rebuilt.hexdigest() != AOC_REFERENCE:
                raise ValueError("Repacked reference differs from the original AOC package")
            result["aoc_reference_records"] = tags
            result["aoc_round_trip_sha256"] = rebuilt.hexdigest()
            print(f"Repacked {len(tags)} extracted AOC records, original SHA-256 matched.")
    return result


def main():
    tool = shutil.which(os.environ.get("EPK2EXTRACT", "epk2extract"))
    if not tool:
        raise ValueError("Set EPK2EXTRACT to a local epk2extract executable")
    with tempfile.TemporaryDirectory(dir=STAGE) as tmp:
        work = Path(tmp)
        report = check(Path(tool).resolve(), work)
        path = work / "epk2extract.json"
        path.write_text(json.dumps(report, indent=2) + "\n")
        os.replace(path, REPORT / path.name)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        sys.exit(f"Vizio extraction check failed: {error}")
