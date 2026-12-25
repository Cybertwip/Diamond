#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Build the MT5387 and Versatile/PB ARM926 kernel in a dedicated worktree."""
import argparse
import json
import os
from pathlib import Path
import platform
import shlex
import stat
import subprocess
import sys
import tempfile

from build import HERE, ROOT, publish
from guest import CPIO
from port import ARM

COMMON = HERE.parent / "common"
SOURCE = HERE / "linux"
STAGE = ROOT / "build/stage/armv5te" / HERE.name / "kernel"
OUTPUTS = {
    "zImage": "out/arch/arm/boot/zImage",
    "versatile-pb.dtb": "out/arch/arm/boot/dts/arm/versatile-pb.dtb",
    "mt5387-vizio-m260va-mx.dtb": "out/mt5387-vizio-m260va-mx.dtb",
    "config": "out/.config",
    "source.json": "kernel.json",
}


def run(*args):
    subprocess.run(args, check=True)


def diagnostic_initramfs(*, qemu=False):
    """Show the release on the inherited console. Only QEMU requests a restart."""
    with tempfile.TemporaryDirectory() as tmp:
        init = Path(tmp) / "init"
        run("arm-none-eabi-gcc", *ARM, "-nostdlib", "-Wl,--build-id=none,-z,noexecstack,-Ttext=0x10000",
            *(["-DTV_RAM_BOOT"] if qemu else []), HERE / "linux_init.S", "-o", init)
        return CPIO["pack_initramfs"]([
            ("dev", b"", stat.S_IFDIR | 0o755),
            ("init", init.read_bytes(), stat.S_IFREG | 0o755),
        ])


def compile_kernel(work, jobs):
    work.mkdir(parents=True, exist_ok=True)
    with (work / "kernel.json.tmp").open("wb") as receipt:
        subprocess.run([sys.executable, COMMON / "kernel_source.py", "--cache", work.parent / "kernel-cache",
                        "--work-source", work / "kernel-sources"], stdout=receipt, check=True)
    os.replace(work / "kernel.json.tmp", work / "kernel.json")
    run("env", f"JOBS={jobs}", "bash", SOURCE / "build.sh", work)
    return {name: (work / relative).read_bytes() for name, relative in OUTPUTS.items()}


def multipass_kernel(machine, jobs, collect):
    sys.path.insert(0, str(COMMON))
    import multipass_host
    multipass_host.ensure_vm(machine, jobs)
    work = "/home/ubuntu/diamond-work/" + HERE.name
    if not collect:
        run("multipass", "exec", machine, "--", "mkdir", "-p", work + "/src")
        run("multipass", "transfer", COMMON / "kernel_source.py",
            *(COMMON / "hyperram" / name for name in
              ("install.py", "diamond_ram64.c", "ram64_codec.h", "backend_hyperram.c")),
            *sorted(p for p in SOURCE.iterdir() if p.is_file()), f"{machine}:{work}/src/")
        cmd = (f"cd {shlex.quote(work)} && python3 src/kernel_source.py --cache ../kernel-cache "
               "--work-source kernel-sources > kernel.json.tmp && mv kernel.json.tmp kernel.json && "
               f"JOBS={jobs} nice -n 8 bash src/build.sh .")
        run("multipass", "exec", machine, "--", "bash", "-ec", cmd)
    with tempfile.TemporaryDirectory() as tmp:
        files = {}
        for name, relative in OUTPUTS.items():
            dst = Path(tmp) / name
            run("multipass", "transfer", f"{machine}:{work}/{relative}", dst)
            files[name] = dst.read_bytes()
        return files


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vm", default=os.environ.get("DIAMOND_VM", "diamond"))
    parser.add_argument("--jobs", type=int, default=3)
    parser.add_argument("--collect", action="store_true", help="Retrieve an existing VM build")
    args = parser.parse_args()
    if args.jobs <= 0:
        parser.error("--jobs must be positive")
    if platform.system() == "Darwin" or args.collect:
        files = multipass_kernel(args.vm, args.jobs, args.collect)
    elif platform.system() == "Linux":
        files = compile_kernel(Path.home() / "diamond-work" / HERE.name, args.jobs)
    else:
        parser.error("Use Linux or the Diamond Multipass VM on macOS")
    receipt = json.loads(files.pop("source.json"))
    for symbol in ("ARCH_MT5387", "ARCH_VERSATILE", "CPU_ARM926T", "AEABI", "BLK_DEV_INITRD",
                   "FB_SIMPLE", "FRAMEBUFFER_CONSOLE", "VT_CONSOLE", "RD_GZIP",
                   "SWAP", "DIAMOND_RAM64", "ZSMALLOC"):
        if f"CONFIG_{symbol}=y".encode() not in files["config"].splitlines():
            raise ValueError(f"Expected CONFIG_{symbol}")
    for target in ("mt5387-vizio-m260va-mx.dtb", "versatile-pb.dtb"):
        if files[target][:4] != bytes.fromhex("d00dfeed"):
            raise ValueError(f"Missing device tree header for {target}")
    if files["zImage"][36:40] != bytes.fromhex("18286f01"):
        raise ValueError("Missing ARM zImage header")
    files["initramfs.cpio.gz"] = diagnostic_initramfs()
    publish(STAGE, files, {"schema": "diamond.tv.kernel.v1", "flashable": False, "cpu": "arm926",
                          "board": HERE.name, "upstream": receipt["url"], "commit": receipt["commit"],
                          "version": receipt["version"]})


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(f"MT5387 kernel build failed: {error}")
