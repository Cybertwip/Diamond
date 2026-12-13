#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Run a signed RAM boot and a simulated USB upgrade on QEMU Versatile/PB."""
import argparse
import hashlib
from pathlib import Path
import stat
import struct
import subprocess
import sys
import tempfile
import urllib.request

import port
import update
from guest import CPIO, ROOT, STAGE, publish, sha256

HERE = Path(__file__).resolve().parent
# Inputs pinned by QEMU tests/functional/arm/test_tuxrun.py.
BASE = "https://storage.tuxboot.com/buildroot/20241119/armv5/"
HASHES = {
    "zImage": "3931a3908dbcf0ec0fe292d035ffc4dfed95f797dedd4a59ccfcf7a46e6f92d4",
    "versatile-pb.dtb": "50988e69ef3f3b08bfb9146e8fe414129990029e8dfbed444953b7e14809530a",
}
PACKAGE = ROOT / "build/package/armv5te" / HERE.name / "linux-ram"
REPORT = ROOT / "build/reports/armv5te" / HERE.name / "linux-ram"


def fetch(name, offline):
    path = STAGE / "armv5" / name
    if not path.is_file() or sha256(path) != HASHES[name]:
        if offline:
            raise ValueError(f"Missing verified offline input {name}")
        with urllib.request.urlopen(BASE + name, timeout=75) as response:
            data = response.read(16 << 20)
        if hashlib.sha256(data).hexdigest() != HASHES[name]:
            raise ValueError(f"Invalid Tuxboot input {name}")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return path.read_bytes()


def fat16(package):
    """Build a disposable FAT16 image for a read-only QEMU USB drive."""
    if not 0 < len(package) <= 4 << 20:
        raise ValueError("Trial image exceeds QEMU staging area")
    disk = bytearray(16384*512)
    disk[:11] = b"\xeb\x3c\x90DIAMOND "
    struct.pack_into("<HBHBHHBHHH", disk, 11, 512, 1, 1, 2, 16, 16384, 0xf8, 64, 32, 2)
    disk[38] = 0x29
    disk[43:62] = b"DIAMOND    FAT16   "
    disk[510:512] = b"\x55\xaa"
    clusters = (len(package)+511)//512
    for start in (512, 65*512):
        chain = [0xfff8, 0xffff, *range(3, clusters+2), 0xffff]
        struct.pack_into(f"<{len(chain)}H", disk, start, *chain)
    root = 129*512
    struct.pack_into("<11sB14xHI", disk, root, b"DIAMOND CTW", 32, 2, len(package))
    disk[130*512:130*512+len(package)] = package
    return disk


def build(offline):
    kernel = fetch("zImage", offline)
    with tempfile.TemporaryDirectory(dir=STAGE) as tmp:
        folder = Path(tmp)

        def run(*args):
            port.run(folder, *args)

        gcc = ["arm-none-eabi-gcc", *port.ARM, "-Os", "-ffreestanding",
               "-ffunction-sections", "-fdata-sections"]
        link = ["-nostdlib", "-Wl,--build-id=none,-z,noexecstack,--gc-sections"]
        run(*gcc, *link, "-Wl,-Ttext=0x10000", HERE / "linux_init.S", "-o", "init")
        ramdisk = CPIO["pack_initramfs"]([
            ("dev", b"", stat.S_IFDIR | 0o755),
            ("init", (folder / "init").read_bytes(), stat.S_IFREG | 0o755),
        ])
        dt = folder / "versatile-pb.dtb"
        dt.write_bytes(fetch(dt.name, offline))
        run("fdtput", "-t", "x", dt, "/memory", "reg", "0", "4000000")
        run("fdtput", "-t", "s", dt, "/chosen", "bootargs",
            "console=ttyAMA0,115200 rdinit=/init panic=-1")
        run("fdtput", "-t", "x", dt, "/chosen", "linux,initrd-start", "3000000")
        run("fdtput", "-t", "x", dt, "/chosen", "linux,initrd-end", f"{0x3000000+len(ramdisk):x}")
        payload = update.linux_payload(kernel, dt.read_bytes(), ramdisk)
        key, public = port.test_key(folder)
        files = {}
        for name, ram_only in (("boot-test.ctw", True), ("upgrade-test.ctw", False)):
            files[name] = update.sign(payload, 2, key, public, board=b"qemu-versatile", ram_only=ram_only)
        cc = [*gcc, "-DTV_RAM_BOOT", *port.flags(folder)]
        run(*cc, "-c", *port.CRYPTO)
        run(*cc, *port.CHECKS, *link, "-T", HERE / "virtual.ld", HERE / "start.S",
            HERE / "ram_boot.c", HERE / "linux_jump.S", HERE / "usb_fat.c", HERE / "usb_update.c",
            HERE / "usb_storage.c", HERE / "versatile_usb.c",
            *sorted(folder.glob("*.o")), "-lc", "-lgcc", "-lnosys", "-o", "handoff.elf")
        files["handoff.elf"] = (folder / "handoff.elf").read_bytes()
        publish(PACKAGE, files, {"schema": "diamond.tv.linux-ram.v2", "flashable": False,
                                 "machine": "versatilepb", "board": "qemu-versatile",
                                 "cpu": "arm926", "ram_mib": 64, "sources": HASHES,
                                 "signing": "ephemeral test key", "media": "USB mass storage FAT16"})
        return files


def boot(offline):
    files = build(offline)
    REPORT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=STAGE) as tmp:
        folder = Path(tmp)
        (folder / "handoff.elf").write_bytes(files["handoff.elf"])
        cmd = ["qemu-system-arm", "-M", "versatilepb", "-cpu", "arm926", "-m", "64",
               "-nodefaults", "-no-reboot", "-display", "none", "-nic", "none", "-audio", "none",
               "-monitor", "none", "-serial", "stdio", "-kernel", "handoff.elf",
               "-device", "pci-ohci,id=hc,addr=0xc",
               "-drive", "file=media.fat,format=raw,if=none,id=stick,readonly=on",
               "-device", "usb-storage,bus=hc.0,port=1,drive=stick"]
        for name, marker, path in [
            ("boot-test.ctw", "Linux RAM package verified, no writes", REPORT),
            ("upgrade-test.ctw", "Linux test update verified in inactive RAM bank", REPORT / "trial"),
        ]:
            path.mkdir(parents=True, exist_ok=True)
            log = path / "serial.log"
            (folder / "media.fat").write_bytes(fat16(files[name]))
            with log.open("wb") as output:
                subprocess.run(cmd, cwd=folder, stdout=output, stderr=subprocess.STDOUT, timeout=65, check=True)
            serial = log.read_text(errors="replace")
            for expected in ("USB mass storage ready", marker, "Diamond RAM boot -> Linux ARMv5", "Linux version ",
                             "Diamond Linux PID 1 ready, kernel "):
                line = next((s for s in serial.splitlines() if expected in s), None)
                if not line:
                    raise ValueError(f"Missing {expected} in {log}")
                print(line[:96])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline", action="store_true")
    try:
        boot(parser.parse_args().offline)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(f"Linux RAM boot failed: {error}")
