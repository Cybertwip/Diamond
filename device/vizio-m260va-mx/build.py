#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Build a native ARM926 prototype. This program targets QEMU only."""
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "diamond-virtual"))
from guest import ROOT, publish


def ascii_font():
    # Select the 18x27 ASCII atlas already used by the touch dashboard.
    atlas = (HERE.parent / "j36-ultra/assets/ui/font.a8").read_bytes()
    if len(atlas) != 1024 * 1024:
        raise ValueError("Unexpected Diamond font dimensions")
    glyphs = bytearray()
    for index in range(95):
        x, y = 1 + 20 * (index % 51), 964 + 29 * (index // 51)
        for row in range(y, y+27):
            start = row*1024+x
            glyphs.extend(atlas[start:start+18])
    return glyphs


def build():
    stage = ROOT / "build/stage" / HERE.name
    stage.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=stage) as temp:
        tmp = Path(temp)
        (tmp / "ascii.a8").write_bytes(ascii_font())
        elf, binary = "diamond-virt.elf", "diamond-virt.bin"
        subprocess.run([
            "arm-none-eabi-gcc", "-mcpu=arm926ej-s", "-marm", "-mfloat-abi=soft",
            "-std=c11", "-Os", "-Wall", "-Wextra", "-Werror", "-ffreestanding", "-nostdlib",
            "-fno-unwind-tables", "-fno-stack-protector", "-Wl,--build-id=none,-z,noexecstack",
            "-T", HERE / "virtual.ld", HERE / "start.S", HERE / "versatilepb.c",
            HERE / "dashboard.c", HERE / "hardware.c", "-lc", "-lgcc", "-o", elf,
        ], cwd=tmp, check=True)
        subprocess.run(["arm-none-eabi-objcopy", "-O", "binary", elf, binary], cwd=tmp, check=True)
        files = {name: (tmp / name).read_bytes() for name in (binary, elf)}
        files["LICENSE_DEJAVU"] = (HERE.parent / "j36-ultra/assets/ui/LICENSE_DEJAVU").read_bytes()
        publish(ROOT / "build/package/armv5te" / HERE.name, files, {
            "schema": "diamond.tv.emulator.v1", "machine": "versatilepb",
            "cpu": "arm926", "architecture": "armv5te", "ram_mib": 64,
            "flashable": False, "board": HERE.name, "entry": elf,
        })
        print(f"QEMU-only binary: {len(files[binary])} bytes. Never copy this binary to the TV.")


if __name__ == "__main__":
    try:
        build()
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        sys.exit(f"Native TV build failed: {exc}")
