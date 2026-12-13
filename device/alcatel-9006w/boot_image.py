#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Legacy Qualcomm Android boot image support, using the actual stock header.

This format uses dt_size at offset 40. It is not Android header v1+ and does not
use MTK's 512-byte KERNEL/ROOTFS wrappers. See upstream/board/kernel.mk and the
Qualcomm LK boot_img_hdr definition referenced in README.md.
"""
from __future__ import annotations

import hashlib
import struct

MAGIC = b"ANDROID!"
HEADER_SIZE = 1632
MTK_MAGIC = b"\x88\x16\x88\x58"


def align(value: int, page: int) -> int:
    return (value + page - 1) // page * page


def kernel_architecture(data: bytes) -> str:
    if len(data) >= 64 and data[56:60] == b"ARM\x64":
        return "arm64"
    if len(data) >= 48 and data[36:40] == b"\x18\x28\x6f\x01":
        return "arm"
    raise ValueError("kernel must be an ARM zImage or uncompressed ARM64 Image; architecture cannot be inferred safely")


def validate_fdt(data: bytes, offset: int = 0) -> int:
    if len(data) - offset < 40:
        raise ValueError("truncated flattened device tree")
    magic, total, off_struct, off_strings, off_reserve, version, compatible, _, strings_size, struct_size = struct.unpack_from(">10I", data, offset)
    if (magic != 0xD00DFEED or total < 40 or offset + total > len(data) or
            version < 16 or compatible > version or
            min(off_struct, off_strings, off_reserve) < 40 or
            max(off_struct, off_strings, off_reserve) > total or
            off_struct + struct_size > total or off_strings + strings_size > total):
        raise ValueError("invalid flattened device tree bounds")
    return total


def has_appended_fdt(data: bytes) -> bool:
    start = 64
    if len(data) >= 48 and data[36:40] == b"\x18\x28\x6f\x01":
        zstart, zend = struct.unpack_from("<II", data, 40)
        if 64 <= zend - zstart <= len(data):
            start = zend - zstart
    while True:
        start = data.find(b"\xd0\x0d\xfe\xed", start)
        if start < 0:
            return False
        try:
            validate_fdt(data, start)
            return True
        except ValueError:
            start += 4


def validate_qcdt(data: bytes) -> int:
    if len(data) < 12 or data[:4] != b"QCDT":
        raise ValueError("--dt-image must be a Qualcomm QCDT image, not an unwrapped .dtb or DTBO")
    version, count = struct.unpack_from("<II", data, 4)
    entry_size = {1: 20, 2: 24, 3: 40}.get(version)
    if entry_size is None or not 1 <= count <= 4096 or 12 + count * entry_size > len(data):
        raise ValueError("invalid QCDT table version/count/length")
    table_end = 12 + count * entry_size
    for index in range(count):
        offset, size = struct.unpack_from("<II", data, 12 + (index + 1) * entry_size - 8)
        if offset < table_end or size < 40 or offset + size > len(data):
            raise ValueError(f"QCDT entry {index} exceeds its image")
        fdt_magic, total = struct.unpack_from(">II", data, offset)
        if fdt_magic != 0xD00DFEED or total < 40 or total > size:
            raise ValueError(f"QCDT entry {index} does not contain a bounded flattened device tree")
    return version


def parse_stock(data: bytes) -> dict:
    if len(data) < HEADER_SIZE or data[:8] != MAGIC:
        raise ValueError("stock boot image has no complete ANDROID! header")
    values = struct.unpack_from("<10I", data, 8)
    kernel_size, kernel_addr, ramdisk_size, ramdisk_addr, second_size, second_addr, tags_addr, page, dt_size, unused = values
    if page not in (2048, 4096, 8192, 16384):
        raise ValueError("unsupported stock page size")
    if unused != 0 or 1 <= dt_size <= 4:
        raise ValueError("stock image is not a legacy Qualcomm header (modern Android header versions need a different packer)")
    if not kernel_size or not ramdisk_size or min(kernel_addr, ramdisk_addr, tags_addr) == 0:
        raise ValueError("stock header has empty payloads or zero load addresses")
    if second_size:
        raise ValueError("stock second-stage payloads require a board-specific packer")
    kernel_offset = page
    ramdisk_offset = kernel_offset + align(kernel_size, page)
    dt_offset = ramdisk_offset + align(ramdisk_size, page)
    end = dt_offset + dt_size
    if end > len(data):
        raise ValueError("stock image is truncated")
    if data[kernel_offset:kernel_offset + 4] == MTK_MAGIC or data[ramdisk_offset:ramdisk_offset + 4] == MTK_MAGIC:
        raise ValueError("MediaTek wrapped boot images cannot be used as Qualcomm templates")
    dt = data[dt_offset:end]
    version = validate_qcdt(dt) if dt else None
    kernel = data[kernel_offset:kernel_offset + kernel_size]
    arch = kernel_architecture(kernel)
    # Qualcomm's original header can use only the first cmdline field. Preserve
    # the extra field exactly unless the caller explicitly supplies a new line.
    cmdline = data[64:576].split(b"\0", 1)[0] + data[608:1632].split(b"\0", 1)[0]
    return {"page_size": page, "kernel_size": kernel_size, "kernel_address": kernel_addr,
            "ramdisk_size": ramdisk_size, "ramdisk_address": ramdisk_addr,
            "tags_address": tags_addr, "second_address": second_addr,
            "dt_size": dt_size, "dt_version": version, "dt_offset": dt_offset,
            "kernel_arch": arch, "appended_dtb": has_appended_fdt(kernel),
            "dt_layout": "separate-qcdt" if dt else "kernel-or-bootloader",
            "board_name": data[48:64].split(b"\0", 1)[0].decode("ascii", "replace"),
            "cmdline": cmdline.decode("ascii", "strict"), "header": data[:page]}


def pixi7_arm64_layout(stock: dict, image: bytes) -> tuple[dict, dict]:
    """Derive the experimental layout only for the bound mainline board build.

    The stock ARM32 zImage address cannot be used for a raw AArch64 Image.
    Reserve the first 2 MiB for firmware/DT, and stay below the first captured
    external image region at 0x86000000. This does not change CPU entry state.
    """
    if (stock["kernel_arch"] != "arm" or stock["kernel_address"] != 0x80008000
            or stock["ramdisk_address"] != 0x81000000 or stock["tags_address"] != 0x80000100
            or stock["dt_layout"] != "separate-qcdt" or stock["dt_version"] != 3):
        raise ValueError("ARM64 profile requires the Pixi 7 stock QCDT layout")
    if kernel_architecture(image) != "arm64":
        raise ValueError("ARM64 profile requires a raw ARM64 Image")
    offset, size, flags = struct.unpack_from("<QQQ", image, 8)
    if flags & 7 != 2 or offset >= 0x200000 or offset % 4096 or size < len(image):
        raise ValueError("Invalid little-endian 4K ARM64 Image header or memory span")
    start = 0x80200000 + offset
    ramdisk = 0x82800000
    if start + size > ramdisk:
        raise ValueError("ARM64 Image memory span overlaps the ramdisk")
    header = bytearray(stock["header"])
    struct.pack_into("<I", header, 12, start)
    struct.pack_into("<I", header, 20, ramdisk)
    layout = dict(stock, kernel_arch="arm64", kernel_address=start,
                  ramdisk_address=ramdisk, header=bytes(header))
    span = {"source": "arm64-image-header", "memory_size_bytes": size,
            "physical_start": start, "physical_end": start + size,
            "ramdisk_address": ramdisk, "text_offset": offset}
    return layout, span


def build_image(stock: bytes, kernel: bytes, ramdisk: bytes, dt: bytes, partition_size: int,
                cmdline: str | None = None, *, kernel_memory_size: int | None = None) -> tuple[bytes, dict]:
    meta = parse_stock(stock)
    return _build_image(meta, kernel, ramdisk, dt, partition_size, cmdline,
                        kernel_memory_size=kernel_memory_size)


def build_image_from_model(model: dict, kernel: bytes, ramdisk: bytes, dt: bytes, partition_size: int,
                           cmdline: str | None = None, *, kernel_memory_size: int | None = None) -> tuple[bytes, dict]:
    """Pack a new image from typed model fields; no stock image is synthesized."""
    from device_profile import boot_metadata
    return _build_image(boot_metadata(model), kernel, ramdisk, dt, partition_size, cmdline,
                        kernel_memory_size=kernel_memory_size)


def _build_image(meta: dict, kernel: bytes, ramdisk: bytes, dt: bytes, partition_size: int,
                 cmdline: str | None = None, *, kernel_memory_size: int | None = None) -> tuple[bytes, dict]:
    if not kernel or not ramdisk:
        raise ValueError("kernel and ramdisk must not be empty")
    if kernel[:4] == MTK_MAGIC or ramdisk[:4] == MTK_MAGIC:
        raise ValueError("MTK headers are not accepted")
    arch = kernel_architecture(kernel)
    if arch != meta["kernel_arch"]:
        raise ValueError(f"new kernel architecture {arch} differs from stock {meta['kernel_arch']}")
    if meta["dt_layout"] == "separate-qcdt":
        dt_version = validate_qcdt(dt)
        if dt_version != meta["dt_version"]:
            raise ValueError("QCDT format version differs from this stock boot image")
    else:
        # A stock v0 image with no separate DT uses an appended FDT or a DT from
        # its bootloader. A caller can supply an exact .dtb or an already joined
        # zImage-dtb/Image-dtb; no QCDT selection IDs are invented.
        if dt:
            total = validate_fdt(dt)
            if any(dt[total:]):
                raise ValueError("--dt-image for appended layout must contain one DTB (plus zero padding)")
            if has_appended_fdt(kernel):
                raise ValueError("kernel already contains an appended DTB; omit --dt-image")
            kernel += dt
            dt = b""
        if meta["appended_dtb"] and not has_appended_fdt(kernel):
            raise ValueError("stock kernel contains an appended DTB; supply matching --dt-image or a kernel with its DTB")
    if kernel_memory_size is not None:
        if arch == "arm64" and kernel_memory_size != struct.unpack_from("<Q", kernel, 16)[0]:
            raise ValueError("ARM64 memory span differs from Image header")
        if type(kernel_memory_size) is not int or not len(kernel) <= kernel_memory_size <= 0xFFFFFFFF:
            raise ValueError("Kernel memory size must cover the image and fit the physical address space")
    else:
        kernel_memory_size = max(len(kernel), struct.unpack_from("<Q", kernel, 16)[0]) if arch == "arm64" else len(kernel)
    kernel_end = meta["kernel_address"] + kernel_memory_size
    ramdisk_end = meta["ramdisk_address"] + len(ramdisk)
    if max(kernel_end, ramdisk_end) > 0x100000000:
        raise ValueError("payload exceeds the legacy 32-bit physical address space")
    if meta["kernel_address"] < ramdisk_end and meta["ramdisk_address"] < kernel_end:
        raise ValueError("kernel and ramdisk load ranges overlap with this stock header")
    if any(len(blob) > 0xFFFFFFFF for blob in (kernel, ramdisk, dt)):
        raise ValueError("payload exceeds the legacy header's 32-bit size fields")
    page = meta["page_size"]
    size = page + sum(align(len(blob), page) for blob in (kernel, ramdisk, dt))
    if partition_size <= 0 or size > partition_size:
        raise ValueError(f"boot image ({size} bytes) exceeds verified partition size ({partition_size} bytes)")
    # Retain actual load addresses, page size and board name, not source guesses.
    header = bytearray(meta["header"])
    struct.pack_into("<I", header, 8, len(kernel))
    struct.pack_into("<I", header, 16, len(ramdisk))
    struct.pack_into("<I", header, 40, len(dt))
    if cmdline is not None:
        encoded = cmdline.encode("ascii", "strict")
        if b"\0" in encoded or len(encoded) > 1534:
            raise ValueError("command line contains NUL or exceeds the legacy header capacity")
        header[64:576] = encoded[:511].ljust(512, b"\0")
        header[608:1632] = encoded[511:].ljust(1024, b"\0")
    digest = hashlib.sha1()
    for blob in (kernel, ramdisk, b"") + ((dt,) if dt else ()):
        digest.update(blob)
        digest.update(struct.pack("<I", len(blob)))
    header[576:608] = digest.digest().ljust(32, b"\0")
    # Discard any vendor signature/trailer; a modified image cannot retain a valid
    # stock signature. Bootloader acceptance remains an on-device requirement.
    image = bytes(header) + b"".join(blob + bytes(align(len(blob), page) - len(blob)) for blob in (kernel, ramdisk, dt))
    parsed = parse_stock(image)
    parsed.pop("header")
    parsed.update({"image_size": len(image), "partition_size": partition_size,
                   "sha256": hashlib.sha256(image).hexdigest(),
                   "authenticated_signature": False})
    return image, parsed
