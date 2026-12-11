#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Stage the upstream standalone static ARMhf 7-Zip and corresponding source."""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import struct
import sys
import tarfile
import tempfile
import urllib.error
import urllib.request

VERSION = "26.06"
RELEASE = f"https://github.com/ip7z/7zip/releases/download/{VERSION}/"
# Exact asset lengths/digests published in the official ip7z/7zip release.
BINARY_ARCHIVE = ("7z2606-linux-arm.tar.xz", 1_211_336,
                  "aeac17d8740c10419fb15759d2831a5221e7b8c0fd3f665cb0564fcec5832c59")
SOURCE_ARCHIVE = ("7z2606-src.tar.xz", 1_567_328,
                  "a4e374c8f864f51df48c2cfd0e1413ec3b2ea030deae852d6a655402ebb61ac4")
BINARY_BYTES = 2_010_564
BINARY_SHA256 = "730e2c5d7fc133c8dfa44aaa4e7ac583532baf7e81b53621fe5b778fe67ae02a"
LICENSE_SHA256 = "1790374e5352329cedb46ee3808930a88e9ca2f08b82b10fcf5cf605d2c301b1"
ASSETS = (BINARY_ARCHIVE, SOURCE_ARCHIVE)


def sha(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def regular_matches(path, size, digest):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(f"Refusing a special or linked cache entry: {path}")
    return info.st_size == size and sha(path) == digest


def download(cache, asset):
    name, size, digest = asset
    target = cache / name
    if regular_matches(target, size, digest):
        return target
    with tempfile.NamedTemporaryFile(dir=cache, prefix=".download-", delete=False) as temporary:
        path = Path(temporary.name)
        try:
            request = urllib.request.Request(RELEASE + name, headers={"User-Agent": "Diamond-build/7zip"})
            with urllib.request.urlopen(request, timeout=60) as received:
                # Every transfer is SHA-pinned and bounded by the known size.
                remaining = size
                while remaining:
                    block = received.read(min(remaining, 64 * 1024))
                    if not block:
                        raise ValueError(f"Truncated 7-Zip release asset: {name}")
                    temporary.write(block)
                    remaining -= len(block)
                if received.read(1):
                    raise ValueError(f"Oversized 7-Zip release asset: {name}")
            temporary.flush()
            if not regular_matches(path, size, digest):
                raise ValueError(f"7-Zip release SHA-256 mismatch: {name}")
            os.replace(path, target)
        finally:
            path.unlink(missing_ok=True)
    return target


def validate_static_armhf(data):
    if len(data) < 52 or data[:7] != b"\x7fELF\x01\x01\x01":
        raise ValueError("7-Zip is not little-endian ELF32")
    kind, machine, version, entry, phoff, _, flags, ehsize, phsize, phnum, *_ = struct.unpack_from(
        "<HHIIIIIHHHHHH", data, 16)
    if ((kind, machine, version, ehsize, phsize) != (2, 40, 1, 52, 32)
            or flags & 0xFF000000 != 0x05000000
            or flags & 0x600 != 0x400
            or phoff < ehsize or not 1 <= phnum <= 64 or phoff + phsize * phnum > len(data)):
        raise ValueError("7-Zip is not an ARM EABI5 hard-float executable")
    code = entry & ~1
    have_executable_load = False
    for index in range(phnum):
        kind, offset, virtual, _, filesz, memsz, mode, _ = struct.unpack_from(
            "<IIIIIIII", data, phoff + index * phsize)
        if kind in (2, 3):  # PT_DYNAMIC / PT_INTERP
            raise ValueError("7-Zip must be self-contained and statically linked")
        if kind == 1:
            if filesz > memsz or offset + filesz > len(data):
                raise ValueError("Invalid 7-Zip ELF program segment")
            if mode & 1 and virtual <= code < virtual + filesz:
                have_executable_load = True
    if not have_executable_load:
        raise ValueError("7-Zip ELF entry point is not in an executable segment")


def read_release_members(archive):
    with tarfile.open(archive, "r:xz") as source:
        selected = {}
        limits = {"7zzs": BINARY_BYTES, "License.txt": 16 * 1024}
        for member in source:
            if member.name not in limits:
                continue
            if member.name in selected or not member.isfile() or not 0 < member.size <= limits[member.name]:
                raise ValueError(f"Invalid 7-Zip archive member: {member.name}")
            with source.extractfile(member) as stream:
                selected[member.name] = stream.read()
        if set(selected) != set(limits):
            raise ValueError("Pinned archive lacks the standalone 7zzs or its license")
    binary, license_text = selected["7zzs"], selected["License.txt"]
    validate_static_armhf(binary)
    if (len(binary) != BINARY_BYTES or hashlib.sha256(binary).hexdigest() != BINARY_SHA256
            or hashlib.sha256(license_text).hexdigest() != LICENSE_SHA256):
        raise ValueError("Pinned 7-Zip binary or license member failed verification")
    return binary, license_text


def install_file(target, mode, write):
    if target.is_symlink() or (target.exists() and not target.is_file()):
        raise ValueError(f"Refusing to replace a linked or non-regular file: {target}")
    with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".sevenzip-", delete=False) as file:
        temp = Path(file.name)
        try:
            write(file)
            file.flush()
            temp.chmod(mode)
            os.replace(temp, target)
        finally:
            temp.unlink(missing_ok=True)


