#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Stage a RAM-only update for an existing Diamond loader, separate from stock USB files."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import time

import port
import softboot
import update

HERE = port.HERE
OUTPUT = port.ROOT / "build/stage/armv5te" / HERE.name / "post-install"
DTB = "mt5387-vizio-m260va-mx.dtb"
INITRD = "initramfs.cpio.gz"
sys.path.insert(0, str(HERE.parent / "common"))
from split_ctw import signing_key


def verifier(folder, pieces):
    """Link the physical-board verifier and handoff with QEMU I/O."""
    archive = port.PACKAGE / "libdiamond-mt5387.a"
    meta = json.loads((port.PACKAGE / "manifest.json").read_text())
    if (meta.get("board") != HERE.name or meta.get("cpu") != "arm926" or
            softboot.sha256(archive) != meta["sha256"].get(archive.name)):
        raise ValueError("Rebuild the MT5387 driver library")
    dt = folder / "versatile-pb.dtb"
    # Same placement as the verified board handoff, kernel base + TV_INITRD_OFFSET.
    softboot.prepare_versatile(dt, pieces[dt.name], 0x02600000, len(pieces[INITRD]))
    (folder / "fixture.S").write_text(
        '.section .rodata\n.global versatile_dtb, versatile_end\n'
        'versatile_dtb:\n.incbin "versatile-pb.dtb"\nversatile_end:\n'
        '.section .note.GNU-stack,"",%progbits\n')
    (folder / "ascii.a8").write_bytes(port.ascii_font())
    port.run(folder, "arm-none-eabi-gcc", *port.ARM, "-DTV_RAM_BOOT", "-Os", "-ffreestanding",
             *port.CHECKS, "-nostdlib", "-Wl,--build-id=none,-z,noexecstack,--gc-sections",
             "-T", HERE / "virtual.ld", HERE / "start.S", "fixture.S", HERE / "verify_usb.c",
             HERE / "versatile_usb.c", HERE / "versatilepb.c", HERE / "dashboard.c",
             archive, "-lc", "-lgcc", "-lnosys", "-o", "handoff.elf")
    return (folder / "handoff.elf").read_bytes()


def check_output():
    dest = OUTPUT / update.NAME
    if OUTPUT.is_symlink() or dest.is_symlink():
        raise ValueError("Expected a regular package directory and file")
    if not OUTPUT.exists():
        return dest
    for p in OUTPUT.iterdir():
        if p != dest or not p.is_file():
            raise ValueError(f"Unexpected file in the post-install staging directory: {p}")
    if dest.exists():
        with dest.open("rb") as stream:
            if stream.read(24) != b"DMLX0001" + update.BOARD.ljust(16, b"\0"):
                raise ValueError(f"Refusing to replace an unrelated file at {dest}")
    return dest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify-only", action="store_true", help="Check the staged Diamond-only file")
    parser.add_argument("--version", type=int, help="Positive 32-bit version, defaults to Unix seconds")
    args = parser.parse_args()
    dest = check_output()
    pieces, _ = softboot.inputs(True, True, (DTB, INITRD))
    payload = update.linux_payload(pieces["zImage"], pieces[DTB], pieces[INITRD])
    if args.verify_only:
        blob = dest.read_bytes()
        if blob[128:] != payload:
            raise ValueError("USB contents differ from the staged Vizio kernel build")
        version, = struct.unpack_from("<I", blob, 24)
    else:
        version = int(time.time()) if args.version is None else args.version
        if dest.exists():
            old = dest.read_bytes()
            if len(old) < 128 or struct.unpack_from("<I", old, 24)[0] >= version:
                raise ValueError("Refusing to overwrite a newer or equal RAM package")
        key = signing_key()
        if not key.is_file():
            raise ValueError("Diamond update signing is unavailable. Kernel and drivers remain in staging.")
        blob = update.sign(payload, version, key, update.PUBLIC, ram_only=True)

    port.STAGE.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=port.STAGE) as tmp:
        folder = Path(tmp)
        loader = verifier(folder, pieces)
        softboot.boot({"handoff.elf": loader, update.NAME: blob}, update.NAME, verify_tv=True)
        if not args.verify_only:
            staged = folder / update.NAME
            staged.write_bytes(blob)
            OUTPUT.mkdir(parents=True, exist_ok=True)
            os.replace(staged, check_output())
    if dest.read_bytes() != blob:
        raise ValueError("USB package readback failed")
    print(f"{dest.relative_to(port.ROOT)}  {len(blob)} bytes  version {version}")
    print("SHA-256", hashlib.sha256(blob).hexdigest())
    print("RAM diagnostic only. Requires a running Diamond loader. Stock Vizio cannot open this file.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        sys.exit(f"Vizio RAM package failed: {error}")
