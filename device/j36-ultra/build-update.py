#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Build a mountable Linux ROMFS followed by an authenticated J36 update manifest."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile

CHUNK = 1 << 20
APPS_LIMIT = 1200 * CHUNK
BOOT_LIMIT = 9 * CHUNK
BOARD = Path(__file__).resolve().parent
KEY = Path.home() / "Library/Application Support/PowerEngine/Licensing/keys/diamond-j36-update.pem"


def inode(next_node, kind, child, size, name):
    # The target reads data at fixed offsets. Each name needs a NUL in its 16-byte field.
    if len(name) >= 16:
        raise ValueError("ROMFS name exceeds the fixed update header")
    data = bytearray(struct.pack(">4I", next_node | kind, child, size, 0) + name.ljust(16, b"\0"))
    struct.pack_into(">I", data, 12, -sum(struct.unpack(">8I", data)) & 0xffffffff)
    return data


def main():
    p = argparse.ArgumentParser()
    p.add_argument("destination", type=Path)
    p.add_argument("artifacts", type=Path)
    p.add_argument("loader", type=Path)
    p.add_argument("payload", type=Path)
    args = p.parse_args()
    root = args.artifacts
    images = [root / "diamond-apps.img", root / "boot.img"]
    apps, boot = (f.stat().st_size for f in images)
    if not 0 < apps <= APPS_LIMIT or apps % CHUNK or not 0 < boot <= BOOT_LIMIT or boot % 512:
        raise ValueError("Invalid J36 image geometry")
    # Full-slot updates remain compatible with installed v1 verifiers. Compact
    # updates use a distinct version and require the matching v2-aware BOOTIMG.
    manifest_magic = b"J36CTW01" if apps == APPS_LIMIT else b"J36CTW02"
    version = (root / "firmware-version.txt").read_text().split()[-1].encode()
    if len(version) != 17:
        raise ValueError("Invalid firmware version")
    openssl = os.environ.get("OPENSSL") or next((x for x in
        ["/usr/local/opt/openssl@3/bin/openssl", "/opt/homebrew/opt/openssl@3/bin/openssl"]
        if Path(x).is_file()), "openssl")
    key = os.getenv("J36_UPDATE_KEY", KEY)
    public = subprocess.check_output([openssl, "pkey", "-in", key, "-pubout"])
    if public.strip() != (BOARD / "resources/update-public.pem").read_bytes().strip():
        raise ValueError("Signing key does not match the verifier in BOOTIMG")
    dest = args.destination
    dest.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest) as tmp:
        tmp = Path(tmp)
        rom = tmp / "update.ctw"
        size = (128 + apps + boot + 1023) & ~1023
        header = bytearray(b"-rom1fs-" + struct.pack(">II", size, 0) + b"DIAMOND_J36".ljust(16,b"\0"))
        header += inode(0, 1, 64, 0, b".")
        header += inode(96 + apps, 2, 0, apps, b"apps.img")
        with images[0].open("rb") as f:
            prefix = header + f.read(512 - len(header))
        struct.pack_into(">I", header, 12, -sum(struct.unpack(">128I", prefix)) & 0xffffffff)
        hashes = bytearray()
        digest = hashlib.sha256()
        with rom.open("wb") as out:
            def write(data):
                out.write(data)
                digest.update(data)
            write(header)
            for i, image in enumerate(images):
                if i:
                    write(inode(0, 2, 0, boot, b"boot.img"))
                with image.open("rb") as f:
                    while block := f.read(CHUNK):
                        hashes.extend(hashlib.sha256(block).digest())
                        write(block)
            write(bytes(size - out.tell()))
            manifest = manifest_magic + struct.pack(">III", size, apps, boot) + version + digest.digest() + hashes
            path = tmp / "manifest"
            path.write_bytes(manifest)
            sig = subprocess.check_output([openssl, "pkeyutl", "-sign", "-rawin", "-inkey", key, "-in", path])
            if len(sig) != 64:
                raise ValueError("Expected Ed25519 signature")
            out.write(manifest)
            out.write(sig)
            out.flush()
            os.fsync(out.fileno())
        outputs = [*images, args.loader, args.payload, root / "firmware-version.txt"]
        if (root / "apps-image.json").is_file():
            outputs.append(root / "apps-image.json")
        for source in outputs:
            shutil.copy2(source, tmp / source.name)
        names = [source.name for source in outputs] + ["update.ctw"]
        with (tmp / "SHA256SUMS").open("w") as checks:
            for name in names:
                with (tmp / name).open("rb") as f:
                    checks.write(f"{hashlib.file_digest(f, 'sha256').hexdigest()}  {name}\n")
        for name in names + ["SHA256SUMS"]:
            os.replace(tmp / name, dest / name)
    print("Signed USB update:", dest / "update.ctw")
    print(f"Apps image: {apps // CHUNK} MiB / 1200 MiB partition capacity; {manifest_magic.decode()}")
    if manifest_magic == b"J36CTW02":
        print("Compact update requires a v2-aware installed boot verifier; see README.md in the source root.")


if __name__ == "__main__":
    main()
