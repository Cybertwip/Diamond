#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Fit the ARM926 launcher to the VA backup and test its inner TPV record."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

import package
import port
import softboot
import stock
import tpv
import update

HERE = port.HERE
REPORT = stock.REPORT.parent / "warm"
OUTPUT = port.ROOT / "build/stage/armv5te" / HERE.name / "warm"
RECORD = "diamond.tpv-records"
GCC = ["arm-none-eabi-gcc", *port.ARM, "-Os", "-ffreestanding", "-nostartfiles",
       "-ffunction-sections", "-fdata-sections", "-Wl,--build-id=none,-z,noexecstack,--gc-sections",
       *port.CHECKS]


def link(folder, pieces):
    image = (package.OUTPUT / update.NAME).read_bytes()
    payload = update.linux_payload(pieces["zImage"], pieces[package.DTB], pieces[package.INITRD])
    if image[:8] != b"DMLX0001" or image[128:] != payload:
        raise ValueError("Build the matching Linux RAM update with make vizio-ram-update")
    (folder / update.NAME).write_bytes(image)
    port.run(folder, *GCC, "-T", HERE / "warm.ld", HERE / "warm.S", HERE / "warm.c",
             port.PACKAGE / "libdiamond-mt5387.a", "-lc", "-lgcc", "-lnosys", "-o", "warm.elf")
    symbols = subprocess.check_output(["arm-none-eabi-nm", "--defined-only", folder / "warm.elf"],
                                      text=True).splitlines()
    required = {"mt5387_start", "mt5387_usb_host", "tv_usb_update", "dashboard", "tv_linux_verify",
                "mt5387_prepare_linux", "tv_linux_jump"}
    missing = required.difference(line.split()[-1] for line in symbols if line.strip())
    if missing:
        raise ValueError(f"Missing board functions in warm image: {sorted(missing)}")
    port.run(folder, "arm-none-eabi-objcopy", "-O", "binary", "warm.elf", "warm.raw")
    return (folder / "warm.raw").read_bytes()


def check_boot(folder, *, startup=False):
    """Use the same recovered image for both entry conventions."""
    if startup:
        # The real board tree cannot drive Versatile/PB peripherals. Check
        # the first zImage instruction and ARM Linux argument registers.
        flags = ["-DTEST_X935"]
        extra = ["-device", "loader,file=x935.raw,addr=0xd00000,force-raw=on",
                 "-d", "in_asm,cpu", "-dfilter", "0x02000000+4", "-D", "entry.trace"]
    else:
        flags = []
        extra = ["-device", "loader,file=fixture.dtb,addr=0x03400000,force-raw=on"]
    port.run(folder, *GCC, *flags, "-Wl,-Ttext=0x00c00000", HERE / "test_warm.c",
             HERE / "linux_jump.S", "-lc", "-lgcc", "-lnosys", "-o", "caller.elf")
    cmd = ["qemu-system-arm", "-M", "versatilepb", "-cpu", "arm926", "-m", "64",
           "-nodefaults", "-no-reboot", "-nic", "none", "-audio", "none",
           "-display", "none", "-monitor", "none", "-serial", "stdio", "-kernel", "caller.elf",
           "-device", "loader,file=recovered.raw,addr=0x10000,force-raw=on", *extra]
    log = REPORT / ("startup.log" if startup else "serial.log")
    with log.open("wb") as stream:
        proc = subprocess.Popen(cmd, cwd=folder, stdout=stream, stderr=subprocess.STDOUT)
        try:
            end = time.monotonic() + 30
            while time.monotonic() < end and proc.poll() is None:
                serial = log.read_text(errors="replace")
                if "failed" in serial or "Kernel panic" in serial:
                    break
                if startup and "X935 startup scan and filename checks passed" in serial:
                    trace = (folder / "entry.trace").read_text()
                    if ("0x02000000:" in trace and
                            "R00=00000000 R01=ffffffff R02=02500000" in trace):
                        print("X935 scan defaults, filename filter and headless zImage entry passed")
                        return
                elif "MT5387 tree prepared" in serial and "Diamond Linux PID 1 ready, kernel " in serial:
                    print(serial.split("Run /init as init process")[-1].strip())
                    return
                time.sleep(.1)
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=5)
    raise ValueError(f"Recovered program failed its boot check. See {log}")


def main():
    data = stock.DEFAULT_INPUT.read_bytes()
    info, original = stock.parse_backup(data)
    if info["project"] != "5387DTD_TPVLST_P_atdna":
        raise ValueError("Unexpected VA project")
    pieces, meta = softboot.inputs(True, True, (package.DTB, package.INITRD))
    REPORT.mkdir(parents=True, exist_ok=True)
    OUTPUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=OUTPUT) as tmp:
        folder = Path(tmp)
        raw = link(folder, pieces)
        candidate = folder / RECORD
        candidate.write_bytes(stock.warm_record(original, raw))
        record, = tpv.records(candidate.read_bytes())
        component = record.payload()
        recovered = stock.decode_p935(component)
        if record.tag != b"firm" or recovered != raw:
            raise ValueError("The recovered P935 program differs from the ARM926 build")
        layout = stock.fit_report(data, original, component)
        print(f"P935 {len(component)} bytes, {layout['rounded_bytes']} block-aligned, "
              f"{layout['erased_tail_bytes']} erased bytes before resources, "
              f"fits erased tail: {layout['fits_erased_tail']}", flush=True)
        (folder / "recovered.raw").write_bytes(recovered)
        softboot.prepare_versatile(folder / "fixture.dtb", pieces["versatile-pb.dtb"],
                                   0x02600000, len(pieces[package.INITRD]))
        check_boot(folder)
        startup = info["loader"]["decoded_sha256"] == stock.VA_LOADER_SHA256
        if startup:
            (folder / "x935.raw").write_bytes(stock.decode_loader(data))
            check_boot(folder, startup=True)
        report = {"board": HERE.name, "source_sha256": info["sha256"], "project": info["project"],
                  "kernel": meta["linux"], "layout": layout, "load_address": 0x10000,
                  "program_bytes": len(raw), "program_sha256": hashlib.sha256(raw).hexdigest(),
                  "record_sha256": softboot.sha256(candidate), "record_bytes": candidate.stat().st_size,
                  "round_trip": "identical", "usb_envelope": False, "flashable": False,
                  "startup_test": ("X935 config and filename helpers, simulated blx r0, "
                                   "headless zImage entry" if startup else "unknown loader, skipped"),
                  "test": "Diamond warm ABI, 1366x768 simulated display, ARM926 Versatile/PB, PID 1",
                  "note": "Unverified hardware startup and TPV USB envelope. Do not flash."}
        os.replace(candidate, OUTPUT / RECORD)
        (REPORT / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    print(f"Verified inner record at {(OUTPUT / RECORD).relative_to(port.ROOT)}")
    print(report["note"])


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        sys.exit(f"Vizio firmware fit failed: {exc}")
