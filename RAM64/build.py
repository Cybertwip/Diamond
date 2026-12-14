#!/usr/bin/env python3
"""Offline builds only. Output stays under Diamond/build/ram64."""
import argparse
import gzip
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys

BASE = Path(__file__).resolve().parent
ROOT = BASE.parent
FW = BASE / "firmware"
OUT = ROOT / "build/ram64"
DEVICE = ROOT / "device"
PIXI = DEVICE / "alcatel-9006w"
J36 = DEVICE / "j36-ultra"
J13 = DEVICE / "joinet-j13"
BOARDS = ("j36-ultra", "alcatel-pixi7", "joinet-j13")
PREFIX = os.getenv("CROSS_COMPILE", "arm-none-eabi-")
SYS = [PREFIX+"gcc", "-marm", "-march=armv7-a", "-mfpu=vfpv3-d16", "-mfloat-abi=softfp",
       "-std=gnu11", "-O3", "-fomit-frame-pointer", "-fno-math-errno", "-ffreestanding",
       "-fno-builtin", "-fno-stack-protector", "-nostdlib", "-fno-unwind-tables",
       "-fno-asynchronous-unwind-tables", "-fno-jump-tables", "-ffunction-sections",
       "-fdata-sections", "-Wall", "-Wextra", "-Werror", "-Wl,--gc-sections,--build-id=none"]

def run(*cmd):
    subprocess.run(cmd, check=True, cwd=FW)

def module(path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m

def raw(elf):
    run(PREFIX+"objcopy", "-O", "binary", elf, elf.with_suffix(".bin"))

def pack(out, board, start, dt_source):
    # The Android containers are optional. The raw binary and ELF never depend
    # on a private firmware dump or an existing Android installation.
    sys.path.insert(0, str(PIXI))
    init = module(PIXI / "build-initramfs.py")
    ramdisk = init.pack_initramfs([])
    data = (out/"worker.bin").read_bytes()
    dest = out/"boot.img"
    if board == 1:
        rd = out/"empty.cpio.gz"
        rd.write_bytes(ramdisk)
        # MVII/lk/src/lib.rs Boot::parse requires this literal token. RAM64
        # ignores the command line and never reads or executes the archive.
        run(sys.executable, J36/"create_boot_image.py", "--kernel", out/"worker.bin",
            "--ramdisk", rd, "--cmdline", "rdinit=/init ram64", "--output", dest)
    elif board == 2:
        import boot_image, device_profile
        model = device_profile.load_device()
        source = dt_source.read_bytes()
        meta = boot_image.parse_stock(source)
        if (meta["kernel_address"] != start or meta["kernel_arch"] != "arm" or
                meta["dt_version"] != model["boot"]["dt_version"]):
            raise ValueError("expected Diamond's ARM32 Pixi 7 image")
        dt = source[meta["dt_offset"]:meta["dt_offset"]+meta["dt_size"]]
        storage = model["storage"]
        limit = next(p["num_sectors"] for p in storage["partitions"] if p["name"] == "boot")
        image, _ = boot_image.build_image_from_model(model, data, ramdisk, dt,
            storage["sector_size"] * limit, cmdline="ram64", kernel_memory_size=14<<20)
        dest.write_bytes(image)
    else:
        j = module(J13/"build-boot.py")
        r = gzip.decompress(ramdisk)
        header = bytearray(2048)
        struct.pack_into("<8s10I", header, 0, j.MAGIC, len(data), start, len(r),
                         0x1000000, 0, 0, 0x100, len(header), 0, 0)
        header[576:608] = j.android_id(data,r)
        image = header + data.ljust(j.align(len(data),2048),b"\0") + r.ljust(j.align(len(r),2048),b"\0")
        if j.unpack(bytes(image))[1] != data:
            raise ValueError("J13 image verification failed")
        dest.write_bytes(image)
    image = dest.read_bytes()
    length,addr = struct.unpack_from("<2I",image,8)
    page, = struct.unpack_from("<I",image,36)
    offset = 512 if board == 1 else 0
    if addr != start or image[page+offset:page+length] != data:
        raise ValueError("boot.img payload did not round-trip")
    return hashlib.sha256(image).hexdigest()

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pack", action="store_true", help="also package offline Android boot.img files")
    parser.add_argument("--pixi-boot", type=Path, default=ROOT/"build/package/arm/alcatel-pixi7/boot.img")
    parser.add_argument("--native-only", action="store_true")
    parser.add_argument("--j36-uart", action="store_true",
                        help="start J36 on the dedicated UART0 instead of the mailbox")
    args = parser.parse_args()
    if args.native_only and (args.pack or args.j36_uart):
        parser.error("--pack and --j36-uart require ARM targets")
    OUT.mkdir(parents=True, exist_ok=True)
    if not args.native_only:
        if not shutil.which(SYS[0]):
            parser.error(f"install {SYS[0]} or select --native-only")
        run(*SYS, "-DBOARD=0", "-DPOOL_MIB=1", "-Tmonitor.ld", "monitor.c",
            "-o", OUT/"monitor.elf")
        raw(OUT/"monitor.elf")
    for i,(name,folder,mib) in enumerate(zip(BOARDS,(J36,PIXI,J13),(24,12,12)),1):
        model = json.loads((folder/"device.json").read_text())
        # device/joinet-j13/build-boot.py validates the J13 load address.
        start = model["boot"]["kernel_address"] if i != 3 else 0x8000
        out = OUT/name
        out.mkdir(exist_ok=True)
        flags = [f"-DBOARD={i}",f"-DPOOL_MIB={mib}"]
        run(os.getenv("CC","cc"),"-std=gnu11","-O3","-Wall","-Wextra","-Werror",
            *flags,"worker.c","stdio.c","-lm","-o", out/"native")
        if args.native_only:
            continue
        elf = out/"worker.elf"
        flash = ROOT/"MVII/flash"
        extra = ["-I",flash,flash/"mt6592_uart.c"] if i == 1 else []
        uart = args.j36_uart and i == 1
        if uart:
            extra.append("-DDEFAULT_UART=1")
        run(*SYS,*flags,"-fpie","-fvisibility=hidden","start.S","board.c","worker.c",*extra,
            f"-Wl,--defsym,BASE={start}","-Timage.ld","-lgcc","-o",elf)
        raw(elf)
        payload = (out/"worker.bin").read_bytes()
        if struct.unpack_from("<III",payload,36) != (0x016f2818,0,len(payload)):
            raise ValueError("bad ARM payload length")
        report = dict(name=name,id=i,load=start,mailbox=start+65536,ram_bytes=mib<<20,
                      entry="uart0" if uart else "mailbox",hardware_verified=False,
                      bytes=len(payload),sha256=hashlib.sha256(payload).hexdigest())
        if args.pack:
            report["boot_sha256"] = pack(out,i,start,args.pixi_boot)
        (out/"image.json").write_text(json.dumps(report,indent=2)+"\n")
        print(f"{name}: {len(payload)} bytes at {start:#x}, {mib} MiB pool")

if __name__ == "__main__":
    main()
