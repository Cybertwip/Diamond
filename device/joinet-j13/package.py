#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Publish one checked J13 file set, never a raw NAND image."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import runpy
import shutil
import struct
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE.parent / "common"))
import build as pipeline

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


def record(directory, name):
    filename, target = FILES[name]
    path = directory / filename
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"expected a regular J13 {filename}")
    return dict(filename=filename, target_path=target, size_bytes=path.stat().st_size,
                sha256=pipeline.sha256(path))


def describe(directory, with_apps):
    names = ("diamond", "splash", "apps") if with_apps else ("diamond", "splash")
    images = {name: record(directory, name) for name in names}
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
        with (directory / image["filename"]).open("rb") as stream:
            stream.seek(1024)
            sb = stream.read(1024)
        if (sb[56:58] != b"\x53\xef" or sb[120:136].rstrip(b"\0") != b"DIAMOND_APPS"
                or struct.unpack_from("<I", sb, 4)[0] * 4096 != image["size_bytes"]
                or struct.unpack_from("<I", sb, 24)[0] != 2
                or struct.unpack_from("<I", sb, 96)[0] & ~0x42):
            raise ValueError("unexpected J13 apps filesystem")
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
    pipeline.verify_checksums(directory, required=("release.json", "firmware-version.txt", "boot.img", "splash.img"))
    release = json.loads((directory / "release.json").read_text())
    if release != describe(directory, (directory / "diamond-apps.img").exists()):
        raise ValueError("J13 release does not match this board and its images")
    return release


def publish(report, output, apps):
    if output.resolve() != PACKAGE or output.is_symlink():
        raise ValueError("publish only to the J13 ARM package directory")
    meta = json.loads((report / "boot.img.json").read_text())
    with tempfile.TemporaryDirectory(prefix="j13-package-", dir=report) as tmp:
        directory = Path(tmp)
        shutil.copyfile(report / "boot.img", directory / "boot.img")
        (directory / "splash.img").write_bytes(make_splash())
        if apps:
            shutil.copyfile(apps, directory / "diamond-apps.img")
        release = describe(directory, apps is not None)
        if release["images"]["diamond"]["sha256"] != meta["sha256"]:
            raise ValueError("J13 boot receipt mismatch")
        if apps:
            receipt = json.loads((apps.parent / "apps-image.json").read_text())
            if (receipt["board"] != BOARD["id"] or receipt["e2fsck"] != "passed"
                    or receipt["image_sha256"] != release["images"]["apps"]["sha256"]):
                raise ValueError("J13 apps receipt mismatch")
            for name in ("apps-image.json", "application-runtime.json"):
                shutil.copyfile(apps.parent / name, report / name)
        (directory / "release.json").write_text(json.dumps(release, indent=2, sort_keys=True) + "\n")
        (directory / "firmware-version.txt").write_text(
            "Diamond joinet-j13 arm " + BOARD["stock_build"]["kernel_release"] + "\n")
        pipeline.write_checksums(directory)
        pipeline.publish(directory, output, report)
    return release


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--apps", type=Path)
    args = parser.parse_args()
    try:
        publish(args.report, args.output, args.apps)
    except (OSError, ValueError, ImportError, KeyError) as exc:
        sys.exit(f"J13 publication failed: {exc}")