def prepare(cache_root: Path, binary_dir: Path, notice_dir: Path):
    cache = cache_root / VERSION
    cache.mkdir(parents=True, exist_ok=True)
    if cache.is_symlink() or not cache.is_dir():
        raise ValueError("7-Zip cache version must be a regular directory")
    with open(cache / ".lock", "a+b", opener=lambda name, flags: os.open(name, flags | os.O_NOFOLLOW, 0o600)) as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        asset_paths = [download(cache, asset) for asset in ASSETS]
        binary, license_text = read_release_members(asset_paths[0])
        for directory in (binary_dir, notice_dir):
            directory.mkdir(parents=True, exist_ok=True)
            if directory.is_symlink() or not directory.is_dir():
                raise ValueError(f"7-Zip stage destination must be a regular directory: {directory}")
        alias = binary_dir / "7z"
        if os.path.lexists(alias) and (not alias.is_symlink() or os.readlink(alias) != "7zz"):
            raise ValueError(f"Refusing to replace a different archive command: {alias}")
        install_file(binary_dir / "7zz", 0o755, lambda file: file.write(binary))
        if not alias.is_symlink():
            alias.symlink_to("7zz")
        install_file(notice_dir / "License.txt", 0o644, lambda file: file.write(license_text))
        def copy_source(output):
            with asset_paths[1].open("rb") as source:
                shutil.copyfileobj(source, output)
        install_file(notice_dir / SOURCE_ARCHIVE[0], 0o644, copy_source)
        receipt = {
            "schema": "diamond.7zip.upstream.v1", "version": VERSION,
            "architecture": "ARM32 EABI5 (armhf)", "linkage": "static",
            "binary": {"installed": "7zz", "upstream_member": "7zzs",
                       "size_bytes": BINARY_BYTES, "sha256": BINARY_SHA256},
            "binary_archive": {"url": RELEASE + BINARY_ARCHIVE[0], "size_bytes": BINARY_ARCHIVE[1],
                               "sha256": BINARY_ARCHIVE[2]},
            "source_archive": {"url": RELEASE + SOURCE_ARCHIVE[0], "size_bytes": SOURCE_ARCHIVE[1],
                               "sha256": SOURCE_ARCHIVE[2], "installed": SOURCE_ARCHIVE[0]},
            "license": {"installed": "License.txt", "sha256": LICENSE_SHA256},
        }
        install_file(notice_dir / "UPSTREAM.json", 0o644,
                     lambda file: file.write((json.dumps(receipt, indent=2, sort_keys=True) + "\n").encode()))
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", required=True, type=Path)
    parser.add_argument("--bin-dir", required=True, type=Path)
    parser.add_argument("--notice-dir", required=True, type=Path)
    args = parser.parse_args()
    try:
        prepare(args.cache, args.bin_dir, args.notice_dir)
    except (OSError, ValueError, tarfile.TarError, urllib.error.URLError) as exc:
        print(f"7-Zip staging failed: {exc}", file=sys.stderr)
        return 1
    print(f"Staged pinned 7-Zip {VERSION} static ARMhf executable: {args.bin_dir / '7zz'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
