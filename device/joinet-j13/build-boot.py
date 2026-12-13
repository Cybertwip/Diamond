#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Build an offline J13 boot image from the captured ARM kernel and a Diamond initramfs."""
from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
from pathlib import Path
import struct
import sys
import zlib

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "alcatel-9006w"))
from boot_image import align, MAGIC
from safe_output import check_output_paths, write_atomic


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def android_id(kernel: bytes, ramdisk: bytes) -> bytes:
    # Legacy mkbootimg includes the length of the empty second stage.
    sha = hashlib.sha1()
    for blob in (kernel, ramdisk, b""):
        sha.update(blob)
        sha.update(struct.pack("<I", len(blob)))
    return sha.digest().ljust(32, b"\0")


def unpack(data: bytes) -> tuple[bytes, bytes, bytes]:
    # Unlike the Pixi's zImage + QCDT, the J13 uses a raw ARM Image and newc.
    if len(data) < 2048 or data[:8] != MAGIC:
        raise ValueError("missing J13 Android boot header")
    ks, ka, rs, ra, second, _, tags, page, dt, reserved = struct.unpack_from("<10I", data, 8)
    if (ka, ra, tags, page) != (0x8000, 0x1000000, 0x100, 2048) or second or dt or reserved:
        raise ValueError("unexpected J13 boot layout")
    rd = page + align(ks, page)
    if (ks == 0 or ka + ks > ra or rd + align(rs, page) != len(data)
            or any(data[page + ks:rd]) or any(data[rd + rs:])):
        raise ValueError("invalid J13 payload bounds or padding")
    ramdisk = data[rd:rd + rs]
    if not ramdisk.startswith(b"070701") or b"TRAILER!!!\0" not in ramdisk[-1024:]:
        raise ValueError("expected an uncompressed newc initramfs")
    kernel = data[page:page + ks]
    if data[576:608] != android_id(kernel, ramdisk):
        raise ValueError("J13 mkbootimg ID does not match the kernel and ramdisk")
    return data[:page], kernel, ramdisk


def repack(stock: bytes, packed: bytes, receipt: dict, profile: dict) -> tuple[bytes, dict]:
    if digest(stock) != profile["stock_boot_sha256"]:
        raise ValueError("boot.img differs from the captured Joinet J13 boot image")
    header, kernel, _ = unpack(stock)
    if digest(kernel) != profile["stock_kernel_sha256"]:
        raise ValueError("kernel differs from the captured J13 ARM Image")
    if (not isinstance(receipt, dict) or receipt.get("schema") != "diamond.j13-initramfs.v1"
            or receipt.get("board") != "joinet-j13" or receipt.get("architecture") != "arm"
            or receipt.get("stock_boot_sha256") != digest(stock) or receipt.get("sha256") != digest(packed)):
        raise ValueError("expected a matching J13 ARM32 initramfs and stock module receipt")
    limit = profile["stock_ramdisk_limit_bytes"]
    with gzip.GzipFile(fileobj=io.BytesIO(packed)) as compressed:
        ramdisk = compressed.read(limit + 1)
    if len(ramdisk) > limit:
        raise ValueError("initramfs exceeds the J13 boot_info.xml limit")
    updated = bytearray(header)
    struct.pack_into("<I", updated, 16, len(ramdisk))
    updated[576:608] = android_id(kernel, ramdisk)
    # Keep the original page, raw kernel and its padding byte-for-byte except
    # for the two changed header fields. Never guess a physical partition size.
    page = len(header)
    rd = page + align(len(kernel), page)
    image = bytes(updated) + stock[page:rd] + ramdisk.ljust(align(len(ramdisk), page), b"\0")
    if unpack(image) != (bytes(updated), kernel, ramdisk):
        raise ValueError("J13 boot image verification failed")
    report = {
        "schema": "diamond.j13-boot.v1", "board": "joinet-j13", "architecture": "arm",
        "sha256": digest(image), "size_bytes": len(image), "page_size": page,
        "stock_boot_sha256": digest(stock), "kernel_sha256": digest(kernel),
        "kernel_size_bytes": len(kernel), "kernel_format": "Image",
        "ramdisk_sha256": digest(ramdisk), "ramdisk_size_bytes": len(ramdisk),
        "ramdisk_format": "newc", "initramfs_archive_sha256": digest(packed),
        "stock_id_matches_mkbootimg": True,
        "bootloader_verified": False, "hardware_tested": False, "flash_enabled": False,
    }
    return image, report


def build(stock: Path, ramdisk: Path, output: Path) -> dict:
    template = stock / "misc/boot.img"
    manifest = ramdisk.with_name(ramdisk.name + ".json")
    metadata = output.with_name(output.name + ".json")
    check_output_paths([output, metadata], [stock, template, ramdisk, manifest, HERE.parent])
    if output.resolve().is_relative_to(stock.resolve()):
        raise ValueError("keep generated images outside the stock capture")
    profile = json.loads((HERE / "device.json").read_text())["boot"]
    image, report = repack(template.read_bytes(), ramdisk.read_bytes(),
                           json.loads(manifest.read_text()), profile)
    write_atomic(output, image)
    write_atomic(metadata, (json.dumps(report, sort_keys=True, indent=2) + "\n").encode())
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stock", type=Path, required=True)
    parser.add_argument("--ramdisk", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        result = build(args.stock, args.ramdisk, args.output)
    except (ValueError, OSError, EOFError, zlib.error) as exc:
        parser.exit(1, f"J13 boot image build failed: {exc}\n")
    print(f"Created offline J13 ARM32 boot image {args.output} ({result['size_bytes']} bytes)")
    print("Verified kernel and ramdisk checksums. Bootloader acceptance is unverified.")


if __name__ == "__main__":
    main()
