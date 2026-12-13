#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Run the ARM926 Linux handoff on a Versatile/PB using RAM only."""
import hashlib
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import urllib.request

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "diamond-virtual"))
from guest import CPIO, ROOT, STAGE, publish, sha256

# Inputs pinned by QEMU tests/functional/arm/test_tuxrun.py.
BASE = "https://storage.tuxboot.com/buildroot/20241119/armv5/"
HASHES = {
    "zImage": "3931a3908dbcf0ec0fe292d035ffc4dfed95f797dedd4a59ccfcf7a46e6f92d4",
    "versatile-pb.dtb": "50988e69ef3f3b08bfb9146e8fe414129990029e8dfbed444953b7e14809530a",
}
PACKAGE = ROOT / "build/package/armv5te" / HERE.name / "linux-ram"
REPORT = ROOT / "build/reports/armv5te" / HERE.name / "linux-ram"


def fetch(name):
    path = STAGE / "armv5" / name
    if not path.is_file() or sha256(path) != HASHES[name]:
        with urllib.request.urlopen(BASE + name, timeout=75) as response:
            data = response.read(16 << 20)
        if hashlib.sha256(data).hexdigest() != HASHES[name]:
            raise ValueError(f"Invalid Tuxboot input {name}")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return path.read_bytes()


def build():
    kernel = fetch("zImage")
    with tempfile.TemporaryDirectory(dir=STAGE) as tmp:
        folder = Path(tmp)
        def run(*args):
            subprocess.run(args, check=True, cwd=folder)

        cc = ["arm-none-eabi-gcc", "-mcpu=arm926ej-s", "-marm", "-mfloat-abi=soft",
              "-ffreestanding", "-nostdlib", "-Wl,--build-id=none,-z,noexecstack",
              "-Os", "-Wall", "-Wextra", "-Werror"]
        run(*cc, "-Wl,-Ttext=0x10000", HERE / "linux_init.S", "-o", "init")
        ramdisk = CPIO["pack_initramfs"]([
            ("dev", b"", stat.S_IFDIR | 0o755),
            ("init", (folder / "init").read_bytes(), stat.S_IFREG | 0o755),
        ])
        dt = folder / "versatile-pb.dtb"
        dt.write_bytes(fetch(dt.name))
        run("fdtput", "-t", "x", dt, "/memory", "reg", "0", "4000000")
        run("fdtput", "-t", "s", dt, "/chosen", "bootargs",
            "console=ttyAMA0,115200 rdinit=/init panic=-1")
        run("fdtput", "-t", "x", dt, "/chosen", "linux,initrd-start", "3000000")
        run("fdtput", "-t", "x", dt, "/chosen", "linux,initrd-end", f"{0x3000000+len(ramdisk):x}")
        if len(kernel) > 0xf00000 or dt.stat().st_size > 0x100000 or len(ramdisk) > 0x1000000:
            raise ValueError("RAM boot inputs exceed reserved ranges")
        run(*cc, "-DTV_RAM_BOOT", f"-DKERNEL_BYTES={len(kernel)}", f"-DFDT_BYTES={dt.stat().st_size}",
            "-T", HERE / "virtual.ld", HERE / "start.S", HERE / "ram_boot.c",
            HERE / "linux_jump.S", "-o", "handoff.elf")
        publish(PACKAGE, {"handoff.elf": (folder / "handoff.elf").read_bytes(),
                          "zImage": kernel, dt.name: dt.read_bytes(), "initramfs.cpio.gz": ramdisk},
                {"schema": "diamond.tv.linux-ram.v1", "flashable": False, "machine": "versatilepb",
                 "cpu": "arm926", "ram_mib": 64, "sources": HASHES})


def boot():
    build()
    REPORT.mkdir(parents=True, exist_ok=True)
    log = REPORT / "serial.log"
    cmd = ["qemu-system-arm", "-M", "versatilepb", "-cpu", "arm926", "-m", "64",
           "-nodefaults", "-no-reboot", "-display", "none", "-nic", "none", "-audio", "none",
           "-monitor", "none", "-serial", "stdio", "-kernel", "handoff.elf"]
    for name, address in [("zImage", 0x2000000), ("versatile-pb.dtb", 0x2f00000),
                          ("initramfs.cpio.gz", 0x3000000)]:
        cmd += ["-device", f"loader,file={name},addr={address:#x},force-raw=on"]
    with log.open("wb") as output:
        subprocess.run(cmd, cwd=PACKAGE, stdout=output, stderr=subprocess.STDOUT, timeout=65, check=True)
    serial = log.read_text(errors="replace")
    for marker in ("Diamond RAM boot -> Linux ARMv5", "Linux version ", "Diamond Linux PID 1 ready, kernel "):
        line = next((s for s in serial.splitlines() if marker in s), None)
        if not line:
            raise ValueError(f"Missing {marker} in {log}")
        print(line[:96])


if __name__ == "__main__":
    try:
        boot()
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(f"Linux RAM boot failed: {error}")
