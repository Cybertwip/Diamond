#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Offline dm-verity v1 sealing/verification for the read-only Pixi7 apps image.

The ext4 data starts at offset zero; the root-first hash tree follows it on
4096-byte boundaries. No superblock, FEC, or untrusted runtime hash metadata.
The root digest and salt are stored in the matching boot ramdisk, not trusted
from the system partition. Verification needs no device-mapper privileges.
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import subprocess

BLOCK = 4096
FANOUT = BLOCK // 32
MIB = 1024 * 1024
MAX_BYTES = 2 * 1024 * MIB
KEYS = {"verity_data_blocks", "verity_root_hash", "verity_salt"}


def levels(blocks):
    if type(blocks) is not int or not 2 <= blocks <= MAX_BYTES // BLOCK:
        raise ValueError("invalid verity data block count")
    result = []
    while blocks > 1:
        blocks = (blocks + FANOUT - 1) // FANOUT
        result.append(blocks)
    return result  # leaves first; on disk reverse this order


def tree_end_bytes(blocks):
    return (blocks + sum(levels(blocks))) * BLOCK


def image_bytes(blocks):
    # The flash transport requires whole-MiB images. Keep padding outside
    # the mapped filesystem and hash tree; the pinned geometry is unchanged.
    return ((tree_end_bytes(blocks) + MIB - 1) // MIB) * MIB


def data_capacity(partition_bytes):
    # The shared ext4 builder requires a whole-MiB capacity. Reserve a
    # conservative whole-MiB hash-tree budget based on the full slot size.
    if not 16 * MIB <= partition_bytes <= MAX_BYTES or partition_bytes % MIB:
        raise ValueError("invalid apps partition size for verity")
    reserve = ((sum(levels(partition_bytes // BLOCK)) * BLOCK + MIB - 1) // MIB) * MIB
    if partition_bytes - reserve < 16 * MIB:
        raise ValueError("apps partition has insufficient space for the verity tree")
    return partition_bytes - reserve


def validate_fields(values):
    if not KEYS <= values.keys():
        raise ValueError("incomplete boot-pinned verity configuration")
    n = values["verity_data_blocks"]
    if not re.fullmatch(r"[1-9][0-9]{0,6}", n):
        raise ValueError("invalid verity data block count")
    n = int(n)
    for key in ("verity_root_hash", "verity_salt"):
        if not re.fullmatch(r"[0-9a-f]{64}", values[key]):
            raise ValueError("invalid boot-pinned verity digest/salt")
    capacity = int(values["num_sectors"]) * 512
    if image_bytes(n) > capacity or capacity > MAX_BYTES:
        raise ValueError("verity data and hash tree do not fit the pinned partition")
    return n, bytes.fromhex(values["verity_root_hash"]), bytes.fromhex(values["verity_salt"])


def digest(salt, block):
    if len(block) != BLOCK:
        raise ValueError("short verity block")
    return hashlib.sha256(salt + block).digest()


def hash_blocks(hashes):
    result = []
    for i in range(0, len(hashes), FANOUT):
        result.append(b"".join(hashes[i:i + FANOUT]).ljust(BLOCK, b"\0"))
    return result


def seal(image, partition_bytes, *, salt=None):
    """Append a hash tree to a private, already fsck-checked regular ext4 image."""
    image = Path(image)
    info = image.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size % BLOCK:
        raise ValueError("verity sealing requires a private block-aligned regular image")
    n = info.st_size // BLOCK
    sizes = levels(n)
    if image_bytes(n) > partition_bytes or partition_bytes > MAX_BYTES:
        raise ValueError("verity tree exceeds system partition")
    salt = secrets.token_bytes(32) if salt is None else salt
    if len(salt) != 32:
        raise ValueError("invalid salt")
    with image.open("r+b") as f:
        leaves = [digest(salt, f.read(BLOCK)) for _ in range(n)]
        tree = []
        hashes = leaves
        for size in sizes:
            blocks = hash_blocks(hashes)
            if len(blocks) != size:
                raise ValueError("internal verity tree geometry mismatch")
            tree.append(blocks)
            hashes = [digest(salt, b) for b in blocks]
        if len(hashes) != 1:
            raise ValueError("verity tree has no unique root")
        root = hashes[0]
        for layer in reversed(tree):
            for b in layer:
                f.write(b)
        f.write(bytes(image_bytes(n) - tree_end_bytes(n)))
        f.flush()
        os.fsync(f.fileno())
    fields = {"verity_data_blocks": str(n), "verity_root_hash": root.hex(), "verity_salt": salt.hex()}
    verify(image, {**fields, "num_sectors": str(partition_bytes // 512)})
    return fields


def verify(image, fields):
    """Authenticate every tree and data block against the pinned root.

    Unlike seal(), this traverses top-down from the on-disk root, then checks
    data against the authenticated leaf digests. Rejects even unused padding
    corruption. This is for packaging, installation/update preflight, recovery
    and future OTA use, not normal boot.
    """
    n, root, salt = validate_fields(fields)
    image = Path(image)
    info = image.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_size != image_bytes(n):
        raise ValueError("verity image size differs from the boot-pinned geometry")
    with image.open("rb") as f:
        f.seek(n * BLOCK)
        expected = [root]
        for size in reversed(levels(n)):
            if len(expected) != size:
                raise ValueError("invalid verity tree geometry")
            next_hashes = []
            for i in range(size):
                block = f.read(BLOCK)
                if not hmac.compare_digest(digest(salt, block), expected[i]):
                    raise ValueError("verity hash tree authentication failed")
                next_hashes.extend(block[j:j + 32] for j in range(0, BLOCK, 32))
            # Determine the number of real entries in this level using the
            # next lower level (or number of data blocks for the last level).
            lower = sizes_for_layer(n, size)
            if any(h != bytes(32) for h in next_hashes[lower:]):
                raise ValueError("nonzero verity tree padding")
            expected = next_hashes[:lower]
        if len(expected) != n or f.tell() != tree_end_bytes(n):
            raise ValueError("verity tree length mismatch")
        if f.read() != bytes(image_bytes(n) - tree_end_bytes(n)):
            raise ValueError("nonzero flash alignment padding")
        f.seek(0)
        for i, want in enumerate(expected):
            if not hmac.compare_digest(digest(salt, f.read(BLOCK)), want):
                raise ValueError(f"verity data block {i} authentication failed")
    return info.st_size


def verify_standard(image, fields):
    """Independently check the generated format with cryptsetup's verifier.

    Required when publishing a new sealed image on the Linux build worker.
    No device mapping, mount, or elevated privileges are needed.
    """
    n, root, salt = validate_fields(fields)
    tool = shutil.which("veritysetup")
    if not tool:
        raise ValueError("veritysetup is required for image publication; install cryptsetup-bin on the Linux build worker")
    command = [tool, "--no-superblock", "--format=1", "--hash=sha256",
               "--data-block-size=4096", "--hash-block-size=4096",
               f"--data-blocks={n}", f"--hash-offset={n*BLOCK}", f"--salt={salt.hex()}",
               "verify", str(image), str(image), root.hex()]
    result = subprocess.run(command, capture_output=True, text=True, timeout=300)
    if result.returncode:
        raise ValueError("veritysetup rejected the generated image: " + (result.stdout + result.stderr)[-3000:])


def sizes_for_layer(n, size):
    sizes = [n, *levels(n)]
    # n >= 2 and each successive level strictly decreases.
    return sizes[sizes.index(size) - 1]


def validate_tree_policy(tree):
    """Preserve the previous boot verifier's path/link policy at build time."""
    tree = Path(tree).resolve(strict=True)
    runtime = tree / "opt/diamond/runtime"
    metadata = {"etc/diamond-apps-release", "etc/diamond-apps-board",
                "etc/diamond-apps.links", "etc/diamond-apps.sha256", "etc/diamond-component-content"}
    supervisor = "opt/diamond/bin/diamond-app-supervisor"
    if runtime.is_symlink() or not runtime.is_dir():
        raise ValueError("missing private runtime directory")
    for base, dirs, files in os.walk(tree, followlinks=False):
        for name in dirs + files:
            path = Path(base) / name
            rel = path.relative_to(tree).as_posix()
            if any(not 32 <= ord(c) <= 126 or c == "\\" for c in rel):
                raise ValueError(f"unsupported apps path: {rel!r}")
            mode = path.lstat().st_mode
            if (rel.startswith(("opt/diamond/runtime/usr/lib/firmware/", "opt/diamond/runtime/usr/lib/modules/",
                                "opt/diamond/runtime/lib/firmware/", "opt/diamond/runtime/lib/modules/"))
                    or rel.endswith((".ko", ".ko.xz", ".ko.gz", ".ko.zst"))):
                raise ValueError(f"device firmware or module in tablet apps: {rel}")
            if stat.S_ISDIR(mode):
                continue
            if stat.S_ISLNK(mode):
                target = os.readlink(path)
                if (not target or os.path.isabs(target) or
                        any(not 32 <= ord(c) <= 126 or c == "\\" for c in target) or
                        not rel.startswith("opt/diamond/runtime/") or
                        not Path(os.path.abspath(path.parent / target)).is_relative_to(runtime) or
                        not path.resolve(strict=True).is_relative_to(runtime) or
                        path.resolve(strict=True) == runtime):
                    raise ValueError(f"unsupported or escaping apps link: {rel}")
            elif (not stat.S_ISREG(mode) or path.lstat().st_nlink != 1 or
                  not (rel in metadata or rel == supervisor or
                       rel.startswith(("opt/diamond/runtime/", "opt/diamond/share/licenses/")))):
                raise ValueError(f"unsupported apps object: {rel}")
    if not (tree / supervisor).is_file() or not (tree / supervisor).stat().st_mode & 0o111:
        raise ValueError(f"missing executable apps file: {supervisor}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("verify",))
    parser.add_argument("image", type=Path)
    parser.add_argument("config", type=Path, help="matching trusted boot's apps-runtime.conf")
    args = parser.parse_args()
    from apps import validate_config
    try:
        fields = validate_config(args.config.read_bytes())
        size = verify(args.image, fields)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"Apps verification failed: {exc}\n")
    print(f"Complete dm-verity image verification passed: {size} bytes")


if __name__ == "__main__":
    main()
