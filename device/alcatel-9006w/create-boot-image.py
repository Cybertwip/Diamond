#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Pack a matching ARM/ARM64 kernel and ramdisk using the actual stock header."""
import argparse
import json
from pathlib import Path

from boot_image import align, build_image, parse_stock
from safe_output import check_output_paths, write_atomic, write_new


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--stock-boot", required=True, type=Path)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--inspect", action="store_true")
    mode.add_argument("--extract", type=Path, metavar="DIRECTORY", help="Extract the exact stock kernel, ramdisk and separate QCDT when present")
    p.add_argument("--kernel", type=Path)
    p.add_argument("--ramdisk", type=Path)
    p.add_argument("--dt-image", type=Path)
    p.add_argument("--partition-size", type=lambda s: int(s, 0))
    p.add_argument("--cmdline", help="Replace the complete command line (otherwise keep the stock value)")
    p.add_argument("--output", type=Path)
    args = p.parse_args()
    try:
        stock = args.stock_boot.read_bytes()
        if args.inspect or args.extract:
            meta = parse_stock(stock)
            meta.pop("header")
            if args.extract:
                if args.extract.exists() and any(args.extract.iterdir()):
                    raise ValueError("extraction directory must be empty to preserve previous backups")
                page = meta["page_size"]
                kernel_name = "Image" if meta["kernel_arch"] == "arm64" else "zImage"
                if meta["appended_dtb"]:
                    kernel_name += "-dtb"
                ramdisk_start = page + align(meta["kernel_size"], page)
                outputs = {args.extract / kernel_name: stock[page:page + meta["kernel_size"]],
                           args.extract / "stock-ramdisk.img": stock[ramdisk_start:ramdisk_start + meta["ramdisk_size"]],
                           args.extract / "stock-header.json": (json.dumps(meta, indent=2) + "\n").encode()}
                if meta["dt_size"]:
                    outputs[args.extract / "dt.img"] = stock[meta["dt_offset"]:meta["dt_offset"] + meta["dt_size"]]
                check_output_paths(list(outputs), [args.stock_boot])
                for output, content in outputs.items():
                    write_new(output, content)
                print(f"Extracted verified-format {meta['kernel_arch']} stock components into {args.extract}")
            print(json.dumps(meta, indent=2))
            return 0
        if not all((args.kernel, args.ramdisk, args.partition_size, args.output)):
            p.error("packing requires --kernel, --ramdisk, --partition-size and --output; separate-DT stock images also require --dt-image")
        metadata_path = args.output.with_suffix(args.output.suffix + ".json")
        check_output_paths([args.output, metadata_path], [path for path in (args.stock_boot, args.kernel, args.ramdisk, args.dt_image) if path is not None])
        image, meta = build_image(stock, args.kernel.read_bytes(), args.ramdisk.read_bytes(),
                                 args.dt_image.read_bytes() if args.dt_image else b"", args.partition_size, args.cmdline)
        write_atomic(args.output, image)
        write_atomic(metadata_path, (json.dumps(meta, indent=2) + "\n").encode())
        print(f"Created {args.output}: {len(image)} bytes, {meta['kernel_arch']}, stock load addresses, {meta['dt_layout']}, no MTK wrappers")
        return 0
    except (OSError, ValueError) as exc:
        p.exit(1, f"boot image failed: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
