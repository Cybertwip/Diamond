#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Build a direct-boot QEMU kernel and Diamond initramfs. No phone partitions."""
import argparse
import fcntl
import subprocess

from guest import ARCH, HERE, MODULES, PACKAGES, PIXI, ROOT, STAGE, debian, publish, ramdisk


def build(bits):
    arch = ARCH[bits]
    kernel = debian(arch, "kernel")
    entries = {f"lib/modules/{k}.ko": kernel[k] for k in MODULES}
    entries["etc/modules"] = ("\n".join(MODULES) + "\n").encode()
    entries["sbin/diamond-app"] = PIXI / "runtime/diamond-app.sh"
    entries["etc/dhcp"] = HERE / "dhcp"
    files = {"vmlinuz": kernel["vmlinuz"],
             "initramfs.cpio.gz": ramdisk(arch, "diamond-virtual", HERE / "init", entries)}
    publish(ROOT / "build/package" / arch / "diamond-virtual", files, {
        "schema": "diamond.emulator.v1", "machine": "virt", "architecture": arch,
        "sources": PACKAGES[arch], "flashable": False,
    })


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--architecture", type=int, choices=ARCH, required=True)
    args = parser.parse_args()
    STAGE.mkdir(parents=True, exist_ok=True)
    try:
        with (STAGE / "build.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            build(args.architecture)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"Virtual board build failed: {exc}\n")
