#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
# Copyright (c) 2025-2026 the Diamond project.  MPL-2.0 or GPL-2.0-or-later, at your
# option; see device/j36-ultra/LICENSE for the texts and for what they do not cover.
"""Create a stock-LK-compatible MT6592 Android boot.img for J36 bring-up."""

from __future__ import annotations

import argparse
import hashlib
import json
import struct
from pathlib import Path

ANDROID_MAGIC = b"ANDROID!"
MTK_MAGIC = b"\x88\x16\x88\x58"


def load_device_model(path: Path | None = None) -> dict:
    """Use reviewed model facts without widening the established LK ABI."""
    path = path or Path(__file__).with_name("device.json")
    if not path.is_file() or path.is_symlink() or path.stat().st_size > 16384:
        raise ValueError("J36 device.json must be bounded regular JSON")
    model = json.loads(path.read_text())
    expected_boot = {
        "format": "android-legacy-mtk-component-headers", "architecture": "arm",
        "page_size": 2048, "component_header_bytes": 512, "partition_bytes": 0x900000,
        "kernel_address": 0x80008000, "ramdisk_address": 0x84000000,
        "second_address": 0x80F00000, "tags_address": 0x80000100, "board_name": "j36-ultra",
    }
    if (model.get("schema") != "diamond.device-model.v1" or model.get("id") != "j36-ultra-mt6592"
            or model.get("board") != "j36-ultra" or model.get("soc") != "mediatek,mt6592"
            or model.get("boot") != expected_boot
            or model.get("storage", {}).get("sector_size") != 512
            or model.get("storage", {}).get("boot_partition") != {
                "name": "BOOTIMG", "start_sector": 0x1F40000 // 512, "num_sectors": 0x900000 // 512}):
        raise ValueError("J36 device.json differs from the established LK/BOOTIMG contract")
    return model


DEVICE_MODEL = load_device_model()
PAGE_SIZE = DEVICE_MODEL["boot"]["page_size"]
BOOTIMG_LIMIT = DEVICE_MODEL["boot"]["partition_bytes"]


def pad(data: bytes) -> bytes:
    return data + b"\0" * ((-len(data)) % PAGE_SIZE)


def aligned_size(size: int) -> int:
    return ((size + PAGE_SIZE - 1) // PAGE_SIZE) * PAGE_SIZE


def ramdisk_budget(kernel_size: int) -> int:
    """Usable compressed bytes after Android/MTK headers and page padding."""
    if kernel_size <= 0:
        raise ValueError("kernel must not be empty")
    budget = BOOTIMG_LIMIT - PAGE_SIZE - aligned_size(512 + kernel_size) - 512
    if budget <= 0:
        raise ValueError("kernel leaves no ramdisk space in the fixed J36 BOOTIMG partition")
    return budget


def boot_layout(kernel_size: int, ramdisk_size: int) -> dict[str, int]:
    budget = ramdisk_budget(kernel_size)
    if ramdisk_size <= 0:
        raise ValueError("ramdisk must not be empty")
    if ramdisk_size > budget:
        raise ValueError(
            f"ramdisk is {ramdisk_size} bytes, but J36 BOOTIMG has {budget} bytes available; "
            "rebuild the J36 kernel with CONFIG_KERNEL_XZ=y"
        )
    kernel_padded = aligned_size(512 + kernel_size)
    ramdisk_padded = aligned_size(512 + ramdisk_size)
    image_size = PAGE_SIZE + kernel_padded + ramdisk_padded
    return {
        "partition_bytes": BOOTIMG_LIMIT,
        "page_bytes": PAGE_SIZE,
        "android_header_bytes": PAGE_SIZE,
        "mtk_component_header_bytes": 512,
        "kernel_bytes": kernel_size,
        "kernel_padded_bytes": kernel_padded,
        "ramdisk_budget_bytes": budget,
        "ramdisk_bytes": ramdisk_size,
        "ramdisk_padded_bytes": ramdisk_padded,
        "boot_image_bytes": image_size,
        "partition_free_bytes": BOOTIMG_LIMIT - image_size,
    }


def mtk_header(name: str, size: int) -> bytes:
    data = bytearray(512)
    data[:4] = MTK_MAGIC
    struct.pack_into("<I", data, 4, size)
    data[8:40] = name.encode("ascii")[:31].ljust(32, b"\0")
    data[40:] = b"\xff" * (512 - 40)
    return bytes(data)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--kernel", required=True, type=Path)
    parser.add_argument("--ramdisk", type=Path)
    parser.add_argument("--ramdisk-budget", action="store_true", help="Print bytes available after the kernel, MTK headers and alignment")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--layout-report", type=Path, help="Write the checked BOOTIMG size breakdown as JSON")
    parser.add_argument(
        "--cmdline",
        default=(
            "console=ttyS0,115200n8 "
            "earlycon=mtk8250,mmio32,0x11002000 rdinit=/init "
            "loglevel=4 logo.nologo vt.global_cursor_default=0"
        ),
    )
    parser.add_argument("--extra-cmdline", default="")
    args = parser.parse_args()
    if args.ramdisk_budget:
        try:
            print(ramdisk_budget(args.kernel.stat().st_size))
        except ValueError as error:
            parser.error(str(error))
        return 0
    if args.ramdisk is None or args.output is None:
        parser.error("--ramdisk and --output are required to create a boot image")
    cmdline = (args.cmdline + " " + args.extra_cmdline).strip().encode("ascii")
    if len(cmdline) >= 512:
        parser.error("command line exceeds boot header capacity")

    kernel = args.kernel.read_bytes()
    ramdisk = args.ramdisk.read_bytes()
    try:
        layout = boot_layout(len(kernel), len(ramdisk))
    except ValueError as error:
        parser.error(str(error))
    kernel_payload = mtk_header("KERNEL", len(kernel)) + kernel
    ramdisk_payload = mtk_header("ROOTFS", len(ramdisk)) + ramdisk

    header = bytearray(PAGE_SIZE)
    header[:8] = ANDROID_MAGIC
    values = (
        len(kernel_payload), DEVICE_MODEL["boot"]["kernel_address"],
        len(ramdisk_payload), DEVICE_MODEL["boot"]["ramdisk_address"],
        0, DEVICE_MODEL["boot"]["second_address"],
        DEVICE_MODEL["boot"]["tags_address"], PAGE_SIZE,
        0, 0,
    )
    for index, value in enumerate(values):
        struct.pack_into("<I", header, 8 + index * 4, value)
    header[48:64] = b"j36-ultra".ljust(16, b"\0")
    header[64:576] = cmdline.ljust(512, b"\0")

    digest = hashlib.sha1()
    for payload in (kernel_payload, ramdisk_payload, b""):
        digest.update(payload)
        digest.update(struct.pack("<I", len(payload)))
    header[576:596] = digest.digest()

    image = bytes(header) + pad(kernel_payload) + pad(ramdisk_payload)
    if len(image) > BOOTIMG_LIMIT:
        raise SystemExit(
            f"boot.img is {len(image)} bytes, larger than the J36 BOOTIMG "
            f"partition ({BOOTIMG_LIMIT} bytes)"
        )
    if len(image) != layout["boot_image_bytes"]:
        raise AssertionError("boot image layout differs from its verified size budget")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(image)
    if args.layout_report is not None:
        args.layout_report.parent.mkdir(parents=True, exist_ok=True)
        args.layout_report.write_text(json.dumps(layout, indent=2) + "\n")
    print(
        f"J36 boot.img: {args.output} ({len(image)} bytes; "
        f"kernel={len(kernel)}, ramdisk={len(ramdisk)})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
