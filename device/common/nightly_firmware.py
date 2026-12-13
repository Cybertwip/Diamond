#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Verify a nightly package, or create a ZIP for a supported flash profile."""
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


def verify_package(board: str, package: Path, architecture: int = 32) -> set[str]:
    build.validate_board_architecture(board, architecture)
    splash, loader, kind = IMAGES[board]
    require = release_package.require
    require(package.is_dir() and not package.is_symlink(), "package is not a regular directory")
    build.verify_checksums(package)
    manifest = release_package.json_file(package / "release.json")
    shared_name = release_package.SHARED_APPS
    apps = manifest.get("images", {}).get("apps", {})
    name = shared_name if apps.get("filename") == shared_name else "diamond-apps.img"
    shared = name == shared_name and not (package / name).exists()
    roles = {"diamond": "boot.img", "apps": name, "splash": splash}
    allowed = set(roles.values()) | {loader, "release.json", "firmware-version.txt", "SHA256SUMS"}
    if (package / "ctw-version.txt").is_file():
        allowed.add("ctw-version.txt")
        if (package / "update.ctw").is_file():
            allowed.add("update.ctw")
    local = allowed - {name} if shared else allowed
    require({p.name for p in package.iterdir()} == local,
            "nightly package is incomplete or contains files outside the raw flash set")
    for filename in sorted(local):
        release_package.file_record(package, filename)
    require(manifest.get("schema") == release_package.SCHEMA and manifest.get("board") == board
            and manifest.get("architecture") == architecture
            and manifest.get("kernel_arch") == build.kernel_architecture(architecture)
            and manifest.get("kernel_only") is False, "nightly package board/architecture does not match")
    images = manifest.get("images")
    require(isinstance(images, dict) and set(images) == roles.keys(),
            "nightly manifest must describe all three flash images")
    bindings = [(images[role], filename, None) for role, filename in roles.items()]
    bindings.append((manifest.get("loader"), loader, kind))
    for record, filename, required_kind in bindings:
        parent = package
        if shared and filename == shared_name:
            parent = release_package.apps_path(package, board, manifest["kernel_arch"]).parent
        actual = release_package.file_record(parent, filename)
        require(isinstance(record, dict) and all(record.get(k) == v for k, v in actual.items())
                and (required_kind is None or record.get("kind") == required_kind),
                f"{filename} does not match its release manifest")

    return allowed


def bundle(board: str, package: Path, output: Path) -> None:
    require = release_package.require
    require(output.suffix == ".zip" and not output.resolve().is_relative_to(package.resolve()),
            "write the ZIP outside its flash package")
    allowed = verify_package(board, package)
    output.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix="nightly-", suffix=".zip", dir=output.parent)
    os.close(fd)
    temporary = Path(name)
    try:
        # Store images once in a conventional ZIP, not inside another artifact ZIP.
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=1) as archive:
            name = release_package.SHARED_APPS
            shared = name in allowed and not (package / name).exists()
            for filename in sorted(allowed):
                if shared and filename == name:
                    archive.write(package.parent / name, name)
                elif shared and filename == "SHA256SUMS":
                    digest = release_package.json_file(package / "release.json")["images"]["apps"]["sha256"]
                    archive.writestr(filename, (package / filename).read_text() + f"{digest}  {name}\n")
                else:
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
    parser.add_argument("output", nargs="?", type=Path)
    parser.add_argument("--architecture", type=int, choices=(32, 64), default=32)
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args(argv)
    if args.verify_only == (args.output is not None):
        parser.error("provide an output ZIP or --verify-only, not both")
    if args.architecture == 64 and not args.verify_only:
        parser.error("experimental ARM64 packages can be verified, not exported as flash ZIPs")
    try:
        if args.verify_only:
            verify_package(args.board, args.package, args.architecture)
        else:
            bundle(args.board, args.package, args.output)
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        print(f"Nightly firmware: {exc}", file=sys.stderr)
        return 1
    if args.verify_only:
        print(f"Verified {args.board} ARM{args.architecture} firmware package.")
    else:
        print(f"Firmware ZIP ready: {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
