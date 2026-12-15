# SPDX-License-Identifier: GPL-2.0-only
"""Build a transport for exactly the observed GS702C USB controller ABI."""
from pathlib import Path
import hashlib
import os
import shutil
import struct
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
USB = HERE / "kernel/hid"
KERNEL = "0b46d3a46f1acc1f03d0e8e1b967921bbdd29e91415a31bc110ef5f10485fba0"
DRIVERS = {"udc.ko": "270e2fb3f6cb699c07719df4be7ee15674b2aab1157046f0d1302bec45fe3c69",
           "g_android.ko": "6a2a46ad49b942fa27b0a6ed751aafcb973c3227d4013db12598baa64f4f0b3e"}
VERMAGIC = "3.4.0+ SMP preempt mod_unload ARMv7 p2v8 "


def validate_module(data, name):
    if data[:7] != b"\x7fELF\x01\x01\x01" or data[16:20] != b"\x01\0\x28\0":
        raise ValueError("Expected an ARM32 gadget module")
    table, = struct.unpack_from("<I", data, 32)
    stride, count, strings = struct.unpack_from("<HHH", data, 46)
    if stride != 40 or strings >= count or table + stride * count > len(data):
        raise ValueError("Invalid module section headers")
    headers = [struct.unpack_from("<10I", data, table+i*stride) for i in range(count)]
    def contents(h):
        return data[h[4]:h[4]+h[5]]
    def text(pool, start):
        return pool[start:].split(b"\0", 1)[0].decode("ascii")
    names = contents(headers[strings])
    sections = {text(names, h[0]): h for h in headers}
    if "vermagic="+VERMAGIC not in contents(sections[".modinfo"]).decode("ascii").split("\0"):
        raise ValueError("Unexpected GS702C kernel release")
    module = ".gnu.linkonce.this_module"
    record = contents(sections[module])
    if len(record) != 0x168 or text(record, 12) != name or "__versions" in sections:
        raise ValueError("Unexpected GS702C module layout")
    syms = sections[".symtab"]
    pool = contents(headers[syms[6]])
    symbols = [text(pool, symbol[0]) for symbol in struct.iter_unpack("<IIIBBH", contents(syms))]
    refs = [(pos, ref & 255, symbols[ref >> 8]) for pos, ref in
            struct.iter_unpack("<II", contents(sections[".rel"+module]))]
    if refs != [(0xbc, 2, "init_module"), (0x160, 2, "cleanup_module")]:
        raise ValueError("Unexpected GS702C module entry points")
    return {symbols[i] for i, sym in enumerate(struct.iter_unpack("<IIIBBH", contents(syms)))
            if not sym[5] and symbols[i]}


def build(stock, stage, *, gamepad=False):
    option = os.environ.get("J13_HID", "auto")
    if option == "0":
        return None
    if option not in ("1", "auto"):
        raise ValueError("J13_HID must be auto, 0 or 1")
    cc = os.environ.get("J13_HID_CC", "clang")
    if not shutil.which(cc) and option == "auto":
        print("No Clang. J13 will use the stock USB modes only.")
        return None
    boot = (stock / "misc/boot.img").read_bytes()
    if hashlib.sha256(boot).hexdigest() != KERNEL:
        raise ValueError("J13 HID requires the pinned Q88 kernel")
    for name, digest in DRIVERS.items():
        data = (stock / "misc/modules" / name).read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError("J13 HID requires the pinned " + name)
        validate_module(data, name[:-3])
    with tempfile.TemporaryDirectory(dir=stage, prefix="usb-hid-") as tmp:
        name = "j13_pad" if gamepad else "j13_fido"
        target = Path(tmp) / (name + ".ko")
        subprocess.run([cc, "--target=armv7a-linux-gnueabi", "-std=c11", "-marm", "-mfloat-abi=soft",
                        "-Wall", "-Wextra", "-Werror", "-Os", "-ffreestanding", "-fno-pic", "-fno-pie",
                        "-fno-stack-protector", "-fno-unwind-tables", f'-DJ13_VERMAGIC="{VERMAGIC}"',
                        *(["-DJ13_GAMEPAD"] if gamepad else []),
                        "-c", USB / "j13_fido.c", "-o", target], check=True)
        data = target.read_bytes()
    undefined = validate_module(data, name)
    kernel = boot[struct.unpack_from("<I",boot,36)[0]:][:struct.unpack_from("<I",boot,8)[0]]
    for symbol in undefined:
        if b"\0"+symbol.encode()+b"\0" not in kernel:
            raise ValueError(f"Missing stock kernel symbol {symbol}")
    return data
