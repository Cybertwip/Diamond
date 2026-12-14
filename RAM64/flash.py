#!/usr/bin/env python3
"""Check, install or restore a single RAM64 boot image. Defaults to offline."""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
if __package__:
    from . import memory_map
else:
    import memory_map

ROOT = Path(__file__).resolve().parents[1]
RELEASE = ROOT/"build/ram64/flash"
BOARDS = ("j36-ultra", "alcatel-pixi7", "joinet-j13")
sys.path.insert(0,str(ROOT/"device/joinet-j13"))


def sha(data):
    return hashlib.sha256(data).hexdigest()


def checked_image(board, folder, smp=False):
    i = BOARDS.index(board)+1
    info = json.loads((folder/"image.json").read_text())
    image = (folder/"boot.img").read_bytes()
    raw = (folder/"worker.bin").read_bytes()
    addr = 0x8000 if i == 3 else 0x80008000
    if smp and i == 3:
        raise ValueError("Joinet CPU release is not verified")
    if bool(info.get("experimental_smp")) != smp:
        raise ValueError("wrong CPU profile")
    size = memory_map.pool_bytes(i,smp)
    start = 2048 + (512 if i == 1 else 0)
    if (info["name"] != board or info["id"] != i or info["load"] != addr
            or info["ram_bytes"] != size or info["initial_ram_bytes"] != memory_map.INITIAL_MIB[i-1]<<20
            or info["extra_ranges"] != [list(pair) for pair in memory_map.extension(i,smp)]
            or info["entry"] != "usb-cdc" or raw[60:64] != b"CDC1"
            or info["boot_sha256"] != sha(image) or info["sha256"] != sha(raw)
            or raw[48:60] != struct.pack("<7sBI",b"RAM64v1",i,size)
            or image[:8] != b"ANDROID!" or image[start:start+len(raw)] != raw
            or struct.unpack_from("<II",image,8) != (len(raw)+start-2048,addr)
            or struct.unpack_from("<I",image,36)[0] != 2048):
        rebuild = "python3 RAM64/build.py --smp" if smp else "make -C RAM64 release"
        raise ValueError(f"board or payload mismatch. Rebuild with {rebuild}")
    if smp:
        version = info.get("smp_version", 1)
        print(f"{board} · RAM64 SMP v{version} · up to {info['max_cores']} cores", flush=True)
        if version == 1:
            print("SMP v1 lacks targeted wake interrupts. Rebuild with python3 RAM64/build.py --smp", flush=True)
    if i == 2 and info.get("charge_park") == "pm8916-observer-v1":
        print("Pixi charge parking · pm8916-observer-v1 · hold Power or Volume Up, then release to start RAM64.", flush=True)
    if info.get("charge_park") == "usb-configured-v2":
        if i == 1 and raw[64:68] != b"PK01":
            raise ValueError("Missing J36 LK parking marker")
        print("USB parking · compute starts when a data host configures RAM64.", flush=True)
    if i == 3:
        import package
        if package.BOOT["unpack"](image)[1] != raw:
            raise ValueError("unexpected J13 payload")
    return image


def diamond_boot(board):
    folder = ROOT/"build/package/arm"/board
    data = (folder/"boot.img").read_bytes()
    if sha(data)+"  boot.img" not in (folder/"SHA256SUMS").read_text().splitlines():
        raise ValueError("Diamond rollback checksum mismatch")
    return data


def j13(source, digest, write, restore, serial):
    import package
    import recovery
    from misc_volume import misc_copy
    recovery.check_backups(recovery.STOCK)
    if restore:
        name,digest = recovery.ORIGINALS["diamond"]
        source = recovery.verified_file(recovery.STOCK/name,digest)
    else:
        # Exercise FAT allocation and validate sibling files in a temporary
        # copy. The installer never writes a volume image to the device.
        record = package.record(source.parent,"diamond")
        release = dict(images={"diamond":record},
                       stock_boot_sha256=recovery.BOOT["stock_boot_sha256"],
                       stock_splash_sha256=recovery.BOOT["stock_splash_sha256"])
        misc_copy(source.parent,"diamond",release,recovery.STOCK/"actb.img",
                  source.parent/"trial.img")
    print("Checked J13 stock backups and actb/boot.img",digest,flush=True)
    if write:
        recovery.Recovery(serial).install("diamond",source,digest,restore=restore)


def install(board, write=False, restore=False, serial=None, smp=False):
    if serial and board != "joinet-j13":
        raise ValueError("--serial applies to J13 recovery only")
    if smp and (restore or board == "joinet-j13"):
        raise ValueError("--smp is for J36 and Pixi RAM64 boot images only")
    if smp:
        print("Experimental multicore image. Physical startup and power stability are unverified.")
    folder = RELEASE.parent/"smp" if smp else RELEASE
    data = b"" if restore else checked_image(board,folder/board,smp)
    # Keep bytes immutable across the confirmation and the tool invocation.
    with tempfile.TemporaryDirectory(prefix="ram64-install-") as tmp:
        source = Path(tmp)/"boot.img"
        if board != "joinet-j13":
            fallback = diamond_boot(board)
            print("Diamond rollback image",sha(fallback),flush=True)
            if restore:
                data = fallback
        source.write_bytes(data)
        if board == "joinet-j13":
            j13(source,sha(data),write,restore,serial)
        else:
            cmd = [str(ROOT/"flash"),board,"diamond","--image",str(source)]
            subprocess.run(cmd+["--dry-run"],cwd=ROOT,check=True)
            if write:
                action = "restore Diamond on " if restore else "replace boot with RAM64 on "
                if input("Type the board name to "+action+board+" > ").strip() != board:
                    raise ValueError("cancelled before writing")
                subprocess.run(cmd,cwd=ROOT,check=True)
    if not write:
        print("Offline check complete. No device opened.")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("board",choices=BOARDS)
    p.add_argument("--write",action="store_true",help="replace boot after confirmation")
    p.add_argument("--restore",action="store_true",help="use local Diamond boot or J13 factory boot")
    p.add_argument("--serial",help="J13 recovery USB serial")
    p.add_argument("--smp",action="store_true",help="select the experimental multicore image")
    args = p.parse_args()
    try:
        install(args.board,args.write,args.restore,args.serial,args.smp)
    except (ValueError,KeyError,RuntimeError,OSError,EOFError,struct.error,subprocess.SubprocessError) as exc:
        p.exit(1,f"RAM64 stopped: {exc}\n")
