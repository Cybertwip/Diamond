#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Run a signed RAM boot and a simulated USB upgrade on QEMU Versatile/PB."""
import argparse
import hashlib
import json
from pathlib import Path
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request

import port
import update
from kernel import STAGE as KERNEL_STAGE, diagnostic_initramfs
from guest import ROOT, STAGE, publish, sha256
from run import qmp

HERE = Path(__file__).resolve().parent
# Inputs pinned by QEMU tests/functional/arm/test_tuxrun.py.
BASE = "https://storage.tuxboot.com/buildroot/20241119/armv5/"
HASHES = {
    "zImage": "3931a3908dbcf0ec0fe292d035ffc4dfed95f797dedd4a59ccfcf7a46e6f92d4",
    "versatile-pb.dtb": "50988e69ef3f3b08bfb9146e8fe414129990029e8dfbed444953b7e14809530a",
}
PACKAGE = ROOT / "build/stage/armv5te" / HERE.name / "linux-ram"
REPORT = ROOT / "build/stage/reports/armv5te" / HERE.name / "linux-ram"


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


def inputs(offline, local, extra=()):
    if not local:
        return {name: fetch(name, offline) for name in HASHES}, {"sources": HASHES}
    manifest = json.loads((KERNEL_STAGE / "manifest.json").read_text())
    if (manifest.get("schema") != "diamond.tv.kernel.v1" or manifest.get("board") != HERE.name or
            manifest.get("cpu") != "arm926" or manifest.get("flashable") is not False):
        raise ValueError("Build the ARM926 kernel first with make vizio-kernel")
    files = {}
    for name in (*HASHES, *extra):
        data = (KERNEL_STAGE / name).read_bytes()
        if hashlib.sha256(data).hexdigest() != manifest["sha256"].get(name):
            raise ValueError(f"{name} differs from the MT5387 build")
        files[name] = data
    return files, {"sources": manifest["sha256"], "linux": manifest["version"],
                   "commit": manifest["commit"]}


def prepare_versatile(dt, original, rd_start, rd_size):
    dt.write_bytes(original)
    nodes = subprocess.check_output(["fdtget", "-l", dt, "/"], text=True).splitlines()
    memory = [name for name in nodes if name in ("memory", "memory@0")]
    if len(memory) != 1:
        raise ValueError("Expected a single Versatile RAM node")
    port.run(dt.parent, "fdtput", "-t", "x", dt, "/" + memory[0], "reg", "0", "4000000")
    port.run(dt.parent, "fdtput", "-t", "s", dt, "/chosen", "bootargs",
             "console=ttyAMA0,115200 rdinit=/init panic=-1")
    for field, address in (("start", rd_start), ("end", rd_start + rd_size)):
        port.run(dt.parent, "fdtput", "-t", "x", dt, "/chosen", "linux,initrd-" + field, f"{address:x}")


def build(offline, local):
    pieces, metadata = inputs(offline, local)
    STAGE.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=STAGE) as tmp:
        folder = Path(tmp)

        def run(*args):
            port.run(folder, *args)

        gcc = ["arm-none-eabi-gcc", *port.ARM, "-Os", "-ffreestanding",
               "-ffunction-sections", "-fdata-sections"]
        link = ["-nostdlib", "-Wl,--build-id=none,-z,noexecstack,--gc-sections"]
        ramdisk = diagnostic_initramfs(qemu=True)
        dt = folder / "versatile-pb.dtb"
        prepare_versatile(dt, pieces[dt.name], 0x03000000, len(ramdisk))
        payload = update.linux_payload(pieces["zImage"], dt.read_bytes(), ramdisk)
        key, public = port.test_key(folder)
        files = {}
        for name, ram_only in (("boot-test.ctw", True), ("upgrade-test.ctw", False)):
            files[name] = update.sign(payload, 2, key, public, board=b"qemu-versatile", ram_only=ram_only)
        (folder / "ascii.a8").write_bytes(port.ascii_font())
        cc = [*gcc, "-DTV_RAM_BOOT", *port.flags(folder)]
        run(*cc, "-c", *port.CRYPTO)
        run(*cc, *port.CHECKS, *link, "-T", HERE / "virtual.ld", HERE / "start.S",
            HERE / "ram_boot.c", HERE / "linux_jump.S", HERE / "usb_fat.c", HERE / "usb_update.c",
            HERE / "usb_storage.c", HERE / "versatile_usb.c", HERE / "versatilepb.c",
            HERE / "dashboard.c", HERE / "hardware.c",
            *sorted(folder.glob("*.o")), "-lc", "-lgcc", "-lnosys", "-o", "handoff.elf")
        files["handoff.elf"] = (folder / "handoff.elf").read_bytes()
        files["LICENSE_DEJAVU"] = (HERE.parent / "j36-ultra/assets/ui/LICENSE_DEJAVU").read_bytes()
        return files, metadata


CASES = {
    "boot-test.ctw": ("OK   Run Linux in RAM", "Linux RAM package verified, no writes", REPORT),
    "upgrade-test.ctw": ("Verified update.", "Linux test update verified in inactive RAM bank",
                         REPORT / "trial"),
}
SCHEMA = "diamond.tv.linux-ram.v3"


