#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Generate a boot-only rawprogram0.xml from the captured, verified device GPT."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import xml.etree.ElementTree as ET

from boot_image import parse_stock, pixi7_arm64_layout
from gpt import MAX_BOOT_BYTES, SECTOR_SIZE, file_sha256, load_capture
from safe_output import check_output_paths, write_atomic
from device_profile import DEFAULT, binding, boot_metadata, is_device, load_device, load_layout

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
DEFAULT_IMAGE = REPO / "build/package/arm/alcatel-pixi7/boot.img"


def make_rawprogram(capture_path: Path, image: Path, output: Path,
                    *, require_build_provenance: bool = False) -> tuple[bytes, dict]:
    image_report_path = image.with_suffix(image.suffix + ".json")
    directory = capture_path.resolve().parent
    check_output_paths([output, output.with_suffix(output.suffix + ".json")],
                       [capture_path, image, image_report_path] +
                       [directory / name for name in ("stock-boot.img", "gpt_main0.bin", "gpt_backup0.bin",
                                                       "gpt_header.bin", "gpt_backup_header.bin")])
    model_mode = is_device(capture_path)
    capture = load_layout(capture_path)
    model = load_device(capture_path) if model_mode else None
    if model_mode:
        part = next(p for p in capture["partitions"] if p["name"] == "boot")
        boot = {"start_sector": part["start_sector"], "partition_size_bytes": part["num_sectors"] * SECTOR_SIZE,
                "sha256": model["provenance"]["stock_boot_sha256"]}
    else:
        boot = capture["boot"]
    image = image.resolve(strict=True)
    if not image.is_file() or not 0 < image.stat().st_size <= MAX_BOOT_BYTES:
        raise ValueError("selected boot image is missing, empty, or exceeds 256 MiB")
    image_size = image.stat().st_size
    sectors = (image_size + SECTOR_SIZE - 1) // SECTOR_SIZE
    if sectors * SECTOR_SIZE > boot["partition_size_bytes"]:
        raise ValueError("selected boot image exceeds the measured boot partition")
    image_sha256 = file_sha256(image)
    automatic_images = {DEFAULT_IMAGE.resolve(),
                        (REPO / "build/package/arm64/alcatel-pixi7/boot.img").resolve()}
    provenance_required = require_build_provenance or image in automatic_images or model_mode
    build_report = None
    if image_report_path.exists():
        if not image_report_path.is_file() or image_report_path.stat().st_size > 4 * 1024 * 1024:
            raise ValueError("selected boot image build report is not a bounded regular JSON file")
        build_report = json.loads(image_report_path.read_text())
        if not isinstance(build_report, dict) or build_report.get("sha256") != image_sha256:
            raise ValueError("selected boot image does not match its build report SHA-256")
        if (not isinstance(build_report.get("inputs"), dict) or
                build_report["inputs"].get("stock_boot_sha256") != boot["sha256"]):
            raise ValueError("selected boot image build report does not match this captured stock boot; rebuild with make alcatel-9006w")
        if model_mode and any(build_report["inputs"].get(key) != value for key, value in binding(capture_path).items()):
            raise ValueError("selected boot image was built from a different device.json")
        if build_report.get("partition_size") != boot["partition_size_bytes"]:
            raise ValueError("selected boot image build report has a different measured boot partition size")
    elif provenance_required:
        raise ValueError("default boot.img needs its matching boot.img.json build report; run make alcatel-9006w first")
    data = image.read_bytes()
    selected = parse_stock(data)
    stock = boot_metadata(model) if model_mode else parse_stock((directory / "stock-boot.img").read_bytes())
    expected = stock
    if stock["kernel_arch"] == "arm" and selected["kernel_arch"] == "arm64":
        # Only the source-built Pixi 7 profile relocates the kernel and ramdisk.
        # Derive both addresses from the packed Image just as the boot packer does.
        if (build_report is None or build_report.get("kernel_arch") != "arm64"
                or build_report["inputs"].get("kernel_origin") != "source-built"):
            raise ValueError("Pixi 7 ARM64 requires a matching source-built kernel report")
        start = selected["page_size"]
        expected, span = pixi7_arm64_layout(stock, data[start:start + selected["kernel_size"]])
        if build_report["inputs"].get("kernel_memory") != span:
            raise ValueError("ARM64 kernel memory span differs from the packed Image header")
    for key in ("page_size", "kernel_address", "ramdisk_address", "tags_address", "kernel_arch", "dt_layout", "dt_version"):
        if selected[key] != expected[key]:
            raise ValueError(f"selected boot image {key} differs from the expected {expected['kernel_arch']} boot layout")
    relative = os.path.relpath(image, output.parent.resolve())
    if relative == ".." or relative.startswith(".." + os.sep):
        raise ValueError("place rawprogram0.xml beside or above the selected boot image")
    filename = Path(relative).as_posix()
    root = ET.Element("data")
    ET.SubElement(root, "program", {
        "SECTOR_SIZE_IN_BYTES": str(SECTOR_SIZE), "file_sector_offset": "0",
        "filename": filename, "label": "boot", "num_partition_sectors": str(sectors),
        "physical_partition_number": "0", "start_sector": str(boot["start_sector"]),
        "sparse": "false",
    })
    ET.indent(root)
    xml = ET.tostring(root, encoding="utf-8", xml_declaration=True) + b"\n"
    metadata = {
        "schema": "diamond.rawprogram-provenance.v2" if model_mode else "diamond.rawprogram-provenance.v1",
        "source": "device-model" if model_mode else "qdl-gpt", **binding(capture_path), "gpt": capture["gpt"],
        "entries": [{"partition": "boot", "filename": filename, "size_bytes": image_size,
                     "sha256": image_sha256, "start_sector": boot["start_sector"],
                     "sector_size": SECTOR_SIZE, "num_partition_sectors": sectors,
                     "partition_size_bytes": boot["partition_size_bytes"]}],
        "patch_required": False,
        "build_report_sha256": file_sha256(image_report_path) if build_report is not None else None,
        "note": "Only boot is programmed within the existing validated GPT; no GPT, erase, calibration, modem or identity operations are emitted.",
    }
    if model_mode:
        metadata["live_validation_required"] = "primary-and-backup-gpt-crc-and-model-geometry"
    else:
        metadata["device_id"] = capture["device_id"]
    return xml, metadata


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument("--capture", type=Path, help="Strict optional legacy capture")
    inputs.add_argument("--device", type=Path, help="Portable model; default bundled device.json")
    parser.add_argument("--image", type=Path, default=DEFAULT_IMAGE)
    parser.add_argument("--output", type=Path, help="Default: rawprogram0.xml beside the selected boot image")
    args = parser.parse_args()
    args.capture = args.capture or args.device or DEFAULT
    if args.output is None:
        args.output = args.image.parent / "rawprogram0.xml"
    try:
        metadata_path = args.output.with_suffix(args.output.suffix + ".json")
        check_output_paths([args.output, metadata_path], [args.capture, args.image,
                           args.capture.parent / "stock-boot.img", args.capture.parent / "gpt_main0.bin",
                           args.capture.parent / "gpt_backup0.bin"])
        xml, metadata = make_rawprogram(args.capture, args.image, args.output)
        write_atomic(args.output, xml)
        write_atomic(metadata_path, (json.dumps(metadata, indent=2) + "\n").encode())
        print(f"Created {args.output} from the measured boot partition; no device access performed")
        print("This boot-only plan keeps the existing GPT and needs no patch0.xml.")
        return 0
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.exit(1, f"GPT rawprogram generation failed: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
