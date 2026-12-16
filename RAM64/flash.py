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
    from . import layout, memory_map, panel
else:
    import layout, memory_map, panel

ROOT = Path(__file__).resolve().parents[1]
RELEASE = layout.BOARDS
BOARDS = ("j36-ultra", "alcatel-pixi7", "joinet-j13")
sys.path.insert(0,str(ROOT/"device/joinet-j13"))


def sha(data):
    return hashlib.sha256(data).hexdigest()


def checked_lk(folder):
    data = (folder/"ram64-lk.img").read_bytes()
    if len(data) < 512:
        raise ValueError("Truncated J36 LK")
    magic, length, label = struct.unpack_from("<II32s", data)
    if (magic != 0x58881688 or label.rstrip(b"\0") != b"LK"
            or not 0 < length <= 0x80000 or len(data) != 512 + ((length+511)//512)*512
            or b"RAM64 LK: handing link selection to worker" not in data[512:512+length]):
        raise ValueError("Expected the RAM64 J36 LK. Rebuild with make -C RAM64 release")
    return data


def checked_image(board, folder):
    i = BOARDS.index(board)+1
    info = json.loads((folder/"image.json").read_text())
    image = (folder/"boot.img").read_bytes()
    # The packaged boot image is self-contained. Verify its embedded worker
    # against the independently recorded size, profile and digest.
    start = 2048 + (512 if i == 1 else 0)
    if len(image) < start or image[:8] != b"ANDROID!":
        raise ValueError("missing or truncated boot header")
    length, = struct.unpack_from("<I",image,8)
    raw = image[start:2048+length]
    addr = 0x8000 if i == 3 else 0x80008000
    if info.get("max_cores") != memory_map.MAX_CORES[i-1]:
        raise ValueError("CPU profile mismatch. Rebuild with make -C RAM64 release")
    if i in memory_map.RESERVED:
        marker = 68 if i == 1 else 64
        if (info.get("smp_version") != 2 or raw[marker:marker+4] != b"SMP2"
                or info.get("charge_park") != "usb-configured-v2"
                or (i == 1 and raw[64:68] != b"PK01")):
            raise ValueError("Missing multicore or USB parking support. Rebuild with make -C RAM64 release")
    if i == 1:
        # Mirror LK's prefix check before an update. A CDC-only worker without
        # the exact command line and ARM header will enter the battery screen.
        if (image[64:576].split(b"\0",1)[0] != b"rdinit=/init ram64"
                or not 72 <= len(raw) < 0x8000
                or struct.unpack_from("<II",image,2048) != (0x58881688,len(raw))
                or image[2056:2088] != b"KERNEL".ljust(32,b"\0")
                or struct.unpack_from("<III",raw,36) != (0x016f2818,0,len(raw))):
            raise ValueError("J36 boot image does not match RAM64 LK. Rebuild with make -C RAM64 release")
    size = memory_map.pool_bytes(i)
    if (info["name"] != board or info["id"] != i or info["load"] != addr
            or info["ram_bytes"] != size or info["initial_ram_bytes"] != memory_map.INITIAL_MIB[i-1]<<20
            or info["extra_ranges"] != [list(pair) for pair in memory_map.extension(i)]
            or info["entry"] != "usb-cdc" or raw[60:64] != b"CDC1"
            or info["boot_sha256"] != sha(image) or info["sha256"] != sha(raw)
            or raw[48:60] != struct.pack("<7sBI",b"RAM64v1",i,size)
            or info["bytes"] != len(raw)
            or struct.unpack_from("<II",image,8) != (len(raw)+start-2048,addr)
            or struct.unpack_from("<I",image,36)[0] != 2048):
        raise ValueError("board or payload mismatch. Rebuild with make -C RAM64 release")
    cores = info["max_cores"]
    print(f"{board} · up to {cores} {'core' if cores == 1 else 'cores'} · {size / (1 << 20):.3f} MiB pool", flush=True)
    if i in memory_map.RESERVED:
        panel.validate(image,i,info.get("panel",{}),memory_map.RESERVED[i])
        print("Power opens the on-device menu. USB compute starts on host configuration.", flush=True)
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
        recovery.Recovery(serial).install("diamond",source,digest,restore=restore,verify=True)


def install(board, write=False, restore=False, serial=None, smp=False):
    if serial and board != "joinet-j13":
        raise ValueError("--serial applies to J13 recovery only")
    if smp and (restore or board == "joinet-j13"):
        raise ValueError("--smp is for J36 and Pixi RAM64 boot images only")
    data = b"" if restore else checked_image(board,RELEASE/board)
    if board == "j36-ultra" and not restore:
        print("J36 auto-start requires the matching boot.img and ram64-lk.img. "
              "This installer updates BOOTIMG only. Install boot before LK.", flush=True)
    # Keep bytes immutable across the confirmation and the tool invocation.
    layout.STAGE.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="install-", dir=layout.STAGE) as tmp:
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
            cmd = [str(ROOT/"flash"),board,"diamond","--image",str(source),"--verify"]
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
    p.add_argument("--smp",action="store_true",help="compatibility alias, multicore is already the default for J36 and Pixi")
    args = p.parse_args()
    try:
        install(args.board,args.write,args.restore,args.serial,args.smp)
    except (ValueError,KeyError,RuntimeError,OSError,EOFError,struct.error,subprocess.SubprocessError) as exc:
        p.exit(1,f"RAM64 stopped: {exc}\n")
