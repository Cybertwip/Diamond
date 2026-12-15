#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Export or restore only the hash-pinned J13 boot inputs for local and CI builds."""
import argparse
import hashlib
import json
from pathlib import Path
import tempfile
import zipfile

HERE = Path(__file__).resolve().parent


def inputs():
    profile = json.loads((HERE / "kernel/stock.json").read_text())
    board = json.loads((HERE / "device.json").read_text())
    yield "misc/boot.img", board["boot"]["stock_boot_sha256"]
    for group, directory in (("modules", "misc/modules"), ("usb", "misc/modules"), ("apps_storage", "lib/modules")):
        for item in profile[group]:
            yield directory + "/" + item["file"], item["sha256"]
    yield from profile["resources"].items()
    for line in (HERE / "kernel/pvr.sha256").read_text().splitlines():
        digest, name = line.split()
        yield name, digest


def checked(name, data, expected):
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError(f"J13 input differs from the pinned stock capture: {name}")
    return data


def export(stock, archive):
    with zipfile.ZipFile(archive, "x") as output:
        for name, expected in sorted(inputs()):
            data = checked(name, (stock / name).read_bytes(), expected)
            output.writestr(zipfile.ZipInfo(name), data, compress_type=zipfile.ZIP_DEFLATED)
    print(hashlib.sha256(archive.read_bytes()).hexdigest(), archive)


def restore(archive, stock):
    # Only write paths from the checked-in profile, never archive-provided paths.
    files = dict(inputs())
    with zipfile.ZipFile(archive) as source:
        if sorted(source.namelist()) != sorted(files):
            raise ValueError("Expected exactly the pinned J13 boot files")
        # A previous bundled extraction may predate USB and display modules.
        # Check every input before adding any missing files to it.
        reuse = stock.exists()
        missing = []
        stock.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=stock.parent) as tmp:
            staged = Path(tmp) / "stock"
            for name, expected in files.items():
                if source.getinfo(name).file_size > 32 * 1024 * 1024:
                    raise ValueError(f"Oversized J13 input: {name}")
                data = checked(name, source.read(name), expected)
                if reuse:
                    path = stock / name
                    if any(p.is_symlink() for p in (path, *path.parents) if p.is_relative_to(stock)):
                        raise ValueError(f"Symlink in existing J13 inputs: {path}")
                    if not path.exists():
                        missing.append((path, data))
                        continue
                    if path.stat().st_size != len(data) or path.read_bytes() != data:
                        raise ValueError(f"Existing J13 input differs from the verified archive: {path}")
                    continue
                path = staged / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
            if not reuse:
                staged.rename(stock)
            for path,data in missing:
                path.parent.mkdir(parents=True,exist_ok=True)
                with path.open('xb') as output:
                    output.write(data)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("export", "restore"))
    parser.add_argument("archive", type=Path)
    parser.add_argument("--stock", type=Path, required=True)
    args = parser.parse_args()
    if args.operation == "export":
        export(args.stock, args.archive)
    else:
        restore(args.archive, args.stock)
