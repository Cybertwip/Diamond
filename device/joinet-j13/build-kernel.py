#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Build a J13 development zImage from an explicitly supplied Actions 3.4 BSP."""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "alcatel-9006w"))
from safe_output import check_output_paths, write_atomic


def symbols(text: str) -> dict[str, str]:
    result = {}
    for line in text.splitlines():
        if match := re.fullmatch(r"(CONFIG_\w+)=(.+)", line):
            name, value = match.groups()
        elif match := re.fullmatch(r"# (CONFIG_\w+) is not set", line):
            name, value = match[1], "n"
        elif not line.strip() or line.startswith("#"):
            continue
        else:
            raise ValueError("expected a Linux kernel .config")
        if name in result:
            raise ValueError(f"duplicate kernel config setting {name}")
        result[name] = value
    return result


def merge(stock: str, ramdisk: Path, touch_fallback: bool = False) -> tuple[str, dict[str, str]]:
    base = symbols(stock)
    if (base.get("CONFIG_ARM") != "y" or base.get("CONFIG_CPU_V7") != "y"
            or base.get("CONFIG_ARM64") == "y" or base.get("CONFIG_CPU_BIG_ENDIAN") == "y"):
        raise ValueError("the running J13 config must select little-endian ARMv7")
    platform = {k: v for k, v in base.items() if v == "y" and re.match(
        r"CONFIG_(ARCH|MACH)_(LEOPARD|ACTIONS|ATM70|GS702|OWL|Q88)", k)}
    if not platform:
        raise ValueError("no Actions platform selected in kernel configuration")
    if not re.fullmatch(r"[/A-Za-z0-9_.+-]+", str(ramdisk)):
        raise ValueError("the legacy initramfs tool requires a simple build path")
    additions = symbols((HERE / "kernel/ramdisk.config").read_text())
    if touch_fallback:
        additions.update(CONFIG_I2C_CHARDEV="y", CONFIG_INPUT_MISC="y", CONFIG_INPUT_UINPUT="y")
    additions["CONFIG_INITRAMFS_SOURCE"] = f'"{ramdisk}"'
    # Let Kconfig select the gzip choice even if Android used another compressor.
    values = {k: v for k, v in base.items() if not k.startswith("CONFIG_INITRAMFS_COMPRESSION_")}
    values.update(additions)
    lines = [f"# {k} is not set" if v == "n" else f"{k}={v}" for k, v in values.items()]
    required = {**platform, **additions, "CONFIG_ARM": "y", "CONFIG_CPU_V7": "y"}
    return "\n".join(lines) + "\n", required


def verify_config(text: str, required: dict[str, str]) -> None:
    actual = symbols(text)
    incorrect = [k for k, v in required.items() if actual.get(k) != v]
    if incorrect:
        raise ValueError("the BSP dropped required kernel settings: " + ", ".join(incorrect))


def verify_image(data: bytes) -> None:
    # ARM32 zImage magic, start and end fields from arch/arm/boot/compressed/head.S.
    if len(data) < 48:
        raise ValueError("truncated ARM zImage")
    magic, start, end = struct.unpack_from("<III", data, 0x24)
    if magic != 0x016F2818 or end <= start or end - start > len(data):
        raise ValueError("invalid ARM32 zImage header")


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def build(args) -> None:
    if not args.source or not args.config:
        raise ValueError("set J13_KERNEL_SOURCE to the trusted Actions BSP and J13_KERNEL_CONFIG to the tablet's .config")
    source = Path(args.source).resolve(strict=True)
    config = Path(args.config).resolve(strict=True)
    kernel = (source / "Makefile").read_text()
    if not (source / "arch/arm").is_dir() or not all(
            re.search(rf"^{key}\s*=\s*{value}\s*$", kernel, re.M)
            for key, value in (("VERSION", 3), ("PATCHLEVEL", 4))):
        raise ValueError("supply the board-matched Linux 3.4 ARM BSP")
    if not config.is_file() or config.stat().st_size > 2 * 1024 * 1024:
        raise ValueError("invalid stock config")
    original = config.read_bytes()
    packed = args.ramdisk.read_bytes()
    receipt = json.loads(Path(str(args.ramdisk) + ".json").read_text())
    if (receipt.get("board") != "joinet-j13" or receipt.get("architecture") != "arm"
            or receipt.get("sha256") != digest(packed)):
        raise ValueError("expected a matching J13 ARMv7 ramdisk receipt")
    if receipt.get("stock_boot_sha256"):
        raise ValueError("do not use captured modules with a locally compiled BSP")
    raw = gzip.decompress(packed)
    if not raw.startswith(b"070701"):
        raise ValueError("expected a newc initramfs")
    output = args.output.resolve()
    products = [output / name for name in ("zImage", "kernel.config", "kernel.json")]
    stage = args.stage.resolve()
    if any(path.is_relative_to(root) for root in (source, HERE.parent) for path in (stage, output)):
        raise ValueError("build outside the source tree")
    check_output_paths(products, [config, args.ramdisk, source, HERE.parent])
    stage.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    for var in ("MAKEFLAGS", "MAKELEVEL", "MFLAGS", "KCONFIG_CONFIG", "KBUILD_OUTPUT"):
        env.pop(var, None)
    # An empty O= directory prevents stale board files or zImages from passing checks.
    with tempfile.TemporaryDirectory(dir=stage, prefix="bsp-") as tmp:
        work = Path(tmp)
        cpio = work / "j13.cpio"
        cpio.write_bytes(raw)
        merged, required = merge(original.decode(), cpio, receipt.get("touch_fallback", False))
        (work / ".config").write_text(merged)
        command = [args.make, "-C", str(source), f"O={work}", "ARCH=arm", f"CROSS_COMPILE={args.cross_compile}"]
        subprocess.run(command + ["oldnoconfig"], env=env, check=True)
        verified = (work / ".config").read_bytes()
        verify_config(verified.decode(), required)
        subprocess.run(command + [f"-j{args.jobs}", "zImage"], env=env, check=True)
        image = (work / "arch/arm/boot/zImage").read_bytes()
        verify_image(image)
        if gzip.decompress((work / "usr/initramfs_data.cpio.gz").read_bytes()) != raw:
            raise ValueError("the BSP built a different initramfs")
        report = {
            "schema": "diamond.j13-kernel.v1", "board": "joinet-j13", "architecture": "arm",
            "stock_config_sha256": digest(original), "kernel_config_sha256": digest(verified),
            "zImage_sha256": digest(image), "embedded_cpio_sha256": digest(raw),
            "hardware_tested": False, "flash_enabled": False,
        }
        write_atomic(products[0], image)
        write_atomic(products[1], verified)
        write_atomic(products[2], (json.dumps(report, sort_keys=True, indent=2) + "\n").encode())
    print(f"Built {products[0]} with J13 ramdisk. Boot container and installation unverified.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True)
    parser.add_argument("--config", required=True)
    parser.add_argument("--ramdisk", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--stage", type=Path, required=True)
    parser.add_argument("--make", default="make")
    parser.add_argument("--cross-compile", default=os.getenv("CROSS_COMPILE", "arm-linux-gnueabihf-"))
    parser.add_argument("--jobs", type=int, default=min(8, os.cpu_count() or 1))
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error("jobs must be positive")
    try:
        build(args)
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        parser.exit(1, f"J13 kernel build failed: {error}\n")


if __name__ == "__main__":
    main()
