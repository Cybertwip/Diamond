#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Offline splash images for the captured Alcatel 9006W OEM aboot only.

This board's loader reads a 512-byte SPLASH!! header and copies native
600x1024 BGR888 pixels directly into its framebuffer. It does not decompress
RLE24, and does not use newer Qualcomm images with a 4096-byte prefix.

The memory layout is established by the captured loader, not by the later
Linux framebuffer (which is 32-bit). The physical preferred landscape side
still needs observation on the tablet. Rotation is therefore explicit.

This program reads and creates regular files only. It never opens USB, mounts
a filesystem, changes a bootloader, or writes a partition. Retain an original
full splash-partition backup before any separate deployment operation.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import stat
import struct
import sys

BOARD = "alcatel-pixi7"
MAGIC = b"SPLASH!!"
WIDTH, HEIGHT = 600, 1024
HEADER_BYTES = 512
PIXEL_BYTES = WIDTH * HEIGHT * 3
IMAGE_BYTES = HEADER_BYTES + PIXEL_BYTES
PARTITION_BYTES = 8 * 1024 * 1024
SOURCE_IMAGE_MAX_BYTES = 16 * 1024 * 1024
OEM_ABOOT_SHA256 = "e6c9f7d46e9202279e6086c65109037a4132537423ec7c62021432a4c9639d79"
OEM_SPLASH_SHA256 = "44283aeacbeab7a3b0e85fc19440b8da8fbb4066b7ed385fe27fc83801329c47"
OEM_SPLASH_PAYLOAD_SHA256 = "6a521eb6b5c88bf1ccd94485ed673d81678508edbef176e7c0939517098ed90d"

# Exact observations from the captured, unmodified loader. No loader bytes
# are distributed with this tool. Addresses are evidence, not write targets.
PROFILE_EVIDENCE = {
    "oem_aboot_sha256": OEM_ABOOT_SHA256,
    "oem_aboot_bytes": 1048576,
    "original_capture": {
        "source": "evidence(9).zip, supplied 2026-12-09",
        "splash_sha256": OEM_SPLASH_SHA256,
        "splash_bytes": PARTITION_BYTES,
        "payload_sha256": OEM_SPLASH_PAYLOAD_SHA256,
        "header": "SPLASH!!; width=600; height=1024; bytes 16..511 are zero",
        "native_preview": "Upright portrait Alcatel Pixi 7 logo and Powered by Android",
        "scope": "Header, geometry and original image decoded offline; replacement hardware display remains untested",
    },
    "header_check_va": "0x8f61fedc",
    "mmc_splash_reader_va": "0x8f6200d8",
    "hx8279a_dimensions_va": "0x8f65d51c",
    "hx8279a_bpp_va": "0x8f65acc4",
    "hx8279a_txd_dimensions_va": "0x8f664c0c",
    "hx8279a_txd_bpp_va": "0x8f65b16c",
    "mdp_source_format": "0x0002243f",
    "mdp_unpack_pattern": "0x00020001",
    "mdp_setup_va": "0x8f613c30",
    "native_panel_orientation": 0,
    "primary_sources": [
        "https://raw.githubusercontent.com/msm8916-mainline/lk2nd/f991546f23c0faa9e65e6e56bd9bf4d8a7503528/app/aboot/aboot.c",
        "https://raw.githubusercontent.com/msm8916-mainline/lk2nd/f991546f23c0faa9e65e6e56bd9bf4d8a7503528/platform/msm_shared/mdp5.c",
        "https://git.codelinaro.org/clo/la/device/qcom/common/-/raw/LA.VENDOR.14.3.0.r1-11500-lanai.0/display/logo/logo_gen.py",
    ],
    "source_scope": (
        "The captured OEM loader establishes header position, raw-only reads, "
        "geometry and framebuffer configuration. CAF sources explain the "
        "corresponding structures and register values. The later Qualcomm "
        "generator corroborates BGR channel order only; its RLE and prefix "
        "options are incompatible with this captured loader."
    ),
}


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_regular(path: Path, limit: int) -> bytes:
    """Bounded file reads; no symlinks, devices, sockets or FIFO blocking."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    before = path.lstat()
    if not stat.S_ISREG(before.st_mode):
        raise ValueError(f"input must be a regular file, not a symlink or device: {path}")
    descriptor = os.open(path, flags)
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode):
            raise ValueError(f"input must be a regular file: {path}")
        if (info.st_dev, info.st_ino) != (before.st_dev, before.st_ino):
            raise ValueError(f"input changed while opening: {path}")
        if info.st_size > limit:
            raise ValueError(f"input exceeds {limit} bytes: {path}")
        with os.fdopen(descriptor, "rb", closefd=False) as source:
            data = source.read(limit + 1)
        if len(data) > limit or len(data) != info.st_size:
            raise ValueError(f"input size changed during bounded read: {path}")
        return data
    finally:
        os.close(descriptor)


def write_new(path: Path, data: bytes) -> None:
    """Exclusive regular-file output; existing images and backups survive."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(path, flags, 0o644)
    try:
        with os.fdopen(descriptor, "wb", closefd=False) as target:
            target.write(data)
            target.flush()
            os.fsync(descriptor)
    except BaseException:
        # Only remove the inode created by this invocation, never a substitute.
        try:
            created, current = os.fstat(descriptor), path.lstat()
            if (created.st_dev, created.st_ino) == (current.st_dev, current.st_ino):
                path.unlink()
        except OSError:
            pass
        raise
    finally:
        os.close(descriptor)


