# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Build the optional GS702C SGX540 worker against the local stock Android ABI."""
from __future__ import annotations

import hashlib
import gzip
import io
import os
from pathlib import Path
import shutil
import stat
import struct
import subprocess
import tarfile
import tempfile

HERE = Path(__file__).resolve().parent
MODULE = "misc/modules/kitkat/pvrsrvkm.ko"
BUILD = b"1.12@2701748"
EGL = "libEGL_POWERVR_SGX540_130.so"
GLES = "libGLESv2_POWERVR_SGX540_130.so"


def driver_files(stock: Path) -> dict[str, bytes]:
    files = {}
    for line in (HERE / "kernel/pvr.sha256").read_text().splitlines():
        expected, name = line.split()
        path = stock / name
        st = path.lstat()
        if not stat.S_ISREG(st.st_mode) or not 0 < st.st_size <= 2**20:
            raise ValueError(f"invalid J13 graphics input {name}")
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != expected:
            raise ValueError(f"mismatched J13 graphics input {name}")
        if path.name in ("pvrsrvkm.ko", GLES) and BUILD not in data:
            raise ValueError(f"wrong SGX540 DDK version in {name}")
        files[name] = data
    return files


def pack_boot_files(files: dict[str, bytes], mode: int) -> bytes:
    """Keep the bootloader's raw newc layout and fit beside the stock backup."""
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w", format=tarfile.USTAR_FORMAT) as archive:
        for name, data in sorted(files.items()):
            entry = tarfile.TarInfo(name)
            entry.size = len(data)
            entry.mode = mode
            archive.addfile(entry, io.BytesIO(data))
    return gzip.compress(stream.getvalue(), compresslevel=9, mtime=0)


def add_to_boot(files: dict, stage: Path, stock: Path) -> None:
    mode = os.environ.get("J13_PVR", "auto")
    if mode not in ("0", "1", "auto"):
        raise ValueError("J13_PVR must be auto, 0 or 1")
    if mode == "0" or (mode == "auto" and not (stock / "system/vendor/bin/pvrsrvctl").exists()):
        return
    drivers = driver_files(stock)
    # Default to our ARM32 declarations. A caller can still cross-check the
    # exact same build with Linux UAPI and Khronos development headers.
    headers = []
    if os.environ.get("J13_PVR_INCLUDE"):
        include = Path(os.environ["J13_PVR_INCLUDE"])
        headers = ["-DJ13_PVR_SYSTEM_HEADERS", "-I", include, "-I", include / "arm-linux-gnueabihf"]
    clang = os.environ.get("J13_PVR_CC", "clang")
    if not shutil.which(clang) or not shutil.which("ld.lld"):
        if mode == "1":
            raise ValueError("J13_PVR=1 needs clang and ld.lld")
        print("J13 clang or ld.lld unavailable. Building the CPU dashboard.")
        return
    with tempfile.TemporaryDirectory(dir=stage) as temporary:
        binary = Path(temporary) / "pvr-render"
        subprocess.run([
            clang, "--target=armv7a-linux-androideabi19", "-marm", "-fuse-ld=lld",
            "-fPIE", "-pie", "-ffreestanding", "-nostdlib", "-O2", "-Wall", "-Wextra", "-Werror",
            *headers,
            "-Wl,--hash-style=sysv,-z,max-page-size=4096,--no-undefined,--dynamic-linker=/system/bin/linker",
            HERE / "runtime/pvr-start.c", HERE / "runtime/pvr-render.c",
            "-L", stock / "system/vendor/lib/egl", "-L", stock / "system/lib",
            "-l:" + EGL, "-l:" + GLES, "-l:libhardware.so", "-lc", "-o", binary,
        ], check=True)
        worker = binary.read_bytes()
        if worker[:7] != b"\x7fELF\x01\x01\x01" or worker[16:20] != b"\x03\x00\x28\x00" or (
                b"/system/bin/linker\0" not in worker):
            raise ValueError("expected an ARM32 Bionic graphics executable")
    for name, data in drivers.items():
        for directory in Path(name).parents:
            if directory != Path("."):
                files[str(directory)] = b"", stat.S_IFDIR | 0o755
        if not name.endswith(".so"):
            mode_bits = 0o755 if "/bin/" in name else 0o644
            files[name] = data, stat.S_IFREG | mode_bits
    files["opt/diamond/bin/pvr-render"] = worker, stat.S_IFREG | 0o755
    # pvrsrvctl creates /data/pvrsrv on startup. Give it a private directory
    # in the RAM root. The tablet's persistent storage mounts under /mnt.
    files["data"] = b"", stat.S_IFDIR | 0o700
    # This Bionic build reads the property trie before main(), even in
    # pvrsrvctl. An empty area has a 128-byte header and a 20-byte root node.
    # Pack the 128 KiB of mostly zero padding with the read-only libraries
    # so it doesn't occupy that much space in the bootloader's raw ramdisk.
    header = struct.pack("<4I", 20, 0, 0x504F5250, 0xFC6ED0AB)
    libs = {name: data for name, data in drivers.items() if name.endswith(".so")}
    libs["etc/pvr-properties"] = header.ljust(128 * 1024, b"\0")
    files["etc/pvr-libs.tar.gz"] = pack_boot_files(libs, 0o444), stat.S_IFREG | 0o600
    # With no ro.board.platform, libhardware selects gralloc.default.
    files["vendor"] = b"/system/vendor", stat.S_IFLNK | 0o777
    files["system/vendor/lib/hw/gralloc.default.so"] = b"gralloc.ATM702X.so", stat.S_IFLNK | 0o777
    print("J13 boot includes the stock SGX540 1.12@2701748 driver and GLES2 worker.")
