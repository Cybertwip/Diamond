#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Publish signed, versioned Diamond boot or shared apps updates for SD and USB."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import ctypes
import errno
import fcntl
import hashlib
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
from typing import NamedTuple


PUBLIC_KEY = Path(__file__).resolve().parents[1] / "j36-ultra/resources/update-public.pem"
DEFAULT_KEY = Path.home() / "Library/Application Support/PowerEngine/Licensing/keys/diamond-j36-update.pem"
BOARDS = {"alcatel-pixi7": 1, "j36-ultra": 2, "joinet-j13": 3}
APPS, BOOT = 1, 2
BLOCK = 4 << 20
HEADER = struct.Struct("<8sBBHQQI32s")
PART = struct.Struct("<8sBQ")
SIGNATURE = 64
MAGIC, PART_MAGIC = b"DMCTW003", b"DMBLK003"
ZERO_HASH = hashlib.sha256(bytes(BLOCK)).digest()


def signing_key() -> Path:
    return Path(os.environ.get("DIAMOND_UPDATE_KEY") or os.environ.get("J36_UPDATE_KEY") or DEFAULT_KEY)


def openssl():
    return os.environ.get("OPENSSL") or next((path for path in
        ("/usr/local/opt/openssl@3/bin/openssl", "/opt/homebrew/opt/openssl@3/bin/openssl")
        if Path(path).is_file()), "openssl")


def _signature(body, public_key, *, key=None, signature=None):
    # Ed25519 requires a seekable input. Verify the result with the exact key
    # embedded in the early boot verifier before publishing either component.
    with tempfile.TemporaryDirectory(prefix="diamond-ctw-") as tmp:
        message, sig = Path(tmp) / "manifest", Path(tmp) / "signature"
        message.write_bytes(body)
        base = [openssl(), "pkeyutl", "-rawin", "-in", message]
        if signature is None:
            signature = subprocess.check_output([*base, "-sign", "-inkey", key or signing_key()],
                                                stdin=subprocess.DEVNULL)
        if len(signature) != SIGNATURE:
            raise ValueError("Expected Ed25519 signature")
        sig.write_bytes(signature)
        check = subprocess.run([*base, "-verify", "-pubin", "-inkey", public_key, "-sigfile", sig],
                               capture_output=True)
        if check.returncode:
            raise ValueError("CTW signature does not match the pinned update key")
        return signature


