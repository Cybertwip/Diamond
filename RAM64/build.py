#!/usr/bin/env python3
"""Build offline in build/stage and publish USB images to build/package."""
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
import zlib
if __package__:
    from . import flash as installer, layout, memory_map, panel
else:
    import flash as installer, layout, memory_map, panel

BASE = Path(__file__).resolve().parent
ROOT = BASE.parent
FW = BASE / "firmware"
OUT = layout.STAGE
DEVICE = ROOT / "device"
PIXI = DEVICE / "alcatel-9006w"
J36 = DEVICE / "j36-ultra"
J13 = DEVICE / "joinet-j13"
BOARDS = installer.BOARDS
# Exact boot containers with readback, visible startup and USB math
# confirmed on the board. See the hardware observations in README.md.
TESTED_BOOTS = {
    "alcatel-pixi7": "9f745c058b272edd3073fbb8f05dcdc9704298964312266e5bcad0a9b4f8c8dd",
}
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

def pack(out, board, start, dt_source, controls=False):
    # The Android containers are optional. The raw binary and ELF never depend
    # on a private firmware dump or an existing Android installation.
    sys.path.insert(0, str(PIXI))
    init = module(PIXI / "build-initramfs.py")
    ramdisk = init.pack_initramfs([])
    if controls:
        ramdisk = panel.payload(out, board, ramdisk)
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
    if controls:
        image = panel.provision(image, board)
        dest.write_bytes(image)
    length,addr = struct.unpack_from("<2I",image,8)
    page, = struct.unpack_from("<I",image,36)
    offset = 512 if board == 1 else 0
    rd_size,rd_addr = struct.unpack_from("<II", image, 16)
    if board in memory_map.RESERVED and not any(
            name == "ramdisk" and lo == rd_addr and rd_size <= hi-lo
            for lo,hi,name in memory_map.RESERVED[board]):
        raise ValueError("ramdisk outside reserved page")
    if addr != start or image[page+offset:page+length] != data:
        raise ValueError("boot.img payload did not round-trip")
    return hashlib.sha256(image).hexdigest()

def boot_job(path, out):
    job = json.loads(path.read_text())
    def matrix(name):
        a = job[name]
        if (not isinstance(a,list) or not 1 <= len(a) <= 32 or
            any(not isinstance(row,list) or not 1 <= len(row) <= 32 or
                len(row) != len(a[0]) or any(type(x) != int or abs(x)>511 for x in row)
                for row in a)):
            raise ValueError("boot matrices require 1–32 rows and columns, integers from -511 to 511")
        return a
    a,b = matrix("left"),matrix("right")
    m,k,n = len(a),len(b),len(b[0])
    if len(a[0]) != k:
        raise ValueError("boot job inner dimensions differ")
    # Bounds keep every partial sum exactly representable in FP32.
    expected = [[sum(x*y for x,y in zip(row,col)) for col in zip(*b)] for row in a]
    header = [f"enum {{ M={m}, K={k}, N={n} }};"]
    for name,rows in (("left",a),("right",b),("expected",expected)):
        values = ",".join(str(x) for row in rows for x in row)
        header.append("static const float "+name+"[] = {"+values+"};")
    (out/"job.h").write_text(chr(10).join(header)+chr(10))
    return expected


def pixi_display(out, package):
    splash = module(PIXI/"splash.py")
    source = package/"splash.img"
    # Raw builds can run without the reference package. This CRC is for
    # the captured local Diamond ARM32 splash pixel bytes, excluding header.
    crc, sample = 0xbf45396b, 0xdd008ad8
    # A word across the edge of the RAM64 diamond. Uniform interiors
    # produce many identical candidates spaced 512 bytes apart.
    probe = (396*600+296)*3
    if source.is_file():
        original = source.read_bytes()
        splash.inspect_splash(original)
        pixels = original[splash.HEADER_BYTES:splash.IMAGE_BYTES]
        crc = zlib.crc32(pixels)
        sample, = struct.unpack_from("<I", pixels, probe)
    run(os.getenv("CC","cc"),"-std=c11","-O2","pixi_display.c","-o",out/"render")
    bgr = subprocess.check_output([out/"render"])
    image = splash.build_splash(splash.rgb_to_bgr(bgr))
    (out/"splash.img").write_bytes(image)
    return crc, zlib.crc32(bgr), probe, sample, struct.unpack_from("<I", bgr, probe)[0]


