#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Build an explicitly selected vendor ARM/ARM64 kernel and package 9006W boot."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path

from boot_image import build_image, parse_stock
from safe_output import check_output_paths, write_atomic

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]


def config_values(text: str) -> dict[str, str]:
    values = {}
    for line in text.splitlines():
        match = re.fullmatch(r"(CONFIG_\w+)=(.*)", line)
        disabled = re.fullmatch(r"# (CONFIG_\w+) is not set", line)
        if match:
            values[match[1]] = match[2]
        elif disabled:
            values[disabled[1]] = "n"
    return values


def merge_config(config: Path, fragment: Path) -> dict[str, str]:
    desired = config_values(fragment.read_text())
    old = config.read_text().splitlines()
    new = []
    for line in old:
        key = line.split("=", 1)[0] if line.startswith("CONFIG_") else line[2:].split(" ", 1)[0] if line.startswith("# CONFIG_") else ""
        if key not in desired:
            new.append(line)
    new.extend(f"{key}={value}" if value != "n" else f"# {key} is not set" for key, value in desired.items())
    config.write_text("\n".join(new) + "\n")
    return desired


def run(command: list[str]) -> None:
    print("+ " + " ".join(command), flush=True)
    subprocess.run(command, check=True)


def build_kernel(args, stage: Path) -> Path:
    source = args.kernel_source.resolve(strict=True)
    if not (source / "Makefile").is_file() or not (source / f"arch/{args.arch}/configs" / args.defconfig).is_file():
        raise ValueError(f"exact kernel source/defconfig not found: {source}/arch/{args.arch}/configs/{args.defconfig}")
    if "/" in args.defconfig or ".." in args.defconfig:
        raise ValueError("--defconfig must be a single target name")
    out = stage / "kernel"
    out.mkdir(parents=True, exist_ok=True)
    command = [args.make, "-C", str(source), f"O={out}", f"ARCH={args.arch}", f"CROSS_COMPILE={args.cross_compile}"]
    if args.cc:
        command.append(f"CC={args.cc}")
    run(command + [args.defconfig])
    desired = merge_config(out / ".config", HERE / "linux/mixos.config")
    run(command + ["olddefconfig"])
    actual = config_values((out / ".config").read_text())
    rejected = [f"{key}={value} (got {actual.get(key, 'unset')})" for key, value in desired.items() if actual.get(key) != value]
    if rejected:
        raise ValueError("kernel cannot satisfy runtime configuration:\n  " + "\n  ".join(rejected))
    expected_arch = "CONFIG_ARM64" if args.arch == "arm64" else "CONFIG_ARM"
    if actual.get(expected_arch) != "y":
        raise ValueError(f"vendor defconfig did not select {expected_arch}")
    mapping = json.loads((HERE / "linux/driver-map.json").read_text())
    report = {}
    for feature, info in mapping.items():
        if not isinstance(info, dict):
            continue
        report[feature] = {key: actual.get(key, "n/unavailable") for key in info["candidates"]}
    (stage / "driver-config-report.json").write_text(json.dumps(report, indent=2) + "\n")
    print("Board driver selections are recorded in driver-config-report.json; source defconfig remains authoritative.")
    image_target = args.kernel_target or ("Image" if args.arch == "arm64" else "zImage")
    targets = [image_target, "modules"] + args.dtb_target
    for target in targets:
        if not re.fullmatch(r"[A-Za-z0-9_./+-]+", target) or target.startswith(("-", "/")) or ".." in target:
            raise ValueError(f"invalid kernel target: {target}")
    run(command + [f"-j{args.jobs}"] + targets)
    run(command + ["modules_install", f"INSTALL_MOD_PATH={stage / 'modules'}", "INSTALL_MOD_STRIP=1"])
    image = out / f"arch/{args.arch}/boot" / image_target
    if not image.is_file():
        raise ValueError(f"kernel build did not produce {image}")
    (stage / "kernel.config").write_bytes((out / ".config").read_bytes())
    return image


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument("--kernel-source", type=Path, help="Exact device vendor kernel checkout")
    group.add_argument("--kernel-image", type=Path, help="Previously built ARM zImage or uncompressed ARM64 Image, optionally with appended DTB")
    p.add_argument("--kernel-only", action="store_true")
    p.add_argument("--arch", choices=("arm", "arm64"), help="Required for source builds; select from actual running kernel, not Android userspace ABI")
    p.add_argument("--kernel-target", choices=("Image", "Image-dtb", "zImage", "zImage-dtb"), help="Exact vendor kernel image target")
    p.add_argument("--defconfig", default="cyanogenmod_9006W_defconfig")
    p.add_argument("--cross-compile", default=os.environ.get("CROSS_COMPILE"))
    p.add_argument("--cc", help="Explicit compiler executable, e.g. clang for a compatible kernel")
    p.add_argument("--make", default="make")
    p.add_argument("--jobs", type=int, default=max(1, os.cpu_count() or 1))
    p.add_argument("--dtb-target", action="append", default=[], help="Exact kernel make target for the board DTB; repeatable")
    p.add_argument("--stock-boot", type=Path)
    p.add_argument("--ramdisk", type=Path)
    p.add_argument("--dt-image", type=Path, help="Matching QCDT for separate-DT stock headers, or a raw .dtb for appended layout")
    p.add_argument("--partition-size", type=lambda x: int(x, 0), help="Verified boot partition byte capacity")
    p.add_argument("--cmdline", help="Complete cmdline override; default preserves stock command line")
    p.add_argument("--output", type=Path, default=REPO / "build/package/alcatel-9006w/boot.img")
    p.add_argument("--stage", type=Path, default=REPO / "build/stage/alcatel-9006w")
    args = p.parse_args()
    if args.kernel_source and not args.arch:
        p.error("source builds require --arch arm|arm64, based on the actual device kernel")
    if not args.cross_compile:
        args.cross_compile = "aarch64-linux-gnu-" if args.arch == "arm64" else "arm-linux-gnueabi-"
    if args.jobs < 1:
        p.error("--jobs must be positive")
    if not args.kernel_only and not all((args.stock_boot, args.ramdisk, args.partition_size)):
        p.error("image build requires --stock-boot, --ramdisk and --partition-size (plus --dt-image for separate DT); use --kernel-only for kernel build")
    try:
        stage = args.stage.resolve()
        metadata_path = args.output.with_suffix(args.output.suffix + ".json")
        inputs = [path for path in (args.stock_boot, args.ramdisk, args.dt_image, args.kernel_image, args.kernel_source) if path is not None]
        if not args.kernel_only:
            check_output_paths([args.output, metadata_path], inputs)
        stage.mkdir(parents=True, exist_ok=True)
        kernel = build_kernel(args, stage) if args.kernel_source else args.kernel_image.resolve(strict=True)
        if args.kernel_only:
            print(f"Kernel ready: {kernel}")
            return 0
        check_output_paths([args.output, metadata_path], inputs + [kernel])
        image, meta = build_image(args.stock_boot.read_bytes(), kernel.read_bytes(), args.ramdisk.read_bytes(),
                                 args.dt_image.read_bytes() if args.dt_image else b"", args.partition_size, args.cmdline)
        meta["inputs"] = {"kernel": str(kernel), "ramdisk": str(args.ramdisk), "dt_image": str(args.dt_image),
                          "stock_boot_sha256": hashlib.sha256(args.stock_boot.read_bytes()).hexdigest()}
        write_atomic(args.output, image)
        write_atomic(metadata_path, (json.dumps(meta, indent=2) + "\n").encode())
        print(f"Created {args.output} ({len(image)} bytes). Hardware boot acceptance has not been tested.")
        return 0
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        p.exit(1, f"9006W build failed: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
