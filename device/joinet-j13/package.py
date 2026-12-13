#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Publish one checked J13 file set, never a raw NAND image."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import struct
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
if ROOT.name == "support":
    ROOT = Path(os.environ.get("DIAMOND_FLASH_ROOT", Path.cwd()))
sys.path[:0] = [str(HERE.parent / "common"), str(HERE.parent / "alcatel-9006w")]
import apps_verity
import release_package

BOARD = json.loads((HERE / "device.json").read_text())
BOOT = runpy.run_path(str(HERE / "build-boot.py"))
PACKAGE = ROOT / "build/package/arm/joinet-j13"
FILES = {
    "diamond": ("boot.img", "/misc/boot.img"),
    "apps": ("diamond-apps.img", "/data/diamond/diamond-apps.img"),
    "splash": ("splash.img", "/misc/boot_pic.bin"),
}
WIDTH, HEIGHT = BOARD["display"]["native_landscape"]
PIXEL_BYTES = WIDTH * HEIGHT * 4
SPLASH_BYTES = (32 + PIXEL_BYTES + 511) & ~511


def checksum(data):
    # The first word in the captured boot_pic.bin equals the sum of every
    # subsequent little-endian word, including the header and sector padding.
    return sum(word for word, in struct.iter_unpack("<I", memoryview(data)[4:])) & 0xffffffff


def check_splash(data):
    if len(data) != SPLASH_BYTES:
        raise ValueError("unexpected J13 splash length")
    total, *fields = struct.unpack_from("<8I", data)
    if (fields != [WIDTH, HEIGHT, 4, SPLASH_BYTES, 0, 0, 0] or total != checksum(data)
            or any(data[32 + PIXEL_BYTES:]) or data[35:32 + PIXEL_BYTES:4] != b"\xff" * (WIDTH * HEIGHT)):
        raise ValueError("invalid J13 splash header, pixels or checksum")


def make_splash():
    from PIL import Image
    artwork = HERE.parent / "common/splash/alcatel-landscape.png"
    with Image.open(artwork) as image:
        if image.size != (WIDTH, HEIGHT) or image.mode != "RGB":
            raise ValueError("expected the shared 1024x600 landscape RGB splash")
        # The J13 bootloader scans boot_pic.bin in native panel order.
        # Match the dashboard's initial landscape side before sensors start.
        # The bootloader expects RGBA. The act_fb channel swap only applies
        # after Linux takes over the display.
        pixels = image.transpose(Image.Transpose.ROTATE_180).convert("RGBA").tobytes()
    data = bytearray(SPLASH_BYTES)
    struct.pack_into("<8I", data, 0, 0, WIDTH, HEIGHT, 4, SPLASH_BYTES, 0, 0, 0)
    data[32:32 + PIXEL_BYTES] = pixels
    struct.pack_into("<I", data, 0, checksum(data))
    check_splash(data)
    return data


def apps_pin(ramdisk):
    """Read the binding from the boot image itself, including on the flash host."""
    pos = 0
    pin = None
    while ramdisk[pos:pos + 6] == b"070701":
        size = int(ramdisk[pos + 54:pos + 62], 16)
        length = int(ramdisk[pos + 94:pos + 102], 16)
        name = ramdisk[pos + 110:pos + 110 + length]
        start = (pos + 110 + length + 3) & ~3
        if not name.endswith(b"\0") or start + size > len(ramdisk):
            break
        if name == b"TRAILER!!!\0":
            if size == 0 and not any(ramdisk[start:]):
                return pin
            break
        if name == b"etc/j13-apps\0":
            if pin is not None:
                raise ValueError("duplicate J13 apps binding")
            pin = ramdisk[start:start + size]
        pos = (start + size + 3) & ~3
    raise ValueError("invalid J13 ramdisk directory")


def apps_data_blocks(stream, size):
    """Check the ext4 prefix used by Linux 3.4 and the shared image envelope."""
    stream.seek(1024)
    sb = stream.read(1024)
    if (len(sb) != 1024 or sb[56:58] != b"\x53\xef" or sb[120:136].rstrip(b"\0") != b"DIAMOND_APPS"
            or struct.unpack_from("<I", sb, 24)[0] != 2
            or struct.unpack_from("<I", sb, 96)[0] & ~0x42):
        raise ValueError("unexpected J13 apps filesystem")
    blocks = struct.unpack_from("<I", sb, 4)[0]
    if size > apps_verity.MAX_BYTES or size != apps_verity.image_bytes(blocks):
        raise ValueError("unexpected J13 sealed apps image size")
    end = apps_verity.tree_end_bytes(blocks)
    stream.seek(end)
    if stream.read(size - end) != bytes(size - end):
        raise ValueError("invalid J13 apps alignment padding")
    return blocks


