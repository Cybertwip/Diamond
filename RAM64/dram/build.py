#!/usr/bin/env python3
"""Build the two J36 USB workers with Diamond's in-tree firmware."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "RAM64"))
import build as diamond
import memory_map
import panel

BOARD = "j36-ultra"
STAGE = ROOT / "build/stage/ram64/dram"
DEST = ROOT / "build/package/ram64" / BOARD
POOL = memory_map.pool_bytes(1)
START = 0x80008000
TAGS = {"ram64": b"R64BASE1", "dram": b"R64HYP16"}


def worker(out, kind, controls):
    flash = ROOT / "MVII/flash"
    lk = ROOT / "MVII/lk"
    flags = [*diamond.SYS, "-Os", "-fno-tree-loop-distribute-patterns",
             "-DBOARD=1", "-DPOOL_MIB=24", f"-DPOOL_TOTAL_MIB={POOL >> 20}", f"-DPOOL_TOTAL_BYTES={POOL}u",
             "-DRAM64_BANKED", "-DRAM64_SMP", "-DRAM64_POWER_STATS", "-DRAM64_PANEL",
             "-DUSB_DEVICE=1", "-mno-unaligned-access", "-fpie", "-fvisibility=hidden",
             "-I", out, "-I", flash, "-I", diamond.FW, "-I", HERE]
    sources = ["start.S", "board.c", "worker.c", "startup_job.c", "smp.c", "secondary.S",
               "usb.c", "usb_mt6592.c", "panel_client.c", "panel/strings.c", flash / "mt6592_uart.c",
               flash / "mt6592_pwrap.c", lk / "park_charge.c", lk / "board_led.c", lk / "mt6592_smp.c"]
    if kind == "dram":
        flags += ["-DRAM64_HYPER", "-fno-strict-aliasing"]
        sources.append(HERE / "hyper.c")
    elf = out / "worker.elf"
    diamond.run(*flags, *sources, f"-Wl,--defsym,POOL_BYTES={POOL}",
                f"-Wl,--defsym,BASE={START}", "-Timage.ld", "-lgcc", "-o", elf)
    symbols = subprocess.check_output([diamond.PREFIX + "nm", elf], text=True)
    if (" hyper_dispatch\n" in symbols) != (kind == "dram"):
        raise ValueError("missing Diamond RAM64_HYPER support or unexpected worker profile")
    diamond.raw(elf)
    # Bytes 12..35 in Diamond's ARM entry are padding between the three
    # branch instructions and the zImage header. Never overwrite live code.
    binary = out / "worker.bin"
    data = bytearray(binary.read_bytes())
    if data[12:36] != bytes(24):
        raise ValueError("unrecognized J36 entry layout")
    data[12:20] = TAGS[kind]
    binary.write_bytes(data)
    digest = diamond.pack(out, 1, START, None, True)
    report = dict(name=BOARD, id=1, load=START, bytes=len(data), entry="usb-cdc",
                  ram_bytes=POOL, initial_ram_bytes=24 << 20, extra_ranges=memory_map.extension(1),
                  max_cores=8, smp_version=2, charge_park="usb-configured-v2", panel=controls,
                  hardware_verified=False, boot_sha256=digest, sha256=hashlib.sha256(data).hexdigest())
    (out / "image.json").write_text(json.dumps(report, indent=2) + "\n")
    image = diamond.installer.checked_image(BOARD, out)
    print(f"{kind}.img  {len(image):,} bytes  {len(data):,} resident bytes  {digest}")
    return image


def main():
    if POOL != 1061027840 or memory_map.INITIAL_MIB[0] != 24:
        raise ValueError("unexpected J36 physical profile")
    if any((hi-lo) % 512 for lo, hi in memory_map.extension(1)):
        raise ValueError("partial slot at a physical bank boundary")
    if not shutil.which(diamond.SYS[0]):
        raise SystemExit(f"Missing compiler {diamond.SYS[0]}")
    STAGE.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=STAGE, prefix="j36-") as tmp:
        out = Path(tmp)
        memory_map.emit(1, out / "pool_map.h")
        diamond.boot_job(diamond.BASE / "samples/boot-job.json", out)
        controls = panel.build(out, 1, diamond.SYS, diamond.run, diamond.raw, memory_map.RESERVED[1])
        # Finish and validate both before publishing either one.
        for kind in TAGS:
            image = worker(out, kind, controls)
            name = kind + ".img"
            (out / name).write_bytes(image)
            (out / (name + ".sha256")).write_text(f"{hashlib.sha256(image).hexdigest()}  {name}\n")
        DEST.mkdir(parents=True, exist_ok=True)
        for kind in TAGS:
            for ext in (".img", ".img.sha256"):
                (out / (kind + ext)).replace(DEST / (kind + ext))
    print(DEST)


if __name__ == "__main__":
    main()
