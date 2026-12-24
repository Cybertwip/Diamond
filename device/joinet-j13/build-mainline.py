#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Build the ARMv7 J13 Linux port independently of the recovery package."""
import argparse
import gzip
import io
import json
import os
from pathlib import Path
import platform
import runpy
import struct
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
COMMON = HERE.parent / "common"
SOURCE = HERE / "kernel/mainline"
WORK = ROOT / "build/stage/diamond"
OUTPUT = ROOT / "build/package/arm/joinet-j13-mainline"
PRODUCTS = {"zImage": "arch/arm/boot/zImage", "joinet-j13.dtb": "joinet-j13.dtb",
            "kernel.config": ".config", "source.json": "source.json"}
sys.path.insert(0, str(COMMON))
import kernel_source
import multipass_host

boot = runpy.run_path(str(HERE / "build-boot.py"))
verify_image = runpy.run_path(str(HERE / "build-kernel.py"))["verify_image"]
digest = boot["digest"]


def unpack_ramdisk(path):
    packed = path.read_bytes()
    receipt = json.loads(Path(str(path) + ".json").read_text())
    if (receipt.get("schema") != "diamond.j13-initramfs.v1" or receipt.get("board") != "joinet-j13"
            or receipt.get("architecture") != "arm" or receipt.get("sha256") != digest(packed)
            or receipt.get("stock_boot_sha256", True) is not None
            or any(name.endswith(".ko") or name in ("etc/j13-modules", "etc/j13-drivers.tar.gz")
                   for name in receipt["files"])):
        raise ValueError("expected a standalone J13 ramdisk without stock modules")
    with gzip.GzipFile(fileobj=io.BytesIO(packed)) as archive:
        raw = archive.read(0x1000001)
    if (len(raw) != receipt["expanded_size_bytes"] or len(raw) > 0x1000000
            or not raw.startswith(b"070701") or b"TRAILER!!!\0" not in raw[-1024:]):
        raise ValueError("invalid J13 newc ramdisk or size")
    return raw


def build_kernel(args, size):
    options = ["--jobs", str(args.jobs), "--size", str(size), "--url", args.url,
               "--branch", args.branch, "--cross-compile", args.cross_compile]
    if platform.system() == "Linux":
        work = WORK / "joinet-j13"
        subprocess.run([sys.executable, "-B", SOURCE / "compile.py", "--work", work, *options], check=True)
        return {name: (work / "out" / rel).read_bytes() for name, rel in PRODUCTS.items()}
    if platform.system() != "Darwin":
        raise ValueError("build the J13 kernel on Linux or macOS with Multipass")
    with kernel_source._lock(WORK / "multipass-lifecycle.lock"):
        multipass_host.ensure_vm(args.vm, args.jobs)
    remote = "/home/ubuntu/diamond-work/joinet-j13"
    guest = ["multipass", "exec", args.vm, "--"]
    subprocess.run([*guest, "mkdir", "-p", remote + "/src"], check=True)
    tools = ["gcc-arm-linux-gnueabihf", "binutils-arm-linux-gnueabihf", "build-essential",
             "git", "bc", "flex", "bison", "libssl-dev", "libelf-dev", "device-tree-compiler"]
    if subprocess.run([*guest, "dpkg-query", "-W", *tools], capture_output=True).returncode:
        subprocess.run([*guest, "sudo", "apt-get", "update"], check=True)
        subprocess.run([*guest, "sudo", "apt-get", "install", "-y", *tools], check=True)
    inputs = [SOURCE / name for name in ("compile.py", "diamond.config", "diamond-j13.c", "joinet-j13.dts")]
    inputs += [COMMON / "kernel_source.py"]
    inputs += [COMMON / "hyperram" / name for name in
               ("install.py", "diamond_ram64.c", "ram64_codec.h", "backend_hyperram.c")]
    subprocess.run(["multipass", "transfer", *inputs, f"{args.vm}:{remote}/src/"], check=True)
    subprocess.run([*guest, "python3", "-B", remote + "/src/compile.py", "--work", remote, *options],
                   check=True)
    with tempfile.TemporaryDirectory(dir=WORK) as tmp:
        for name, rel in PRODUCTS.items():
            subprocess.run(["multipass", "transfer", f"{args.vm}:{remote}/out/{rel}", Path(tmp) / name],
                           check=True)
        return {name: (Path(tmp) / name).read_bytes() for name in PRODUCTS}


def pack(zimage, dtb, ramdisk):
    verify_image(zimage)
    if len(dtb) < 40 or struct.unpack_from(">II", dtb) != (0xd00dfeed, len(dtb)):
        raise ValueError("invalid J13 device tree")
    if b"joinet,j13\0" not in dtb or b"actions,gs702c\0" not in dtb:
        raise ValueError("device tree is not for the Joinet J13")
    kernel = zimage + dtb
    page = 2048
    header = bytearray(page)
    struct.pack_into("<8s10I", header, 0, boot["MAGIC"], len(kernel), 0x8000, len(ramdisk),
                     0x1000000, 0, 0, 0x100, page, 0, 0)
    header[576:608] = boot["android_id"](kernel, ramdisk)
    image = bytes(header) + b"".join(data.ljust(boot["align"](len(data), page), b"\0")
                                    for data in (kernel, ramdisk))
    if boot["unpack"](image) != (bytes(header), kernel, ramdisk):
        raise ValueError("J13 mainline boot container did not round-trip")
    return image


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ramdisk", type=Path, required=True)
    parser.add_argument("--vm", default=os.getenv("DIAMOND_VM", "diamond"))
    parser.add_argument("--jobs", type=int, default=os.getenv("DIAMOND_JOBS", min(os.cpu_count() or 1, 8)))
    parser.add_argument("--cross-compile", default=os.getenv("CROSS_COMPILE", "arm-linux-gnueabihf-"))
    parser.add_argument("--url", default=os.getenv("DIAMOND_KERNEL_URL") or kernel_source.DEFAULT_URL)
    parser.add_argument("--branch", default=os.getenv("DIAMOND_KERNEL_BRANCH") or kernel_source.DEFAULT_BRANCH)
    args = parser.parse_args()
    if not 1 <= args.jobs <= 128:
        parser.error("jobs must be between 1 and 128")
    with kernel_source._lock(WORK / "joinet-j13-mainline.lock"):
        raw = unpack_ramdisk(args.ramdisk)
        files = build_kernel(args, len(raw))
        files["boot.img"] = pack(files["zImage"], files["joinet-j13.dtb"], raw)
        manifest = {"schema": "diamond.j13-mainline.v1", "board": "joinet-j13", "architecture": "arm",
                    "hardware_tested": False, "flash_enabled": False, "kernel_format": "zImage+dtb",
                    "stock_modules": False, "ramdisk_sha256": digest(raw),
                    "sha256": {key: digest(value) for key, value in files.items()}}
        files["manifest.json"] = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode()
        for name, data in files.items():
            boot["write_atomic"](OUTPUT / name, data)
    print(f"Built J13 mainline development image in {OUTPUT}. Hardware boot is unverified.")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, EOFError, subprocess.CalledProcessError) as exc:
        sys.exit(f"J13 mainline build failed: {exc}")