def check_apps_receipt(path, image, blocks, receipt):
    """Authenticate the shared tree before publishing the J13 full-file pin."""
    if (receipt.get("board") != BOARD["id"] or receipt.get("architecture") != "arm"
            or receipt.get("kernel_sha256") != BOARD["boot"]["stock_kernel_sha256"]
            or receipt.get("e2fsck") != "passed" or receipt.get("image_sha256") != image["sha256"]
            or not isinstance(receipt.get("release_id"), str)
            or not re.fullmatch(r"[0-9a-f]{64}", receipt["release_id"])):
        raise ValueError("J13 apps receipt mismatch")
    fields = receipt.get("verity")
    if (not isinstance(fields, dict) or set(fields) != apps_verity.KEYS
            or not all(isinstance(v, str) for v in fields.values())
            or fields["verity_data_blocks"] != str(blocks)):
        raise ValueError("J13 apps verity configuration mismatch")
    apps_verity.verify(path, {**fields, "num_sectors": str(image["size_bytes"] // 512)})


def image_path(directory, filename):
    if filename == release_package.SHARED_APPS:
        return release_package.apps_path(directory, BOARD["id"], "arm")
    return directory / filename


def record(directory, name, shared_apps=None):
    filename, target = FILES[name]
    path = directory / filename
    if name == "apps" and shared_apps is not None:
        filename, path = release_package.SHARED_APPS, shared_apps
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"expected a regular J13 {filename}")
    return dict(filename=filename, target_path=target, size_bytes=path.stat().st_size,
                sha256=release_package.sha256(path))


def describe(directory, with_apps, *, apps_receipt=None, shared_apps=None):
    names = ("diamond", "splash", "apps") if with_apps else ("diamond", "splash")
    images = {name: record(directory, name, shared_apps) for name in names}
    profile = BOARD["boot"]
    if images["diamond"]["size_bytes"] > 32 * 1024 * 1024 or images["splash"]["size_bytes"] != SPLASH_BYTES:
        raise ValueError("unexpected J13 image sizes")
    _, kernel, ramdisk = BOOT["unpack"]((directory / "boot.img").read_bytes())
    if (BOOT["digest"](kernel) != profile["stock_kernel_sha256"]
            or len(ramdisk) > profile["stock_ramdisk_limit_bytes"]):
        raise ValueError("unexpected kernel or oversized J13 ramdisk")
    check_splash((directory / "splash.img").read_bytes())
    pin = apps_pin(ramdisk)
    if with_apps:
        image = images["apps"]
        if pin != f"{image['sha256']}\n{image['size_bytes']}\n".encode():
            raise ValueError("boot.img does not pin this J13 apps image")
        path = shared_apps if shared_apps is not None else directory / image["filename"]
        with path.open("rb") as stream:
            blocks = apps_data_blocks(stream, image["size_bytes"])
        if apps_receipt is not None:
            check_apps_receipt(path, image, blocks, apps_receipt)
    elif pin is not None:
        raise ValueError("missing pinned J13 apps image")
    release_id = hashlib.sha256(json.dumps(images, sort_keys=True).encode()).hexdigest()
    return dict(schema="diamond.j13.release.v1", board=BOARD["id"], architecture="arm",
                release_id=release_id, images=images, kernel_sha256=profile["stock_kernel_sha256"],
                stock_boot_sha256=profile["stock_boot_sha256"], stock_splash_sha256=profile["stock_splash_sha256"],
                storage="nand", transport="stock-recovery-adb", flash_enabled=True,
                adfu_install_supported=False, hardware_tested=False)


def verify(directory):
    if directory.is_symlink() or not directory.is_dir():
        raise ValueError(f"missing J13 package at {directory}. Run make joinet-j13 -j16")
    release_package.verify_checksums(directory, required=("release.json", "firmware-version.txt", "boot.img", "splash.img"))
    release = release_package.json_file(directory / "release.json")
    shared = None
    images = release.get("images")
    if not isinstance(images, dict) or not isinstance(images.get("apps", {}), dict):
        raise ValueError("invalid J13 release images")
    local = (directory / FILES["apps"][0]).exists()
    if images.get("apps", {}).get("filename") == release_package.SHARED_APPS:
        if local:
            raise ValueError("ambiguous local and shared J13 apps")
        shared = image_path(directory, release_package.SHARED_APPS)
    if release != describe(directory, local or shared is not None, shared_apps=shared):
        raise ValueError("J13 release does not match this board and its images")
    return release


def publish(report, output, apps, stock=None):
    if output.resolve() != PACKAGE or output.is_symlink():
        raise ValueError("publish only to the J13 ARM package directory")
    meta = json.loads((report / "boot.img.json").read_text())
    with tempfile.TemporaryDirectory(prefix="j13-package-", dir=report) as tmp:
        directory = Path(tmp)
        shutil.copyfile(report / "boot.img", directory / "boot.img")
        (directory / "splash.img").write_bytes(make_splash())
        receipt = None
        if apps:
            receipt = json.loads((apps.parent / "apps-image.json").read_text())
            if not isinstance(receipt, dict):
                raise ValueError("invalid J13 apps receipt")
        release = describe(directory, apps is not None, apps_receipt=receipt, shared_apps=apps)
        if release["images"]["diamond"]["sha256"] != meta["sha256"]:
            raise ValueError("J13 boot receipt mismatch")
        if apps:
            if stock is not None:
                fallback = stock / "misc/boot.img"
                if release_package.sha256(fallback) != BOARD["boot"]["stock_boot_sha256"]:
                    raise ValueError("J13 recovery fallback does not match the factory boot")
                shutil.copyfile(fallback, directory / "stock-boot.img")
                shutil.copyfile(report / "ctw-version.txt", directory / "ctw-version.txt")
            for name in ("apps-image.json", "application-runtime.json"):
                shutil.copyfile(apps.parent / name, report / name)
        (directory / "release.json").write_text(json.dumps(release, indent=2, sort_keys=True) + "\n")
        (directory / "firmware-version.txt").write_text(
            "Diamond joinet-j13 arm " + BOARD["stock_build"]["kernel_release"] + "\n")
        release_package.write_checksums(directory)
        release_package.publish_pair(directory, None, output, None, report, release_package.verify_checksums,
                                     shared_image=apps)
    return release


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--apps", type=Path)
    parser.add_argument("--stock", type=Path)
    args = parser.parse_args()
    try:
        publish(args.report, args.output, args.apps, args.stock)
    except (OSError, ValueError, ImportError, KeyError) as exc:
        sys.exit(f"J13 publication failed: {exc}")
