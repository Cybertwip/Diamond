#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Fit the ARM926 launcher to the VA backup and test its inner TPV record."""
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

import package
import port
import softboot
import stock
import stock_usb
import tpv
import update
import vga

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
                "mt5387_prepare_linux", "tv_linux_jump", "stock_main", "mt5387_boot_display",
                "dashboard_boot_screen"}
    missing = required.difference(line.split()[-1] for line in symbols if line.strip())
    if missing:
        raise ValueError(f"Missing board functions in warm image: {sorted(missing)}")
    port.run(folder, "arm-none-eabi-objcopy", "-O", "binary", "warm.elf", "warm.raw")
    return (folder / "warm.raw").read_bytes()


def at_kernel_entry(path):
    if not path.exists():
        return False
    trace = path.read_text(errors="replace")
    return ("0x02000000:" in trace and "R00=00000000 R01=ffffffff R02=02500000" in trace)


def check_startup_screen(folder, *, panel_on):
    """Exercise the recovered launcher with the panel on and off.

    The sparse QEMU RAM file covers the register addresses as well as the
    64 MiB board RAM. All simulated register values are local to the fixture.
    Keep OSD1 valid in both runs so a stale descriptor alone cannot pass.
    """
    name = "display" if panel_on else "panel-off"
    trace = folder / (name + ".trace")
    ram = folder / "fixture.mem"
    descriptor, pixels = 0x03800000, 0x03801000
    power = 1 << 15 if panel_on else 1 << 17  # LVDS active high, backlight active low
    with ram.open("wb") as f:
        f.truncate(513 << 20)
        for offset, words in (
                (0x2000d518, [1 << 15 | 1 << 17]), (0x2000d508, [power]),
                (0x20021100, [1, descriptor >> 4]),
                (descriptor, [14 << 28, pixels >> 4, 0, 0, 1366 | 768 << 12 | 342 << 23])):
            f.seek(offset)
            f.write(struct.pack("<" + "I"*len(words), *words))
    cmd = ["qemu-system-arm", "-M", "none,memory-backend=ram", "-cpu", "arm926", "-m", "513M",
           "-object", "memory-backend-file,id=ram,size=513M,mem-path=fixture.mem,share=on",
           "-nodefaults", "-display", "none", "-monitor", "none", "-serial", "none",
           "-device", "loader,file=caller.elf,cpu-num=0",
           "-device", "loader,file=x935.raw,addr=0xd00000,force-raw=on",
           "-device", "loader,file=recovered.raw,addr=0x10000,force-raw=on",
           "-d", "in_asm,cpu", "-dfilter", "0x02000000+4", "-D", trace.name]
    with (REPORT / (name + ".log")).open("wb") as log, subprocess.Popen(
            cmd, cwd=folder, stderr=log) as proc:
        try:
            limit = time.monotonic()+20
            while time.monotonic() < limit and proc.poll() is None:
                if at_kernel_entry(trace):
                    break
                time.sleep(.05)
            else:
                raise ValueError(f"Simulated startup did not reach the zImage. See {log.name}")
        finally:
            if proc.poll() is None:
                proc.terminate()
    with ram.open("rb") as f:
        f.seek(0x2000d508)
        if f.read(4) != struct.pack("<I", power):
            raise ValueError("Launcher changed the simulated panel or backlight output")
        f.seek(0x02500000)
        tree = f.read(4096)
        f.seek(pixels)
        frame = f.read(768*5472)
    dtb = folder / (name + ".dtb")
    dtb.write_bytes(tree[:struct.unpack_from(">I", tree, 4)[0]])
    if not panel_on:
        node = "/chosen/framebuffer@0"
        status = subprocess.check_output(["fdtget", "-t", "s", dtb, node, "status"], text=True)
        region = subprocess.check_output(["fdtget", "-t", "x", dtb, node, "reg"], text=True)
        if status.strip() != "disabled" or region.strip() != "0 0" or any(frame):
            raise ValueError("Launcher used an unpowered display")
        print("Panel-off simulation reached zImage with the framebuffer disabled")
        return dtb
    for prop, kind, expected in (("status", "s", "okay"), ("reg", "x", f"{pixels:x} {len(frame):x}"),
                                 ("width", "i", "1366"), ("height", "i", "768"),
                                 ("stride", "i", "5472"), ("format", "s", "a8r8g8b8")):
        value = subprocess.check_output(["fdtget", "-t", kind, dtb, "/chosen/framebuffer@0", prop],
                                        text=True).strip()
        if value != expected:
            raise ValueError(f"Startup framebuffer {prop} = {value}, expected {expected}")
    if (struct.unpack_from("<I", frame)[0] != 0xff171c23 or
            struct.unpack_from("<I", frame, 280*5472+690*4)[0] != 0xff64ebbc):
        raise ValueError("Expected Diamond splash background and logo pixels")
    rgb = bytearray()
    for row in range(768):
        line = frame[row*5472:(row+1)*5472]
        if any(line[-8:]) or line[3:-8:4] != b"\xff"*1366:
            raise ValueError("Invalid startup framebuffer or row padding")
        cell = bytearray(1366*3)
        for channel in range(3):
            cell[channel::3] = line[2-channel:-8:4]
        rgb.extend(cell)
    (REPORT / "startup.ppm").write_bytes(b"P6\n1366 768\n255\n"+rgb)
    print("Simulated stock entry drew the splash and handed the active display to the Linux tree")
    return dtb


