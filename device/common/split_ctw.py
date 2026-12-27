#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Publish signed, versioned Diamond boot or shared apps updates for SD and USB."""
from __future__ import annotations

import argparse
from collections import defaultdict
from contextlib import contextmanager
import ctypes
import errno
import hashlib
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
from typing import NamedTuple

import ctw_contents
import ctw_components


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
CONTENTS_FILE = "contents.txt"
CONTENTS_TITLE = "Diamond CTW contents"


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

    @property
    def image_digest(self):
        return HEADER.unpack_from(self.signed)[-1]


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
    import fcntl  # Only the publishing host needs POSIX directory locking.
    from release_package import publication_dir
    # Lock the parent so the version check and the rename are a single
    # transaction even when two workers finish in reverse order.
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(destination.parent, os.O_DIRECTORY | os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        if destination.is_symlink():
            raise ValueError("Refusing to replace a linked CTW destination")
        with tempfile.TemporaryDirectory(prefix=".ctw-", dir=publication_dir(destination)) as tmp:
            yield Path(tmp)
    finally:
        os.close(fd)


def _swap(staged, directory):
    if not directory.exists() or not any(directory.iterdir()):
        os.replace(staged, directory)
        return
    # An ordinary rename cannot replace a non-empty directory. Exchange
    # directories so an interruption leaves one complete generation visible.
    libc = ctypes.CDLL(None, use_errno=True)
    if sys.platform == "darwin":
        result = libc.renamex_np(os.fsencode(staged), os.fsencode(directory), 2)  # RENAME_SWAP
    elif sys.platform == "linux" and hasattr(libc, "renameat2"):
        result = libc.renameat2(-100, os.fsencode(staged), -100, os.fsencode(directory), 2)  # RENAME_EXCHANGE
    else:
        raise OSError(errno.ENOTSUP, "CTW directory exchange requires macOS or Linux with renameat2")
    if result:
        raise OSError(ctypes.get_errno(), "Could not atomically exchange CTW directories")


def full_directory(directory: Path) -> Path:
    """Also accept CTW3 releases published before component folders."""
    full = directory / "full"
    if full.is_symlink() or directory.is_symlink():
        raise ValueError("Linked CTW directories are not supported")
    return full if full.is_dir() else directory


def finder_metadata(path):
    # Opening the package in Finder must not block the next signed publish.
    if path.name != ".DS_Store" or path.is_symlink() or not path.is_file():
        return False
    with path.open("rb") as stream:
        return stream.read(8) == b"\0\0\0\1Bud1"


def _prior(directory, public_key):
    if not directory.exists() or not any(directory.iterdir()):
        return None
    full = full_directory(directory)
    previous = _read(full / "apps.ctw", public_key)
    allowed = {"apps.ctw", *(h.hex() + ".ctw" for h in previous.hashes)}
    for item in directory.iterdir():
        if finder_metadata(item):
            continue
        if full != directory and item.is_dir():
            if item != full:
                ctw_components.validate_previous(item, public_key, previous.arch, previous.version)
            continue
        _require_regular(item)
        if item.name == CONTENTS_FILE:
            with item.open("rb") as stream:
                if stream.readline(64) == (CONTENTS_TITLE + "\n").encode():
                    continue
        if full != directory or item.name not in allowed:
            raise ValueError(f"Unexpected file in managed CTW directory: {item}")
    if full != directory:
        for item in full.iterdir():
            _require_regular(item)
            if item.name not in allowed and not finder_metadata(item):
                raise ValueError(f"Unexpected file in full CTW directory: {item}")
    return previous


def _check_version(previous, arch, version, body=None):
    if previous is not None:
        if previous.arch != arch or previous.version > version:
            raise ValueError("Refusing to replace a newer CTW or another architecture")
        if body and previous.version == version and previous.signed[:-SIGNATURE] != body:
            raise ValueError("The same CTW version cannot identify different content")


def _zero(digest, length):
    return digest == (ZERO_HASH if length == BLOCK else hashlib.sha256(bytes(length)).digest())


def _block_ranges(indices):
    start = end = indices[0]
    for index in indices[1:]:
        if index != end + 1:
            yield str(start) if start == end else f"{start}-{end}"
            start = index
        end = index
    yield str(start) if start == end else f"{start}-{end}"


def _describe_apps(meta, descriptions, part=None):
    lines = [CONTENTS_TITLE, f"apps.ctw   Shared apps index   ARM{meta.arch}   Version {meta.version}",
             f"apps.img   {meta.size} bytes   SHA-256 {meta.image_digest.hex()}",
             "", "Image blocks start at 0 and hold up to 4 MiB. All-zero blocks require no file.",
             "One block can contain several apps. Install the signed set or a matching delta.",
             "The labels and example files are for reference only.", ""]
    rows = []
    groups = defaultdict(list)
    for index, digest in enumerate(meta.hashes):
        length = min(BLOCK, meta.size - index * BLOCK)
        name = digest.hex() + ".ctw"
        if _zero(digest, length) or (part and part != name):
            continue
        labels, examples = (["Apps image"], []) if descriptions is None else descriptions.get(
            index, (["Filesystem metadata"], []))
        for label in labels:
            groups[label].append(index)
        sample = "  (" + ", ".join(examples) + ")" if examples else ""
        rows.append(f"{index:5}  {name}  {', '.join(labels)}{sample}")
    if part and not rows:
        raise ValueError("Block is not part of this signed apps update")
    if not part and groups:
        lines.append(f"{'App or component':34}  Blocks")
        for label in sorted(groups, key=str.casefold):
            lines.append(f"{label:34}  {', '.join(_block_ranges(groups[label]))}")
        lines.append("")
    lines.append(f"Block  {'CTW file':68}  Apps and components (example files)")
    return "\n".join(lines + rows) + "\n"


def _check_image(image, meta, *, skip=0):
    digest = hashlib.sha256()
    with image.open("rb") as stream:
        stream.seek(skip)
        while data := stream.read(BLOCK):
            digest.update(data)
    if digest.digest() != meta.image_digest:
        raise ValueError("Image does not match the signed update")


def _component_listing(directory, meta, public_key):
    lines = [CONTENTS_TITLE, f"ARM{meta.arch}   Version {meta.version}", "",
             "Copy selected app folders and their required runtime folders into update/ on SD or USB.",
             "Include component.ctw and every block in each folder. Copy shared runtimes only once.",
             "For a complete replacement copy the contents of full/ into an empty update/."]
    components = {}
    for folder in sorted(directory.iterdir()):
        if folder.name in (CONTENTS_FILE, "full") or finder_metadata(folder):
            continue
        child = ctw_components.read_manifest(folder, public_key)
        if (child.slug, child.arch, child.version) != (folder.name, meta.arch, meta.version):
            raise ValueError("Unexpected component in CTW release")
        components[child.slug] = child
    legacy = components.keys() - ctw_components.PACKAGES
    for title, slugs in (("App folder", ctw_components.APPS), ("Shared runtime", ctw_components.RUNTIMES),
                         ("Legacy component", legacy)):
        selected = sorted(components.keys() & slugs)
        if not selected:
            continue
        lines.extend(["", f"{title:36} {'Files':>7} {'Blocks':>7} {'Payload bytes':>15}"])
        for slug in selected:
            child = components[slug]
            line = f"{slug + '/':36} {child.file_count:7} {len(child.hashes):7} {child.size:15}"
            if slug in ctw_components.APPS:
                required = [dep + "/" for dep in ctw_components.dependencies(slug) if dep in components]
                if required:
                    line += "   requires " + ", ".join(required)
            lines.append(line)
    lines.extend(["", f"full/apps.ctw   {meta.size} bytes   SHA-256 {meta.image_digest.hex()}"])
    return "\n".join(lines) + "\n"


def list_contents(path, image=None, *, public_key=PUBLIC_KEY):
    """Inspect the signed index, optionally selecting one of its adjacent app blocks."""
    path = Path(path)
    if path.is_dir() and full_directory(path) != path:
        return _component_listing(path, _read(path / "full/apps.ctw", public_key), public_key)
    folder = path if path.is_dir() else path.parent
    if (folder / ctw_components.MANIFEST).exists():
        meta = ctw_components.validate_previous(folder, public_key)
        names = [digest.hex() + ".ctw" for digest in meta.hashes]
        if path != folder and path.name != ctw_components.MANIFEST and path.name not in names:
            raise ValueError("Unknown component block")
        return (f"{CONTENTS_TITLE}\n{meta.slug}   ARM{meta.arch}   Version {meta.version}\n"
                f"{meta.file_count} files   {meta.size} bytes   {len(names)} blocks\n" +
                "".join(f"{i:5}  {name}\n" for i, name in enumerate(names)))
    if path.is_dir():
        path /= "apps.ctw" if (path / "apps.ctw").exists() else "update.ctw"
    _require_regular(path)
    with path.open("rb") as stream:
        header = stream.read(HEADER.size)
    part = None
    if header.startswith(PART_MAGIC):
        if not PART.size < path.stat().st_size <= PART.size + BLOCK:
            raise ValueError("Invalid CTW block size")
        if hashlib.sha256(path.read_bytes()[PART.size:]).hexdigest() + ".ctw" != path.name:
            raise ValueError("CTW block does not match its filename")
        part, path = path.name, path.parent / "apps.ctw"
    elif len(header) == HEADER.size and HEADER.unpack(header)[1] == BOOT:
        target = HEADER.unpack(header)[3]
        meta = _read(path, public_key, BOOT, target)
        _check_image(path, meta, skip=len(meta.signed))
        board = next(name for name, ident in BOARDS.items() if ident == target)
        return (f"{CONTENTS_TITLE}\n{path.name}   {board}   ARM{meta.arch}   Version {meta.version}\n"
                f"boot.img   Kernel and ramdisk   {meta.size} bytes   SHA-256 {meta.image_digest.hex()}\n")
    meta = _read(path, public_key)
    if part:
        _, bits, version = PART.unpack_from(header)
        if bits != meta.arch or not 0 < version <= meta.version:
            raise ValueError("Invalid CTW block target or version")
    release = path.parent.parent if path.parent.name == "full" else path.parent
    image = Path(image) if image is not None else release.parent / "apps.img"
    _require_regular(image)
    _check_image(image, meta)
    return _describe_apps(meta, ctw_contents.image_contents(image, BLOCK), part)


def _reuse(source, dest, arch, version, digest, length):
    if source.is_symlink() or not source.is_file() or source.stat().st_size != PART.size + length:
        return False
    with source.open("rb") as stream:
        magic, bits, origin = PART.unpack(stream.read(PART.size))
        if (magic, bits) != (PART_MAGIC, arch) or not 0 < origin <= version:
            return False
        data = stream.read(length)
        if hashlib.sha256(data).digest() != digest:
            return False
        # Standalone exports may reuse a part between sibling generations.
        # A repository publish crosses from package to stage and needs its own copy.
        if source.parent.parent == dest.parent.parent:
            try:
                os.link(source, dest)
                return True
            except OSError:
                pass
        with dest.open("xb") as target:
            target.write(PART.pack(magic, bits, origin))
            target.write(data)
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
        descriptions = None
        if kind == APPS and output.parent.name != "full":
            try:
                descriptions = ctw_contents.image_contents(image, BLOCK)
            except (OSError, ValueError, subprocess.CalledProcessError) as exc:
                # A host without debugfs can still publish the signed update.
                print(f"Skipping optional CTW contents list: {exc}", file=sys.stderr)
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
    return descriptions


def publish_apps(image: Path, directory: Path, arch: int, version: int, *,
                 key=None, public_key=PUBLIC_KEY) -> Path:
    """Publish components and the recovery set together, or a legacy raw CTW3 image."""
    directory, image = Path(directory), Path(image)
    _require_regular(image)
    with image.open("rb") as stream:
        before = os.fstat(stream.fileno())
        tag = stream.read(PART.size)
        stream.seek(1080)
        split = tag.startswith(b"DMAPP003") and stream.read(2) == b"\x53\xef"
    if split and tag != PART.pack(b"DMAPP003", arch, version):
        raise ValueError("Apps tag and requested architecture/version differ")
    with _stage(directory) as staged:
        previous = _prior(directory, public_key)
        _check_version(previous, arch, version)
        full = staged
        if split:
            ctw_components.publish(image, staged, arch, version, key=key, public_key=public_key)
            full = staged / "full"
            full.mkdir()
        descriptions = _produce(image, APPS, arch, 0, version, key, public_key, previous,
                                full / "apps.ctw", full_directory(directory))
        after = image.stat()
        if (not os.path.samestat(before, after) or before.st_mtime_ns != after.st_mtime_ns
                or before.st_size != after.st_size):
            raise ValueError("Apps image changed between CTW generations")
        if split:
            meta = _read(full / "apps.ctw", public_key)
            (staged / CONTENTS_FILE).write_text(_component_listing(staged, meta, public_key), encoding="utf-8")
        elif descriptions is not None:
            meta = _read(staged / "apps.ctw", public_key)
            (staged / CONTENTS_FILE).write_text(_describe_apps(meta, descriptions), encoding="utf-8")
        _swap(staged, directory)
    return full_directory(directory) / "apps.ctw"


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
    directory, destination = full_directory(Path(directory)), Path(destination)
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
    listing = commands.add_parser("list", help="Show the apps, components or board in a signed update")
    listing.add_argument("path", type=Path, help="Update directory, apps.ctw, block file or board update.ctw")
    listing.add_argument("--image", type=Path, help="Matching apps.img, if stored separately")
    args = parser.parse_args()
    try:
        if args.command == "list":
            print(list_contents(args.path, args.image), end="")
        elif args.command == "delta":
            print(export_delta(args.directory, args.previous_manifest, args.destination))
        elif args.command == "boot":
            print(publish_boot(args.image, args.destination, args.architecture, args.board, args.version))
        else:
            print(publish_apps(args.image, args.destination, args.architecture, args.version))
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