def _require_regular(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Expected a regular file at {path}")


def _check_target(kind, arch, board, version):
    if arch not in (32, 64) or not isinstance(version, int) or not 0 < version < 1 << 64:
        raise ValueError("Expected a supported architecture and positive 64-bit version")
    if (kind == APPS and board != 0) or (kind == BOOT and
            (board not in BOARDS.values() or (arch == 64 and board != BOARDS["alcatel-pixi7"]))):
        raise ValueError("Unsupported CTW target")


class Manifest(NamedTuple):
    arch: int
    version: int
    size: int
    hashes: tuple[bytes, ...]
    signed: bytes


def _read(path, public_key, kind=APPS, board=0):
    _require_regular(path)
    with path.open("rb") as stream:
        header = stream.read(HEADER.size)
        if len(header) != HEADER.size:
            raise ValueError("Incomplete CTW header")
        magic, role, arch, target, version, size, block, _ = HEADER.unpack(header)
        if (magic, role, target, block) != (MAGIC, kind, board, BLOCK) or not size:
            raise ValueError("Incompatible CTW header")
        _check_target(kind, arch, board, version)
        count = (size + BLOCK - 1) // BLOCK
        expected = HEADER.size + 32 * count + SIGNATURE + (size if kind == BOOT else 0)
        if os.fstat(stream.fileno()).st_size != expected or count > 1 << 20:
            raise ValueError("Invalid CTW length")
        hashes = stream.read(32 * count)
        body = header + hashes
        signature = _signature(body, public_key, signature=stream.read(SIGNATURE))
    return Manifest(arch, version, size, tuple(hashes[i:i + 32] for i in range(0, len(hashes), 32)),
                    body + signature)


@contextmanager
def _stage(destination):
    # Lock the parent so the version check and the rename are a single
    # transaction even when two workers finish in reverse order.
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(destination.parent, os.O_DIRECTORY | os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        if destination.is_symlink():
            raise ValueError("Refusing to replace a linked CTW destination")
        with tempfile.TemporaryDirectory(prefix=".ctw-", dir=destination.parent) as tmp:
            yield Path(tmp)
    finally:
        os.close(fd)


def _swap(staged, directory):
    if not directory.exists() or not any(directory.iterdir()):
        os.replace(staged, directory)
        return
    # An ordinary rename cannot replace a non-empty directory. Exchange
    # siblings so an interruption leaves one complete generation visible.
    libc = ctypes.CDLL(None, use_errno=True)
    if sys.platform == "darwin":
        result = libc.renamex_np(os.fsencode(staged), os.fsencode(directory), 2)  # RENAME_SWAP
    elif sys.platform == "linux" and hasattr(libc, "renameat2"):
        result = libc.renameat2(-100, os.fsencode(staged), -100, os.fsencode(directory), 2)  # RENAME_EXCHANGE
    else:
        raise OSError(errno.ENOTSUP, "CTW directory exchange requires macOS or Linux with renameat2")
    if result:
        raise OSError(ctypes.get_errno(), "Could not atomically exchange CTW directories")


def _prior(directory, public_key):
    if not directory.exists() or not any(directory.iterdir()):
        return None
    previous = _read(directory / "apps.ctw", public_key)
    allowed = {"apps.ctw", *(h.hex() + ".ctw" for h in previous.hashes)}
    for item in directory.iterdir():
        _require_regular(item)
        if item.name not in allowed:
            raise ValueError(f"Unexpected file in managed CTW directory: {item}")
    return previous


def _check_version(previous, arch, version, body=None):
    if previous is not None:
        if previous.arch != arch or previous.version > version:
            raise ValueError("Refusing to replace a newer CTW or another architecture")
        if body and previous.version == version and previous.signed[:-SIGNATURE] != body:
            raise ValueError("The same CTW version cannot identify different content")


def _zero(digest, length):
    return digest == (ZERO_HASH if length == BLOCK else hashlib.sha256(bytes(length)).digest())


def _reuse(source, dest, arch, version, digest, length):
    if source.is_symlink() or not source.is_file() or source.stat().st_size != PART.size + length:
        return False
    with source.open("rb") as stream:
        magic, bits, origin = PART.unpack(stream.read(PART.size))
        if (magic, bits) != (PART_MAGIC, arch) or not 0 < origin <= version:
            return False
        if hashlib.sha256(stream.read(length)).digest() != digest:
            return False
        try:
            os.link(source, dest)
        except OSError:
            stream.seek(0)
            dest.write_bytes(stream.read())
    return True


def _produce(image, kind, arch, board, version, key, public_key, previous, output, old_dir=None):
    _require_regular(image)
    _check_target(kind, arch, board, version)
    _check_version(previous, arch, version)
    hashes = bytearray()
    digest = hashlib.sha256()
    with image.open("rb") as source, output.open("xb") as stream:
        before = os.fstat(source.fileno())
        size = before.st_size
        if size == 0:
            raise ValueError("Cannot sign an empty image")
        if kind == BOOT:
            stream.seek(HEADER.size + 32 * ((size + BLOCK - 1) // BLOCK) + SIGNATURE)
        while data := source.read(BLOCK):
            digest.update(data)
            block_hash = hashlib.sha256(data).digest()
            hashes.extend(block_hash)
            if kind == BOOT:
                stream.write(data)
            elif not _zero(block_hash, len(data)):
                part = output.parent / (block_hash.hex() + ".ctw")
                if not part.exists() and not _reuse(
                        old_dir / part.name, part, arch, version, block_hash, len(data)):
                    with part.open("xb") as chunk:
                        chunk.write(PART.pack(PART_MAGIC, arch, version))
                        chunk.write(data)
        after = image.stat()
        if (not os.path.samestat(before, after) or before.st_mtime_ns != after.st_mtime_ns
                or size != after.st_size or source.tell() != size):
            raise ValueError("Image changed during CTW generation")
        body = HEADER.pack(MAGIC, kind, arch, board, version, size, BLOCK, digest.digest()) + hashes
        _check_version(previous, arch, version, body)
        stream.seek(0)
        stream.write(body)
        stream.write(_signature(body, public_key, key=key))
        stream.flush()
        os.fsync(stream.fileno())


def publish_apps(image: Path, directory: Path, arch: int, version: int, *,
                 key=None, public_key=PUBLIC_KEY) -> Path:
    """Replace a complete architecture update with a signed index and deduplicated blocks."""
    directory = Path(directory)
    with _stage(directory) as staged:
        previous = _prior(directory, public_key)
        _produce(Path(image), APPS, arch, 0, version, key, public_key, previous,
                 staged / "apps.ctw", directory)
        _swap(staged, directory)
    return directory / "apps.ctw"


def publish_boot(image: Path, destination: Path, arch: int, board: str, version: int, *,
                 key=None, public_key=PUBLIC_KEY) -> Path:
    """Write the signed board manifest and boot.img as a single update.ctw."""
    destination = Path(destination)
    if board not in BOARDS:
        raise ValueError("Unknown CTW board")
    ident = BOARDS[board]
    with _stage(destination) as staged:
        previous = _read(destination, public_key, BOOT, ident) if destination.exists() else None
        output = staged / "update.ctw"
        _produce(Path(image), BOOT, arch, ident, version, key, public_key, previous, output)
        os.replace(output, destination)
    return destination


def export_delta(directory: Path, previous_manifest: Path, destination: Path, *,
                 public_key=PUBLIC_KEY) -> Path:
    """Export the signed target index and only blocks changed at their respective offsets."""
    directory, destination = Path(directory), Path(destination)
    previous = _read(Path(previous_manifest), public_key)
    current = _read(directory / "apps.ctw", public_key)
    if current.arch != previous.arch or current.version <= previous.version:
        raise ValueError("Delta requires a newer update for the same architecture")
    with _stage(destination) as staged:
        if destination.exists() and any(destination.iterdir()):
            raise ValueError("Expected an empty delta destination")
        for index, digest in enumerate(current.hashes):
            length = min(BLOCK, current.size - index * BLOCK)
            if ((index < len(previous.hashes) and digest == previous.hashes[index]) or _zero(digest, length)):
                continue
            part = staged / (digest.hex() + ".ctw")
            if not part.exists() and not _reuse(
                    directory / part.name, part, current.arch, current.version, digest, length):
                raise ValueError(f"Missing or corrupt CTW block {index}")
        (staged / "apps.ctw").write_bytes(current.signed)
        _swap(staged, destination)
    return destination / "apps.ctw"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("boot", "apps"):
        sub = commands.add_parser(command)
        sub.add_argument("image", type=Path)
        sub.add_argument("destination", type=Path, help="update.ctw for boot, update/ directory for apps")
        sub.add_argument("--architecture", type=int, required=True, choices=(32, 64))
        sub.add_argument("--version", type=int, required=True)
        if command == "boot":
            sub.add_argument("--board", choices=BOARDS, required=True)
    delta = commands.add_parser("delta", help="Export changed blocks using a previous signed apps.ctw")
    delta.add_argument("directory", type=Path)
    delta.add_argument("previous_manifest", type=Path)
    delta.add_argument("destination", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "delta":
            print(export_delta(args.directory, args.previous_manifest, args.destination))
        elif args.command == "boot":
            print(publish_boot(args.image, args.destination, args.architecture, args.board, args.version))
        else:
            print(publish_apps(args.image, args.destination, args.architecture, args.version))
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
