# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Prepare a target libusb for cgo without mixing host and target libraries."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

VERSION = "1.0.30"
SHA256 = "fea36f34f9156400209595e300840767ab1a385ede1dc7ee893015aea9c6dbaf"
TRIPLETS = {"windows": "x86_64-w64-mingw32", "linux": "x86_64-linux-gnu"}


def prepare(cache, target, env, jobs):
    triple = TRIPLETS[target]
    cc = env.get("DIAMOND_TOOLS_CC", triple + "-gcc")
    if not shutil.which(cc, path=env.get("PATH")):
        raise ValueError(f"install the {triple} cross toolchain ({cc}) for PLATFORM={target}")
    prefix = cache / triple / VERSION
    env.update(CC=cc, PKG_CONFIG_LIBDIR=str(prefix / "lib/pkgconfig"),
               PKG_CONFIG_PATH="", PKG_CONFIG_SYSROOT_DIR="")
    for key in ("SDKROOT", "MACOSX_DEPLOYMENT_TARGET", "CFLAGS", "CPPFLAGS", "LDFLAGS",
                "CGO_CFLAGS", "CGO_CPPFLAGS", "CGO_LDFLAGS", "CROSS_COMPILE"):
        env.pop(key, None)
    dll = prefix / "bin/libusb-1.0.dll"
    if not (prefix / "COPYING").is_file() or (target == "windows" and not dll.is_file()):
        cache.mkdir(parents=True, exist_ok=True)
        filename = f"libusb-{VERSION}.tar.bz2"
        archive = cache / filename
        with tempfile.TemporaryDirectory(prefix="usb-", dir=cache) as tmp:
            work = Path(tmp)
            download = archive
            if not archive.is_file():
                download = work / filename
                url = f"https://github.com/libusb/libusb/releases/download/v{VERSION}/{filename}"
                subprocess.run(["curl", "--fail", "--location", "--retry", "3", "--output",
                                download, url], check=True, env=env)
            if hashlib.sha256(download.read_bytes()).hexdigest() != SHA256:
                raise ValueError(f"unexpected libusb source digest in {download}")
            if download != archive:
                os.replace(download, archive)
            subprocess.run(["tar", "xjf", archive], cwd=work, env=env, check=True)
            source = work / f"libusb-{VERSION}"
            command = ["./configure", "--host=" + triple, "--prefix=" + str(prefix),
                       "--disable-static", "--enable-shared"]
            if target == "linux":
                command += ["--disable-udev"]
            subprocess.run(command, cwd=source, check=True, env=env)
            subprocess.run(["make", f"-j{jobs}", "install"], cwd=source, check=True, env=env)
            shutil.copyfile(source / "COPYING", prefix / "COPYING")
    return (dll, prefix / "COPYING") if target == "windows" else ()
