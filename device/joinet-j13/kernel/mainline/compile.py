#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Linux worker for the standalone GS702C kernel, also run inside Multipass."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
COMMON = HERE.parents[2] / "common"
sys.path.extend([str(COMMON), str(COMMON / "hyperram")])
import kernel_source
from install import install


def overlay(source):
    machine = source / "arch/arm/mach-actions"
    make = machine / "Makefile"
    target = machine / "diamond-j13.c"
    if any(p.is_symlink() or p.resolve() != p for p in (make, target)):
        raise ValueError("unexpected J13 machine source path")
    text = make.read_text()
    rule = "obj-y += diamond-j13.o"
    if target.exists() and "DT_MACHINE_START(DIAMOND_J13," not in target.read_text():
        raise ValueError("unrelated machine file at " + str(target))
    if rule not in text.splitlines() and "diamond-j13" in text:
        raise ValueError("unrecognized J13 machine rule")
    payload = (HERE / target.name).read_bytes()
    if not target.exists() or target.read_bytes() != payload:
        target.write_bytes(payload)
    if rule not in text.splitlines():
        make.write_text(text.rstrip() + "\n" + rule + "\n")
    return install(source)


def build(args):
    work = args.work.resolve()
    selection = kernel_source.prepare(work.parent / "kernel-cache", work / "kernel-sources",
                                      url=args.url, branch=args.branch)
    src = Path(selection["source_directory"])
    overlays = overlay(src)
    out = work / "out"
    out.mkdir(exist_ok=True)
    env = os.environ.copy()
    for key in ("MAKEFLAGS", "MFLAGS", "MAKELEVEL", "KCONFIG_CONFIG", "KBUILD_OUTPUT", "KCONFIG_ALLCONFIG"):
        env.pop(key, None)
    env.update(KBUILD_BUILD_USER="diamond", KBUILD_BUILD_HOST="joinet-j13",
               KBUILD_BUILD_TIMESTAMP=subprocess.check_output(
                   ["git", "-C", src, "log", "-1", "--format=%cD"], text=True).strip())
    command = ["make", "-s", "-C", src, f"O={out}", "ARCH=arm",
               f"CROSS_COMPILE={args.cross_compile}", f"-j{args.jobs}"]
    subprocess.run(command + [f"KCONFIG_ALLCONFIG={HERE / 'diamond.config'}", "allnoconfig"],
                   env=env, check=True)
    required = ("ARCH_ACTIONS", "ARM_GIC", "OWL_TIMER", "AUTO_ZRELADDR", "ARM_APPENDED_DTB",
                "KUSER_HELPERS", "ARM_THUMB", "COMPAT_32BIT_TIME", "AEABI", "VFP",
                "BLK_DEV_INITRD", "BINFMT_ELF", "BINFMT_SCRIPT", "DEVTMPFS", "TMPFS",
                "FB_SIMPLE", "FB_DEVICE", "SWAP", "DIAMOND_RAM64", "ZSMALLOC")
    config = (out / ".config").read_text().splitlines()
    missing = [flag for flag in required if f"CONFIG_{flag}=y" not in config]
    if missing:
        raise ValueError("J13 kernel missing built-in options: " + ", ".join(missing))
    dts = (HERE / "joinet-j13.dts").read_text().replace("J13_INITRD_END", hex(0x1000000 + args.size))
    subprocess.run(["dtc", "-I", "dts", "-O", "dtb", "-o", out / "joinet-j13.dtb", "-"],
                   input=dts, text=True, check=True)
    subprocess.run(command + ["zImage"], env=env, check=True)
    symbols = {line.split()[-1] for line in (out / "System.map").read_text().splitlines() if line}
    if not {"j13_reserve", "ram64_init"}.issubset(symbols):
        raise ValueError("missing J13 machine or RAM64 in the linked kernel")
    if (out / "arch/arm/boot/Image").stat().st_size > 0x1000000 - 0x8000:
        raise ValueError("decompressed J13 kernel would overlap the ramdisk")
    report = {key: selection[key] for key in ("url", "branch", "commit", "version")}
    (out / "source.json").write_text(json.dumps(dict(report, ram64=overlays), indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--size", type=int, required=True)
    parser.add_argument("--jobs", type=int, required=True)
    parser.add_argument("--url", default=kernel_source.DEFAULT_URL)
    parser.add_argument("--branch", default=kernel_source.DEFAULT_BRANCH)
    parser.add_argument("--cross-compile", default="arm-linux-gnueabihf-")
    args = parser.parse_args()
    if not 0 < args.size <= 0x1000000 or not 1 <= args.jobs <= 128:
        parser.error("invalid J13 initramfs size or job count")
    args.work.mkdir(parents=True, exist_ok=True)
    with (args.work / "kernel.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        build(args)