def drive_menu(proc, folder, path, prompt, stop_at_init=False):
    log = path / "serial.log"

    def wait_for(marker, offset=0):
        stop = time.monotonic() + 35
        while time.monotonic() < stop:
            if marker in log.read_bytes()[offset:].decode(errors="replace"):
                return
            if proc.poll() is not None:
                break
            time.sleep(.1)
        raise ValueError(f"Did not reach {marker}. See {log}")

    wait_for("HOME")
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(10)
        sock.connect(str(folder / "control.sock"))
        with sock.makefile("rwb", buffering=0) as stream:
            if "QMP" not in json.loads(stream.readline()):
                raise ValueError("Missing QMP greeting")
            qmp(stream, "qmp_capabilities")

            def press(key, marker=None):
                offset = log.stat().st_size
                qmp(stream, "send-key", keys=[{"type": "qcode", "data": key}], **{"hold-time": 55})
                if marker:
                    wait_for(marker, offset)
                time.sleep(.1)

            press("right", "HOME")
            press("ret", "SYSTEM")
            press("ret", prompt)
            # Cancel the first confirmation. Reopening System must require
            # another check, with no transfer or trial on the first press.
            press("esc", "HOME")
            press("ret", "SYSTEM")
            press("ret", prompt)
            qmp(stream, "screendump", filename=str(path / "confirmation.ppm"))
            press("ret")
            if stop_at_init:
                wait_for("Diamond Linux PID 1 ready, kernel ")
                qmp(stream, "quit")
    proc.wait(timeout=65)


def boot(files, name, interactive=False, *, verify_tv=False):
    if verify_tv:
        prompt = "OK   Run Linux in RAM"
        marker, path = "MT5387 RAM handoff prepared", REPORT / "signed"
    else:
        prompt, marker, path = CASES[name]
    path.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="diamond-tv-") as tmp:
        folder = Path(tmp)
        (folder / "handoff.elf").write_bytes(files["handoff.elf"])
        (folder / "media.fat").write_bytes(fat16(files[name]))
        cmd = ["qemu-system-arm", "-M", "versatilepb", "-cpu", "arm926", "-m", "64",
               "-nodefaults", "-no-reboot", "-nic", "none", "-audio", "none",
               "-monitor", "none", "-serial", "stdio", "-kernel", "handoff.elf",
               "-device", "pci-ohci,id=hc,addr=0xc",
               "-drive", "file=media.fat,format=raw,if=none,id=stick,readonly=on",
               "-device", "usb-storage,bus=hc.0,port=1,drive=stick"]
        if interactive:
            print("QEMU only. Open System, press Enter to check USB, then Enter to confirm or Esc to cancel.",
                  flush=True)
            subprocess.run([*cmd, "-name", "Diamond TV USB test"], cwd=folder, check=True)
            return
        log = path / "serial.log"
        with log.open("wb") as output:
            proc = subprocess.Popen([*cmd, "-display", "none", "-qmp", "unix:control.sock,server=on,wait=off"],
                                    cwd=folder, stdout=output, stderr=subprocess.STDOUT)
            try:
                drive_menu(proc, folder, path, prompt, stop_at_init=verify_tv)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
        serial = log.read_text(errors="replace")
        if proc.returncode or serial.count(prompt) != 2 or "Kernel panic" in serial:
            raise ValueError(f"USB confirmation or handoff failed. See {log}")
        for expected in ("USB mass storage ready", marker, "Diamond RAM boot -> Linux ARMv5",
                         "Linux version ", "Diamond Linux PID 1 ready, kernel "):
            line = next((s for s in serial.splitlines() if expected in s), None)
            if not line:
                raise ValueError(f"Missing {expected} in {log}")
            print(line[:96], flush=True)


def load_test(path):
    if path.name not in CASES or path.resolve() != (PACKAGE / path.name).resolve():
        raise ValueError(f"Use boot-test.ctw or upgrade-test.ctw from {PACKAGE}")
    manifest = json.loads((PACKAGE / "manifest.json").read_text())
    if manifest.get("schema") != SCHEMA or manifest.get("flashable") is not False:
        raise ValueError("Rebuild the QEMU packages with make test-vizio-linux")
    files = {}
    for name in (path.name, "handoff.elf"):
        data = (PACKAGE / name).read_bytes()
        if hashlib.sha256(data).hexdigest() != manifest["sha256"].get(name):
            raise ValueError(f"{name} does not match this emulator build")
        files[name] = data
    return files


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--usb", type=Path)
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("--local-kernel", action="store_true",
                        help="Boot the MT5387-enabled zImage with the Versatile/PB device tree")
    args = parser.parse_args()
    if args.usb:
        boot(load_test(args.usb), args.usb.name, interactive=not args.smoke)
        return
    files, metadata = build(args.offline, args.local_kernel)
    for name in CASES:
        boot(files, name)
    publish(PACKAGE, files, {"schema": SCHEMA, "flashable": False, "machine": "versatilepb",
                             "board": "qemu-versatile", "cpu": "arm926", "ram_mib": 64,
                             **metadata, "signing": "ephemeral test key",
                             "media": "USB mass storage FAT16"})


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(f"Linux RAM boot failed: {error}")