def copy_display(board, fixture):
    """Run Linux with the recovered display properties and emulated timer/interrupts."""
    for node in ("/chosen", "/chosen/framebuffer@0", "/reserved-memory", "/reserved-memory/osd@0"):
        if node != "/chosen":
            port.run(fixture.parent, "fdtput", "-c", fixture, node)
        for prop in subprocess.check_output(["fdtget", "-p", board, node], text=True).splitlines():
            if prop == "bootargs":
                # Mirror kernel logs to the display and keep PID 1 on the test serial port.
                args = subprocess.check_output(["fdtget", "-t", "s", board, node, prop],
                                               text=True).strip()
                port.run(fixture.parent, "fdtput", "-t", "s", fixture, node, prop,
                         args + " console=ttyAMA0,115200 panic=-1")
                continue
            raw = subprocess.check_output(["fdtget", "-t", "bx", board, node, prop], text=True)
            port.run(fixture.parent, "fdtput", "-t", "bx", fixture, node, prop, *raw.split())


def check_boot(folder, *, startup=False, display=False):
    """Use the same recovered image for both entry conventions."""
    if startup:
        # The real board tree cannot drive Versatile/PB peripherals. Check
        # the first zImage instruction and ARM Linux argument registers.
        flags = ["-DTEST_X935"]
        extra = ["-device", "loader,file=x935.raw,addr=0xd00000,force-raw=on",
                 "-d", "in_asm,cpu", "-dfilter", "0x02000000+4", "-D", "entry.trace"]
    else:
        flags = []
        # Place the test tree below kernel staging and the reserved display arena.
        extra = ["-device", "loader,file=fixture.dtb,addr=0x01800000,force-raw=on"]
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
                if any(message in serial for message in (
                        "Discovery failed", "Boot entry failed", "Preparation failed", "Kernel panic",
                        "failed to reserve memory", "WARNING: CPU:")):
                    break
                if startup and "X935 startup scan and filename checks passed" in serial:
                    if at_kernel_entry(folder / "entry.trace"):
                        print("X935 scan defaults, filename filter and headless zImage entry passed")
                        return
                elif "MT5387 tree prepared" in serial and "Diamond Linux PID 1 ready, kernel " in serial:
                    if display:
                        if not all(line in serial for line in ("fb0: simplefb registered",
                                                               "mode=1366x768x32, linelength=5472",
                                                               "switching to colour frame buffer")):
                            raise ValueError(f"Linux failed to attach the inherited display. See {log}")
                        print("Linux framebuffer console attached to the 1366x768 startup display")
                    print(serial.split("Run /init as init process")[-1].strip())
                    return
                time.sleep(.1)
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=5)
    raise ValueError(f"Recovered program failed its boot check. See {log}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--pkg", action="store_true", help="Request an authenticated USB package")
    output.add_argument("--unsigned-pkg", action="store_true", help="Write the headerless offline package")
    args = parser.parse_args()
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
        encoded = candidate.read_bytes()
        record, = tpv.records(encoded)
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
        startup = info["loader"]["decoded_sha256"] == stock.VA_LOADER_SHA256
        if startup:
            (folder / "x935.raw").write_bytes(stock.decode_loader(data))
            check_boot(folder, startup=True)
            check_startup_screen(folder, panel_on=False)
            display = check_startup_screen(folder, panel_on=True)
            copy_display(display, folder / "fixture.dtb")
        check_boot(folder, display=startup)
        report = {"board": HERE.name, "source_sha256": info["sha256"], "project": info["project"],
                  "kernel": meta["linux"], "layout": layout, "load_address": 0x10000,
                  "codec": "LZHS (Thumb BL, LZSS, canonical Huffman)",
                  "program_bytes": len(raw), "program_sha256": hashlib.sha256(raw).hexdigest(),
                  "record_sha256": softboot.sha256(candidate), "record_bytes": candidate.stat().st_size,
                  "round_trip": "identical", "usb_envelope": False, "flashable": False,
                  "startup_test": ("X935 config and filename helpers, simulated blx r0, "
                                   "zImage entry with and without a simulated display, "
                                   "Linux simplefb console on Versatile/PB" if startup
                                   else "unknown loader, skipped"),
                  "test": "Diamond warm ABI, 1366x768 simulated display, ARM926 Versatile/PB, PID 1",
                  "note": "The internal TPV record is for inspection only. Hardware startup remains unverified."}
        if startup:
            report["display_handoff"] = {
                "panel_off": "Simulated kernel entry with framebuffer disabled",
                "panel_on": "Simulated 1366x768 splash and Linux console",
                "cold_panel_initialization": False,
            }
            request = stock_usb.package_request(info, encoded)
            spec = folder / stock_usb.REQUEST
            spec.write_text(json.dumps(request, indent=2) + "\n")
            os.replace(spec, OUTPUT / spec.name)
        os.replace(candidate, OUTPUT / RECORD)
        if startup:
            # Export only the TV component after all four handoff tests.
            # The adapter merges it with the live backup, never the QEMU image.
            vga.diamond_program(component)
            destination = port.ROOT / vga.DIAMOND_IMAGE
            if destination.parent.is_symlink() or destination.is_symlink():
                raise ValueError("Refusing to publish VGA firmware through a symlink")
            destination.parent.mkdir(parents=True, exist_ok=True)
            if destination.exists():
                if not destination.is_file() or destination.stat().st_size > stock.RESOURCES - stock.FIRM:
                    raise ValueError(f"Unexpected VGA output at {destination}")
                vga.diamond_program(destination.read_bytes())
            export = folder / destination.name
            export.write_bytes(component)
            if export.read_bytes() != component:
                raise ValueError("VGA image readback failed")
            os.replace(export, destination)
            report["vga"] = {"image": vga.DIAMOND_IMAGE, "sha256": vga.digest(component),
                             "bytes": len(component), "hardware_verified": False}
        (REPORT / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    print(f"Verified inner record at {(OUTPUT / RECORD).relative_to(port.ROOT)}")
    print(report["note"])
    if startup:
        print(f"Experimental VGA image {vga.DIAMOND_IMAGE}  SHA-256 {report['vga']['sha256']}")
    if args.pkg or args.unsigned_pkg:
        if not startup:
            raise ValueError("This loader has no verified startup profile")
        if os.environ.get("EPK2EXTRACT"):
            import check_epk
            check_epk.main()
        if args.unsigned_pkg:
            path = stock_usb.publish_unsigned(encoded, report["program_sha256"])
            print(f"{path.relative_to(port.ROOT)}  {len(encoded)} bytes  SHA-256 {report['record_sha256']}")
            print("Headerless package for offline testing only. Stock Vizio cannot install it.")
            return
        path = stock_usb.publish(request, encoded, OUTPUT, os.environ.get("VIZIO_TPV_PACKAGER"))
        print(f"TPV adapter verified {path}. Physical hardware has not been tested.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        sys.exit(f"Vizio firmware fit failed: {exc}")
