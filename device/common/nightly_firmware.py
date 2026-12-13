#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Create a verified ZIP of one board's raw firmware and its flash metadata."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import sys
import tempfile
import zipfile

import build
import release_package

IMAGES = {
    "alcatel-pixi7": ("splash.img", "prog_firehose.mbn", "firehose"),
    "j36-ultra": ("diamond-lk.img", "MVIIFlash.bin", "mvii-feed"),
}


def bundle(board: str, package: Path, output: Path) -> None:
    splash, loader, kind = IMAGES[board]
    roles = {"diamond": "boot.img", "apps": "diamond-apps.img", "splash": splash}
    allowed = set(roles.values()) | {loader, "release.json", "firmware-version.txt", "SHA256SUMS"}
    require = release_package.require
    require(package.is_dir() and not package.is_symlink(), "package is not a regular directory")
    require(output.suffix == ".zip" and not output.resolve().is_relative_to(package.resolve()),
            "write the ZIP outside its flash package")
    require({p.name for p in package.iterdir()} == allowed,
            "nightly package is incomplete or contains files outside the raw flash set")
    for name in sorted(allowed):
        release_package.file_record(package, name)
    build.verify_checksums(package)
    manifest = release_package.json_file(package / "release.json")
    require(manifest.get("schema") == release_package.SCHEMA and manifest.get("board") == board
            and manifest.get("architecture") == 32 and manifest.get("kernel_arch") == "arm"
            and manifest.get("kernel_only") is False, "nightly package board/architecture does not match")
    images = manifest.get("images")
    require(isinstance(images, dict) and set(images) == roles.keys(),
            "nightly manifest must describe all three flash images")
    bindings = [(images[role], filename, None) for role, filename in roles.items()]
    bindings.append((manifest.get("loader"), loader, kind))
    for record, filename, required_kind in bindings:
        actual = release_package.file_record(package, filename)
        require(isinstance(record, dict) and all(record.get(k) == v for k, v in actual.items())
                and (required_kind is None or record.get("kind") == required_kind),
                f"{filename} does not match its release manifest")

    output.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix="nightly-", suffix=".zip", dir=output.parent)
    os.close(fd)
    temporary = Path(name)
    try:
        # Store images once in a conventional ZIP, not inside another artifact ZIP.
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=1) as archive:
            for filename in sorted(allowed):
                archive.write(package / filename, filename)
        with zipfile.ZipFile(temporary) as archive:
            require(archive.testzip() is None and set(archive.namelist()) == allowed,
                    "completed firmware ZIP verification failed")
        os.replace(temporary, output)
    finally:
        temporary.unlink(missing_ok=True)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("board", choices=IMAGES)
    parser.add_argument("package", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args(argv)
    try:
        bundle(args.board, args.package, args.output)
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        print(f"Nightly firmware: {exc}", file=sys.stderr)
        return 1
    print(f"Firmware ZIP ready: {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