def inspect_splash(data: bytes) -> dict:
    """Validate the narrow observed raw profile, including bounded tails."""
    if len(data) < HEADER_BYTES or data[:8] != MAGIC:
        raise ValueError("expected the legacy SPLASH!! header at byte zero")
    width, height, image_type, blocks = struct.unpack_from("<4I", data, 8)
    if (width, height) != (WIDTH, HEIGHT):
        raise ValueError(f"expected native {WIDTH}x{HEIGHT}, found {width}x{height}")
    if image_type:
        raise ValueError("compressed/RLE or unknown splash types are unsupported by this OEM loader profile")
    # Old generators leave these bytes zero. A later uncompressed generator
    # may specify its exact payload block count, which the old loader ignores.
    if blocks not in (0, PIXEL_BYTES // 512) or any(data[24:HEADER_BYTES]):
        raise ValueError("unrecognized splash header metadata; retain the original for analysis")
    if len(data) not in (IMAGE_BYTES, PARTITION_BYTES):
        raise ValueError(
            f"expected {IMAGE_BYTES}-byte raw image or {PARTITION_BYTES}-byte full backup, found {len(data)}"
        )
    payload = data[HEADER_BYTES:IMAGE_BYTES]
    tail = data[IMAGE_BYTES:]
    return {
        "schema": "diamond.pixi7.splash.v1",
        "board": BOARD,
        "profile": "9006w-oem-legacy-raw-bgr888",
        "width": WIDTH,
        "height": HEIGHT,
        "bits_per_pixel": 24,
        "pixel_order": "BGR",
        "row_order": "top-to-bottom in native framebuffer coordinates",
        "header_bytes": HEADER_BYTES,
        "payload_bytes": PIXEL_BYTES,
        "payload_sha256": sha256(payload),
        "image_bytes": len(data),
        "image_sha256": sha256(data),
        "matches_captured_oem_partition": sha256(data) == OEM_SPLASH_SHA256,
        "full_partition_backup": len(data) == PARTITION_BYTES,
        "trailing_bytes": len(tail),
        "trailing_sha256": sha256(tail) if tail else None,
        "trailing_bytes_interpreted": False,
        "oem_aboot_sha256": OEM_ABOOT_SHA256,
        "observed_original_partition_sha256": OEM_SPLASH_SHA256,
        "hardware_display_tested": False,
        "physical_landscape_side_verified": False,
    }


def rgb_to_bgr(rgb: bytes) -> bytes:
    if len(rgb) != PIXEL_BYTES:
        raise ValueError(f"expected exactly {PIXEL_BYTES} native RGB bytes")
    bgr = bytearray(PIXEL_BYTES)
    bgr[0::3], bgr[1::3], bgr[2::3] = rgb[2::3], rgb[1::3], rgb[0::3]
    return bytes(bgr)


def build_splash(rgb: bytes, original: bytes | None = None) -> bytes:
    """Make a minimal raw image, or preserve a validated full backup's tail."""
    tail = b""
    if original is not None:
        info = inspect_splash(original)
        if not info["full_partition_backup"]:
            raise ValueError("--original requires the complete 8 MiB splash-partition backup")
        tail = original[IMAGE_BYTES:]
    header = MAGIC + struct.pack("<II", WIDTH, HEIGHT) + bytes(HEADER_BYTES - 16)
    result = header + rgb_to_bgr(rgb) + tail
    inspect_splash(result)
    return result


def load_artwork(data: bytes, rotation: str) -> tuple[bytes, dict]:
    """Decode an exact-size PNG; no scaling, cropping or implicit EXIF turn."""
    try:
        from PIL import Image
    except ImportError as error:
        raise ValueError("PNG conversion requires Pillow (python3 -m pip install Pillow)") from error
    if rotation not in ("native", "cw", "ccw"):
        raise ValueError("rotation must be native, cw, or ccw")
    with Image.open(io.BytesIO(data)) as artwork:
        if artwork.format != "PNG" or getattr(artwork, "n_frames", 1) != 1:
            raise ValueError("artwork must be a single-frame PNG")
        expected = (WIDTH, HEIGHT) if rotation == "native" else (HEIGHT, WIDTH)
        if artwork.size != expected:
            raise ValueError(f"{rotation} requires exact {expected[0]}x{expected[1]} artwork, found {artwork.size}")
        original_mode, original_size = artwork.mode, artwork.size
        # A full opaque frame is required by the raw format. Composite any
        # alpha against black explicitly; never let decoder metadata resize it.
        rgba = artwork.convert("RGBA")
        flattened = Image.new("RGBA", expected, (0, 0, 0, 255))
        flattened.alpha_composite(rgba)
        image = flattened.convert("RGB")
        if rotation != "native":
            image = image.transpose(Image.Transpose.ROTATE_270 if rotation == "cw" else Image.Transpose.ROTATE_90)
        return image.tobytes(), {
            "source_png_sha256": sha256(data),
            "source_width": original_size[0],
            "source_height": original_size[1],
            "source_mode": original_mode,
            "rotation_to_native": rotation,
            "alpha_background": "#000000",
            "scaling": "none",
        }


def extract_png(data: bytes) -> bytes:
    inspect_splash(data)
    try:
        from PIL import Image
    except ImportError as error:
        raise ValueError("PNG extraction requires Pillow (python3 -m pip install Pillow)") from error
    image = Image.frombytes("RGB", (WIDTH, HEIGHT), data[HEADER_BYTES:IMAGE_BYTES], "raw", "BGR")
    target = io.BytesIO()
    image.save(target, format="PNG")
    return target.getvalue()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    actions = parser.add_subparsers(dest="command", required=True)
    inspect = actions.add_parser("inspect", help="validate a regular-file raw image or full backup")
    inspect.add_argument("image", type=Path)
    inspect.add_argument("--extract-png", type=Path, help="create a native-coordinate PNG without overwriting")
    pack = actions.add_parser("pack", help="create an offline raw splash image from exact-size PNG artwork")
    pack.add_argument("artwork", type=Path)
    pack.add_argument("--output", type=Path, required=True)
    pack.add_argument("--rotation", choices=("native", "cw", "ccw"), default="native")
    pack.add_argument("--original", type=Path, help="preserve the opaque tail of a validated full 8 MiB backup")
    actions.add_parser("profile", help="show the exact captured-loader evidence and source URLs")
    args = parser.parse_args(argv)
    try:
        if args.command == "profile":
            result = {"board": BOARD, "evidence": PROFILE_EVIDENCE}
        elif args.command == "inspect":
            data = read_regular(args.image, PARTITION_BYTES)
            result = inspect_splash(data)
            if args.extract_png is not None:
                write_new(args.extract_png, extract_png(data))
                result["extracted_png"] = str(args.extract_png)
        else:
            source = read_regular(args.artwork, SOURCE_IMAGE_MAX_BYTES)
            rgb, artwork = load_artwork(source, args.rotation)
            original = read_regular(args.original, PARTITION_BYTES) if args.original is not None else None
            data = build_splash(rgb, original)
            result = inspect_splash(data)
            result.update({
                "artwork": artwork,
                "original_backup_sha256": sha256(original) if original is not None else None,
                "original_tail_preserved": original is not None,
                "original_backup_required_before_deployment": True,
                "output": str(args.output),
            })
            write_new(args.output, data)
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0
    except (OSError, ValueError) as error:
        print(f"splash: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