def publish_boards(target, j36_lk=None):
    for name in BOARDS:
        source = target / name
        destination = layout.BOARDS / name
        with layout.publish(destination) as files:
            for path in ("boot.img", "image.json"):
                shutil.copyfile(source / path, files / path)
            if name == "alcatel-pixi7":
                shutil.copyfile(source / "splash.img", files / "splash.img")
            if name == "j36-ultra":
                # Release builds prepare both files together. A boot-only
                # pack preserves any separately built LK.
                lk = j36_lk or destination / "ram64-lk.img"
                if j36_lk or lk.is_file():
                    shutil.copyfile(lk, files / "ram64-lk.img")
                if j36_lk:
                    installer.checked_image(name, files)
                    installer.checked_lk(files)
    print(layout.BOARDS)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pack", action="store_true", help="also package USB-enabled Android boot.img files")
    parser.add_argument("--pixi-boot", type=Path, default=ROOT/"build/package/arm/alcatel-pixi7/boot.img")
    parser.add_argument("--native-only", action="store_true")
    parser.add_argument("--j36-uart", action="store_true",
                        help="start J36 on the dedicated UART0 instead of the mailbox")
    parser.add_argument("--release",action="store_true",help="separate USB CDC flash images")
    parser.add_argument("--j36-lk", type=Path, help="publish this RAM64 LK with the release boot image")
    parser.add_argument("--job",type=Path,default=BASE/"samples/boot-job.json")
    parser.add_argument("--smp", action="store_true", help="compatibility alias for --release")
    args = parser.parse_args()
    args.release = args.release or args.smp
    if args.j36_lk and not args.release:
        parser.error("--j36-lk requires --release")
    if args.release:
        args.pack = True
        if args.j36_uart:
            parser.error('--release uses USB on J36, omit --j36-uart')
    target = OUT/"flash" if args.release else OUT
    if args.native_only and (args.pack or args.j36_uart):
        parser.error("--pack and --j36-uart require ARM targets")
    target.mkdir(parents=True, exist_ok=True)
    if not args.native_only:
        if not shutil.which(SYS[0]):
            parser.error(f"install {SYS[0]} or select --native-only")
        if not args.release:
            run(*SYS, "-DBOARD=0", "-DPOOL_MIB=1", "-Tmonitor.ld", "monitor.c",
                "-o", OUT/"monitor.elf")
            raw(OUT/"monitor.elf")
    for i,(name,folder,mib) in enumerate(zip(BOARDS,(J36,PIXI,J13),memory_map.INITIAL_MIB),1):
        model = json.loads((folder/"device.json").read_text())
        # device/joinet-j13/build-boot.py validates the J13 load address.
        start = model["boot"]["kernel_address"] if i != 3 else 0x8000
        out = target/name
        out.mkdir(exist_ok=True)
        flags = [f"-DBOARD={i}",f"-DPOOL_MIB={mib}"]
        if not args.release:
            run(os.getenv("CC","cc"),"-std=gnu11","-O3","-Wall","-Wextra","-Werror",
                *flags,"worker.c","stdio.c","-lm","-o", out/"native")
        if args.native_only:
            continue
        expected = boot_job(args.job,out)
        elf = out/"worker.elf"
        flash = ROOT/"MVII/flash"
        extra = ["-I",flash,flash/"mt6592_uart.c"] if i == 1 else []
        if i == 2:
            region = model["hardware"]["memory"]["splash"]
            if region != {"base":0x83000000,"size":0x1400000}:
                raise ValueError("unexpected Pixi reserved display memory")
            crc,own_crc,probe,sample,own_sample = pixi_display(out,args.pixi_boot.parent)
            extra = ["pixi_display.c",f"-DPIXI_SPLASH_CRC={crc}u",f"-DPIXI_RAM64_CRC={own_crc}u",
                     f"-DPIXI_PROBE={probe}u",f"-DPIXI_SPLASH_SAMPLE={sample}u",f"-DPIXI_RAM64_SAMPLE={own_sample}u",
                     f"-DPIXI_FB_BASE={region['base']}u",f"-DPIXI_FB_SIZE={region['size']}u"]
        # A boot.img selected directly through ./flash must have the same
        # physical transport as the installer build. QEMU supplies callbacks.
        uart = args.j36_uart and i == 1
        usb = args.pack and not uart
        banked = usb and i in memory_map.RESERVED
        capacity = memory_map.pool_bytes(i) if banked else mib<<20
        if banked:
            extra.extend(["-DRAM64_SMP", "smp.c", "secondary.S"])
            if i == 1:
                extra.extend(["-DRAM64_POWER_STATS",ROOT/"MVII/lk/mt6592_smp.c"])
        if banked:
            if start != 0x80008000:
                raise ValueError("unexpected physical worker address")
            if i == 2:
                for key, (lo,hi,_) in zip(("splash","external","modem","peripheral"),
                                         memory_map.RESERVED[i][2:6]):
                    if model["hardware"]["memory"][key] != dict(base=lo,size=hi-lo):
                        raise ValueError(f"Pixi {key} reservation changed")
            controls = panel.build(out,i,SYS,run,raw,memory_map.RESERVED[i])
            extra.extend(["-DRAM64_PANEL", "panel_client.c"])
            if i==2:
                extra.append(out/"pixi_controls.S")
            memory_map.emit(i,out/"pool_map.h")
            flags.extend(["-DRAM64_BANKED",f"-DPOOL_TOTAL_MIB={capacity>>20}", f"-DPOOL_TOTAL_BYTES={capacity}u"])
        if usb:
            controller = ("mt6592","msm8916","gs702c")[i-1]
            extra.extend(["-DUSB_DEVICE=1","-mno-unaligned-access","usb.c","usb_"+controller+".c"])
            if i == 2:
                extra.append("pixi_park.c")
            if i == 1:
                extra.extend([flash/"mt6592_pwrap.c",ROOT/"MVII/lk/park_charge.c",
                              ROOT/"MVII/lk/board_led.c"])
        if uart:
            extra.append("-DDEFAULT_UART=1")
        run(*SYS,*flags,"-fpie","-fvisibility=hidden","-I",out,"start.S","board.c","worker.c","startup_job.c",*extra,
            f"-Wl,--defsym,POOL_BYTES={capacity}",
            f"-Wl,--defsym,BASE={start}","-Timage.ld","-lgcc","-o",elf)
        raw(elf)
        payload = (out/"worker.bin").read_bytes()
        if struct.unpack_from("<III",payload,36) != (0x016f2818,0,len(payload)):
            raise ValueError("bad ARM payload length")
        report = dict(expected=expected,name=name,id=i,load=start,mailbox=start+65536,ram_bytes=capacity,
                      initial_ram_bytes=mib<<20,extra_ranges=memory_map.extension(i) if banked else [],
                      entry="usb-cdc" if usb else "uart0" if uart else "mailbox",hardware_verified=False,
                      bytes=len(payload),sha256=hashlib.sha256(payload).hexdigest())
        report["max_cores"] = memory_map.MAX_CORES[i-1] if banked else 1
        if banked:
            report["smp_version"] = 2
            report["panel"] = controls
        if i == 2:
            report["splash_sha256"] = hashlib.sha256((out/"splash.img").read_bytes()).hexdigest()
            report["prior_splash_crc"] = crc
        if usb and i in (1,2):
            report["charge_park"] = "usb-configured-v2"
        if args.pack:
            report["boot_sha256"] = pack(out,i,start,args.pixi_boot,banked)
            report["hardware_verified"] = report["boot_sha256"] == TESTED_BOOTS.get(name)
        (out/"image.json").write_text(json.dumps(report,indent=2)+"\n")
        print(f"{name}: {len(payload)} bytes at {start:#x}, {capacity / (1<<20):.8g} MiB pool")
    if args.pack and not args.j36_uart:
        publish_boards(target, args.j36_lk)

if __name__ == "__main__":
    main()
