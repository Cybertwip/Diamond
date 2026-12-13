#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Produce a Diamond TV update for an already installed Diamond boot manager."""
import argparse
import hashlib
import os
from pathlib import Path
import struct
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
PUBLIC = HERE.parent / "j36-ultra/resources/update-public.pem"
BOARD = b"vizio-m260va-mx"
NAME = "DIAMOND.CTW"


def linux_payload(kernel, dtb, initrd):
    if len(kernel) < 48:
        raise ValueError("Missing ARM boot header")
    magic, start, end = struct.unpack_from("<III", kernel, 36)
    if magic != 0x016f2818 or end-start != len(kernel):
        raise ValueError("Invalid ARM zImage")
    if len(dtb) < 40 or struct.unpack_from(">II", dtb) != (0xd00dfeed, len(dtb)):
        raise ValueError("Invalid device tree")
    if len(initrd) < 18 or not initrd.startswith(b"\x1f\x8b\x08"):
        raise ValueError("Expected a gzip initramfs")
    return struct.pack("<III", len(kernel), len(dtb), len(initrd)) + kernel + dtb + initrd


def sign(payload, version, key, public, *, board=BOARD, ram_only=False):
    if not 0 < version <= 0xffffffff or not 0 < len(payload) <= 0xffffffff - 128:
        raise ValueError("Expected a nonempty firmware image and positive 32-bit version")
    if not 0 < len(board) < 16 or b"\0" in board:
        raise ValueError("Invalid board identity")
    magic = b"DMLX0001" if ram_only else b"DMTV0001"
    header = struct.pack("<8s16sII32s", magic, board, version, len(payload),
                         hashlib.sha256(payload).digest())
    with tempfile.TemporaryDirectory() as folder:
        data = Path(folder) / "manifest"
        sig = data.with_suffix(".sig")
        data.write_bytes(header)
        subprocess.run(["openssl", "pkeyutl", "-sign", "-rawin", "-inkey", key,
                        "-in", data, "-out", sig], check=True)
        subprocess.run(["openssl", "pkeyutl", "-verify", "-pubin", "-rawin", "-inkey", public,
                        "-in", data, "-sigfile", sig], stdout=subprocess.DEVNULL, check=True)
        signature = sig.read_bytes()
    if len(signature) != 64:
        raise ValueError("Expected an Ed25519 signature")
    return header + signature + payload


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", type=int, required=True)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--image", type=Path, help="Linked MT5387 firmware bank image")
    source.add_argument("--kernel", type=Path, help="RAM-only MT5387 Linux zImage")
    parser.add_argument("--dtb", type=Path)
    parser.add_argument("--initramfs", type=Path)
    parser.add_argument("--signing-key", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True, help="Local output directory")
    args = parser.parse_args()
    if args.kernel:
        if not args.dtb or not args.initramfs:
            parser.error("--kernel requires --dtb and --initramfs")
        models = subprocess.check_output(["fdtget", "-t", "s", args.dtb, "/", "compatible"]).split()
        if b"vizio,m260va-mx" not in models or b"mediatek,mt5387" not in models:
            parser.error("The Linux device tree must identify the Vizio M260VA-MX and MT5387")
        payload = linux_payload(args.kernel.read_bytes(), args.dtb.read_bytes(), args.initramfs.read_bytes())
    else:
        if args.dtb or args.initramfs:
            parser.error("--dtb and --initramfs require --kernel")
        payload = args.image.read_bytes()
        if (payload.startswith((b"\x7fELF", b"!<arch>", b"P935", b"X935", b"DMTV0001", b"DMLX0001")) or
                b"Versatile/PB" in payload or b"Diamond RAM boot" in payload or
                b"MediaTek MT5387\0" not in payload):
            parser.error("Expected the raw linked Diamond MT5387 bank image")
    blob = sign(payload, args.version, args.signing_key, PUBLIC, ram_only=bool(args.kernel))
    args.output.mkdir(parents=True, exist_ok=True)
    dest = args.output / NAME
    if dest.exists() or dest.is_symlink():
        parser.error(f"Refusing to replace {dest}")
    with tempfile.TemporaryDirectory(dir=args.output) as temp:
        staged = Path(temp) / NAME
        staged.write_bytes(blob)
        os.replace(staged, dest)
    print(f"Diamond-only USB update {dest} ({len(blob)} bytes)")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        raise SystemExit(f"Update packaging failed: {exc}")
