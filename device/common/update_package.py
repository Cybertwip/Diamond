#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Bind CTW versions to installed images, then sign only on the publishing host."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import struct
import tempfile
import time

import ctw_components
import release_package
import split_ctw as ctw

TAG = struct.Struct("<8sBQ")
VERSION_FILE = "ctw-version.txt"


def build_version():
    version = int(os.environ.get("DIAMOND_CTW_VERSION") or time.time_ns())
    if not 0 < version < 1 << 64:
        raise ValueError("Expected a positive 64-bit Diamond build version")
    return version


def stamp_apps(image, arch):
    """Use ext4's reserved boot area before sealing the image."""
    version = build_version()
    with image.open("r+b") as stream:
        if stream.read(1024) != bytes(1024):
            raise ValueError("Unexpected content in the apps boot area")
        stream.seek(0)
        stream.write(TAG.pack(b"DMAPP003", arch, version))
    return version


def apps_version(image, arch):
    with image.open("rb") as stream:
        magic, bits, version = TAG.unpack(stream.read(TAG.size))
    if magic != b"DMAPP003" or arch != bits or not version:
        raise ValueError("Apps image has no matching CTW version")
    return version


def signing_enabled():
    if ctw.signing_key().is_file():
        return True
    if os.environ.get("DIAMOND_UPDATE_KEY") or os.environ.get("J36_UPDATE_KEY"):
        raise ValueError("Configured update signing key is unavailable")
    print("No signing key on this host. Publishing raw firmware only.", flush=True)
    return False


def sign_apps(image, arch):
    version = apps_version(image, arch)
    checksum = release_package.apps_checksum_path(image)
    index = ctw.publish_apps(image, image.parent / "update", arch, version)
    # Prefer the signed index only after its atomic publication succeeds.
    checksum.unlink(missing_ok=True)
    print(f"Signed ARM{arch} apps update {version}", flush=True)
    contents = image.parent / "update" / ctw.CONTENTS_FILE
    if contents.is_file():
        print(f"Apps and components: {contents}", flush=True)


def sign_boot(directory, arch, board):
    version = int((directory / VERSION_FILE).read_text())
    ctw.publish_boot(directory / "boot.img", directory / "update.ctw", arch, board, version)
    print(f"Signed {board} ARM{arch} boot update {version}", flush=True)


def _pack_app(folder, arch, version, output, public_key):
    """Keep every distinct signed component block, including all-zero blocks."""
    meta = ctw_components.validate_previous(folder, public_key, arch, version)
    header = ctw.PART.pack(ctw.PART_MAGIC, arch, version)
    with ctw._stage(output) as stage:
        path = stage / "release"
        with path.open("xb") as target:
            target.write(meta.signed)
            seen = set()
            for i, digest in enumerate(meta.hashes):
                if digest in seen:
                    continue
                seen.add(digest)
                part = folder / (digest.hex() + ".ctw")
                ctw._require_regular(part)
                size = min(ctw.BLOCK, meta.size - i * ctw.BLOCK)
                if target.tell() + len(header) + size >= 2 << 30:
                    raise ValueError("CTW pack exceeds the GitHub release asset limit")
                with part.open("rb") as stream:
                    if stream.read(len(header)) != header:
                        raise ValueError("Changed CTW component header")
                    block = stream.read(size + 1)
                if len(block) != size or hashlib.sha256(block).digest() != digest:
                    raise ValueError("Changed CTW component block")
                target.write(header)
                target.write(block)
        os.replace(path, output)


def pack(directory, arch, component, output, public_key=ctw.PUBLIC_KEY):
    """Store the signed index and distinct parts in first-use order for HTTP ranges."""
    single = component.startswith("app-")
    apps = component == "apps" or single
    if not apps and component not in ctw.BOARDS:
        raise ValueError("Expected apps, app-<slug> or a supported board")
    index = ctw.full_directory(directory / "update") / "apps.ctw" if apps else directory / "update.ctw"
    meta = ctw._read(index, public_key, ctw.APPS if apps else ctw.BOOT,
                     0 if apps else ctw.BOARDS[component])
    if meta.arch != arch:
        raise ValueError("Wrong update architecture")
    if single:
        slug = component.removeprefix("app-")
        if (index.parent.name != "full" or not ctw_components.SLUG.fullmatch(slug)
                or slug == "full" or len(slug) > 63):
            raise ValueError("Invalid CTW component or missing full update")
        return _pack_app(directory / "update" / slug, arch, meta.version, output, public_key)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as stage:
        path = Path(stage) / "release"
        digest = hashlib.sha256()
        seen = set()
        with path.open("xb") as target, index.open("rb") as boot:
            target.write(meta.signed)
            boot.seek(len(meta.signed))
            for i, expected in enumerate(meta.hashes):
                size = min(ctw.BLOCK, meta.size - i * ctw.BLOCK)
                if not apps:
                    block = boot.read(size)
                    target.write(block)
                elif ctw._zero(expected, size):
                    block = bytes(size)
                else:
                    part = index.parent / (expected.hex() + ".ctw")
                    ctw._require_regular(part)
                    if part.stat().st_size != ctw.PART.size + size:
                        raise ValueError("Invalid CTW part size")
                    data = part.read_bytes()
                    magic, bits, version = ctw.PART.unpack_from(data)
                    if magic != ctw.PART_MAGIC or bits != arch or not 0 < version <= meta.version:
                        raise ValueError("Invalid CTW part header")
                    block = data[ctw.PART.size:]
                    if expected not in seen:
                        target.write(data)
                        seen.add(expected)
                if hashlib.sha256(block).digest() != expected:
                    raise ValueError("Damaged CTW block")
                digest.update(block)
            if digest.digest() != meta.signed[32:64]:
                raise ValueError("Damaged CTW image")
            if component == "joinet-j13":
                stock = directory / "stock-boot.img"
                ctw._require_regular(stock)
                settings = Path(__file__).resolve().parents[1] / "joinet-j13/device.json"
                if release_package.sha256(stock) != json.loads(settings.read_text())["boot"]["stock_boot_sha256"]:
                    raise ValueError("Wrong J13 fallback image")
                target.write(stock.read_bytes())
            if target.tell() >= 2 << 30:
                raise ValueError("CTW pack exceeds the GitHub release asset limit")
        os.replace(path, output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    for action in ("apps", "boot", "pack"):
        group = sub.add_parser(action)
        group.add_argument("directory", type=Path)
        group.add_argument("arch", type=int, choices=(32, 64))
        if action == "boot":
            group.add_argument("component", choices=list(ctw.BOARDS))
        if action == "pack":
            group.add_argument("component", help="apps, app-<slug> or a supported board")
            group.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.action == "pack":
        return pack(args.directory, args.arch, args.component, args.output)
    release_package.verify_checksums(args.directory)
    if args.action == "apps":
        sign_apps(args.directory / "apps.img", args.arch)
    else:
        sign_boot(args.directory, args.arch, args.component)
    release_package.write_checksums(args.directory)


if __name__ == "__main__":
    main()
