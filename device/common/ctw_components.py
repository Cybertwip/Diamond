# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Produce independent, signed app file streams from a sealed Diamond filesystem."""
from __future__ import annotations

from collections import defaultdict
import hashlib
import os
from pathlib import Path
import re
import stat
import struct
import subprocess
import tempfile
from typing import NamedTuple

import ctw_contents


MAGIC = b"DMCMP001"
HEADER = struct.Struct("<8sB7xQQII64s")
RECORD = struct.Struct("<HHIQ")
MANIFEST = "component.ctw"
FILE, LINK = 1, 2
MAX_CHUNKS, MAX_FILES = 512, 65536
RUNTIME = "opt/diamond/runtime/"
SUPERVISOR = "opt/diamond/bin/diamond-app-supervisor"
INVENTORY = "etc/diamond-component-content"
SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")

# Only allow known applications into the user-facing catalog. The diagnostic
# labels from ctw_contents may also describe directories or individual tools.
_APPLICATIONS = {
    "OpenXCloud": "openxcloud", "Virtua": "virtua", "Windows": "windows",
    "Android runtime": "android-runtime", "Aurora Store": "aurora-store",
    "Music": "music", "Video": "video", "NeoGeo": "neogeo", "Camera": "camera",
    "Books": "books", "Phone": "phone", "Alice (SMS)": "alice", "Wi-Fi": "wi-fi",
}
APPS = tuple(_APPLICATIONS.values())
RUNTIMES = ("system-runtime", "launcher-runtime", "windows-runtime")
PACKAGES = APPS + RUNTIMES
_LABELS = {slug: label for label, slug in _APPLICATIONS.items()}
_LABELS.update({slug: slug.replace("-", " ").capitalize() for slug in RUNTIMES})


def dependencies(slug):
    """Return the ordered runtime groups needed by a public app."""
    if slug not in APPS:
        raise ValueError(f"Unknown Diamond app: {slug}")
    if slug == "windows":
        return RUNTIMES
    if slug in ("virtua", "android-runtime"):
        return RUNTIMES[:2]
    return RUNTIMES[:1]


def _group(name):
    if not name.startswith(RUNTIME):
        return "system-runtime"
    path = name.removeprefix(RUNTIME)
    if (path in ("usr/bin/box86", "usr/bin/box64")
            or path.startswith(("opt/diamond-apk/share/apk-starter/apk_starter/",
                                "opt/diamond-apk/share/locale/"))):
        return "launcher-runtime"
    # The guest may be a directory tree (Wine32) or one compressed image
    # (WoW64 and optional compressed Wine32 builds).
    if (path.startswith(("usr/lib/i386-linux-gnu/", "usr/lib/x86_64-linux-gnu/",
                         "lib/i386-linux-gnu/", "lib/x86_64-linux-gnu/", "usr/bin/wine",
                         "usr/lib/wine/", "lib/wine/", "usr/share/wine/"))
            or path in ("usr/lib/ld-linux.so.2", "usr/lib64/ld-linux-x86-64.so.2",
                        "opt/diamond/wine32-debian-packages.json", "opt/diamond/wow64-debian-packages.json",
                        "opt/diamond/wine32-runtime.squashfs", "opt/diamond/wow64-runtime.squashfs")):
        return "windows-runtime"
    return _APPLICATIONS.get(ctw_contents.component(name), "system-runtime")


class Manifest(NamedTuple):
    slug: str
    arch: int
    version: int
    size: int
    file_count: int
    hashes: tuple[bytes, ...]
    signed: bytes


def content_id(manifest: Manifest) -> str:
    """Compare verified manifests independently of release number and signature."""
    return hashlib.sha256(manifest.signed[24:-64]).hexdigest()


def read_manifest(path, public_key):
    """Verify an Ed25519 component index, without reading the data blocks."""
    import split_ctw as ctw
    path = Path(path)
    if path.is_dir() and not path.is_symlink():
        path /= MANIFEST
    ctw._require_regular(path)
    with path.open("rb") as stream:
        header = stream.read(HEADER.size)
        if len(header) != HEADER.size:
            raise ValueError("Incomplete CTW component header")
        magic, arch, version, size, block, count, raw_slug = HEADER.unpack(header)
        slug = raw_slug.rstrip(b"\0").decode("ascii")
        if (magic != MAGIC or header[9:16] != bytes(7) or block != ctw.BLOCK
                or not 0 < count <= MAX_FILES or size < count * (RECORD.size + 1)
                or len(slug) > 63 or slug in ("base", "full") or not SLUG.fullmatch(slug)):
            raise ValueError("Invalid CTW component header")
        ctw._check_target(ctw.APPS, arch, 0, version)
        chunks = (size + block - 1) // block
        expected = HEADER.size + chunks * 32 + ctw.SIGNATURE
        if os.fstat(stream.fileno()).st_size != expected or chunks > MAX_CHUNKS:
            raise ValueError("Invalid CTW component length")
        raw = stream.read(chunks * 32)
        body = header + raw
        signature = ctw._signature(body, public_key, signature=stream.read(ctw.SIGNATURE))
    hashes = tuple(raw[i:i + 32] for i in range(0, len(raw), 32))
    return Manifest(slug, arch, version, size, count, hashes, body + signature)


def validate_previous(directory, public_key, arch=None, version=None):
    """Refuse to retire a different target, a corrupt part or unrelated files."""
    import split_ctw as ctw
    directory = Path(directory)
    if directory.is_symlink() or not directory.is_dir():
        raise ValueError(f"Invalid CTW component directory: {directory}")
    meta = read_manifest(directory, public_key)
    if (directory.name != meta.slug or arch is not None and arch != meta.arch
            or version is not None and version != meta.version):
        raise ValueError("CTW component identity mismatch")
    expected = {MANIFEST, *(h.hex() + ".ctw" for h in meta.hashes)}
    if {p.name for p in directory.iterdir() if not ctw.finder_metadata(p)} != expected:
        raise ValueError(f"Missing or unexpected file in CTW component: {directory}")
    for index, digest in enumerate(meta.hashes):
        path = directory / (digest.hex() + ".ctw")
        ctw._require_regular(path)
        length = min(ctw.BLOCK, meta.size - index * ctw.BLOCK)
        if path.stat().st_size != ctw.PART.size + length:
            raise ValueError(f"Invalid CTW component block size: {path}")
        with path.open("rb") as stream:
            if (stream.read(ctw.PART.size) != ctw.PART.pack(ctw.PART_MAGIC, meta.arch, meta.version)
                    or hashlib.sha256(stream.read(length)).digest() != digest):
                raise ValueError(f"Damaged CTW component block: {path}")
    return meta


class Entry(NamedTuple):
    path: str
    inode: int
    kind: int
    mode: int
    size: int


def _add_entry(groups, path, inode, mode, size):
    # Exclude the image inventory, lost+found and non-runtime material.
    if not (path.startswith((RUNTIME, "opt/diamond/share/licenses/")) or path == SUPERVISOR):
        return
    if stat.S_ISREG(mode):
        kind = FILE
    elif stat.S_ISLNK(mode) and path.startswith(RUNTIME) and 0 < size < 4096:
        kind = LINK
    else:
        raise ValueError(f"Unsupported application entry: {path}")
    groups[_group(path)].append(Entry(path, inode, kind, mode & 0o777, size))


def _inventory(tool, image):
    """List ext4 directories by inode. Never pass a guest path to the host."""
    directories = {2: ""}
    seen = {2}
    groups = defaultdict(list)
    embedded = None
    while directories:
        current, directories = directories, {}
        for parent, entries in ctw_contents._batch(tool, image, "ls -p", current):
            for line in entries.splitlines():
                _, number, mode, _, _, name, size, _ = line.split("/")
                inode, mode = int(number), int(mode, 8)
                if not inode or name in (".", ".."):
                    continue
                path = current[parent] + name
                if (inode < 1 or not name or "\\" in name or not name.isprintable()
                        or len(path.encode()) > 4095):
                    raise ValueError(f"Invalid apps image path: {path!r}")
                if path == INVENTORY:
                    if not stat.S_ISREG(mode) or not 0 < int(size) <= len(_LABELS) * 129 or embedded is not None:
                        raise ValueError("Invalid component inventory")
                    embedded = subprocess.check_output([tool, "-R", f"cat <{inode}>", str(image.resolve())],
                                                       stderr=subprocess.PIPE)
                    if len(embedded) != int(size):
                        raise ValueError("Truncated component inventory")
                elif stat.S_ISDIR(mode):
                    if inode in seen:
                        raise ValueError("Duplicate apps directory inode")
                    seen.add(inode)
                    directories[inode] = path + "/"
                else:
                    _add_entry(groups, path, inode, mode, int(size))
    return groups, embedded


def _check_link(entry, data):
    target = data.decode("utf-8")
    # Relative targets may walk up from e.g. etc/fonts/conf.d into usr/share.
    depth = entry.path.removeprefix(RUNTIME).count("/")
    if not target or target.startswith("/") or "\\" in target or not target.isprintable():
        raise ValueError(f"Invalid component link: {entry.path}")
    for part in target.split("/"):
        if part == "..":
            depth -= 1
        elif part not in ("", "."):
            depth += 1
        if depth < 0:
            raise ValueError(f"Escaping component link: {entry.path}")
    if not depth:
        raise ValueError(f"Component link points to the runtime root: {entry.path}")


def _record(entry, data, target=None):
    import split_ctw as ctw
    name = entry.path.encode()
    yield RECORD.pack(entry.kind, len(name), entry.mode, entry.size) + name
    if not entry.size:
        return
    if target is None:
        ctw._require_regular(data)
        if data.stat().st_size != entry.size:
            raise ValueError(f"Unexpected file size for {entry.path}")
    if entry.kind == LINK:
        if target is None:
            target = data.read_bytes()
        if len(target) != entry.size:
            raise ValueError(f"Unexpected link size for {entry.path}")
        _check_link(entry, target)
        yield target
    else:
        with data.open("rb") as stream:
            while block := stream.read(ctw.BLOCK):
                yield block


def _records(tool, image, entries):
    # debugfs 'dump' does not handle short symlinks stored inside the inode.
    # Ask 'stat' for those bytes, checking their length against the directory.
    inline = {e.inode for e in entries if e.kind == LINK and e.size < 60}
    targets = {}
    if inline:
        for inode, body in ctw_contents._batch(tool, image, "stat", sorted(inline)):
            match = re.search(r'^Fast link dest: "(.*)"$', body, re.MULTILINE)
            if not match:
                raise ValueError("Missing inline link target")
            targets[inode] = match.group(1).encode()
    # Dump to a private, flat numeric namespace. A guest symlink is data and
    # never becomes a host symlink. Bound scratch space by batching the dumps.
    start = 0
    while start < len(entries):
        end, size = start, 0
        while end < len(entries) and size < 64 << 20:
            size += entries[end].size
            end += 1
        batch = entries[start:end]
        start = end
        with tempfile.TemporaryDirectory(prefix="diamond-component-") as tmp:
            numbers = {e.inode for e in batch if e.size and e.inode not in targets}
            if numbers:
                commands = "".join(f"dump <{n}> {n}\n" for n in sorted(numbers))
                result = subprocess.run([tool, "-f", "-", str(image.resolve())], cwd=tmp, input=commands,
                                        text=True, capture_output=True, check=True, env={**os.environ, "LC_ALL": "C"})
                if len(result.stderr.splitlines()) > 1:
                    raise ValueError(f"Cannot extract app data: {result.stderr.strip()}")
            for entry in batch:
                yield from _record(entry, Path(tmp) / str(entry.inode), targets.get(entry.inode))


def _tree_records(tree, entries):
    for entry in entries:
        path = tree / entry.path
        target = os.fsencode(os.readlink(path)) if entry.kind == LINK else None
        yield from _record(entry, path, target)


def _blocks(records):
    import split_ctw as ctw
    buffer = bytearray()
    for data in records:
        buffer.extend(data)
        while len(buffer) >= ctw.BLOCK:
            yield buffer[:ctw.BLOCK]
            del buffer[:ctw.BLOCK]
    if buffer:
        yield buffer


def _manifest_body(slug, entries, records, arch, version, folder=None):
    """Use the same serialization before sealing and when emitting signed parts."""
    import split_ctw as ctw
    expected = sum(RECORD.size + len(e.path.encode()) + e.size for e in entries)
    if len(entries) > MAX_FILES or expected > MAX_CHUNKS * ctw.BLOCK:
        raise ValueError(f"CTW component exceeds size or file count limit: {slug}")
    hashes = []
    size = 0
    for payload in _blocks(records):
        digest = hashlib.sha256(payload).digest()
        hashes.append(digest)
        size += len(payload)
        if folder is not None:
            path = folder / (digest.hex() + ".ctw")
            if not path.exists():
                with path.open("xb") as stream:
                    stream.write(ctw.PART.pack(ctw.PART_MAGIC, arch, version))
                    stream.write(payload)
    if size != expected:
        raise ValueError(f"Incomplete CTW component: {slug}")
    header = HEADER.pack(MAGIC, arch, version, size, ctw.BLOCK, len(entries), slug.encode())
    return header + b"".join(hashes)


def _inventory_text(bodies):
    # Skip magic, architecture and version. Include size, file count, slug and
    # every ordered block digest, so file names, modes and links are covered.
    return "".join(f"{slug} {hashlib.sha256(body[24:]).hexdigest()}\n"
                   for slug, body in sorted(bodies.items())).encode("ascii")


def tree_inventory(tree, arch):
    """Generate the component IDs pinned by the full apps image without writing parts."""
    groups = defaultdict(list)
    for path in (tree / "opt/diamond").rglob("*"):
        info = path.lstat()
        if not stat.S_ISDIR(info.st_mode):
            _add_entry(groups, path.relative_to(tree).as_posix(), info.st_ino, info.st_mode, info.st_size)
    if not groups:
        raise ValueError("No Diamond app files found")
    bodies = {}
    for slug, entries in groups.items():
        records = _tree_records(tree, sorted(entries))
        bodies[slug] = _manifest_body(slug, entries, records, arch, 0)
    return _inventory_text(bodies)


def publish(image: Path, destination: Path, arch: int, version: int, *, key, public_key):
    """Build each slug inside the caller's empty transactional staging directory."""
    import split_ctw as ctw
    ctw._check_target(ctw.APPS, arch, 0, version)
    ctw._require_regular(image)
    before = image.stat()
    if destination.is_symlink() or (destination.exists() and any(destination.iterdir())):
        raise ValueError("Expected empty CTW component staging directory")
    tool = ctw_contents.debugfs_path()
    if not tool:
        raise FileNotFoundError("Install e2fsprogs to package CTW components")
    groups, embedded = _inventory(tool, image)
    if not groups:
        raise ValueError("No Diamond app files found")
    destination.mkdir(parents=True, exist_ok=True)
    bodies = {}
    for slug, entries in sorted(groups.items()):
        folder = destination / slug
        folder.mkdir()
        records = _records(tool, image, sorted(entries))
        body = _manifest_body(slug, entries, records, arch, version, folder)
        bodies[slug] = body
        (folder / MANIFEST).write_bytes(body + ctw._signature(body, public_key, key=key))
    if embedded is not None and embedded != _inventory_text(bodies):
        raise ValueError("Apps image component inventory differs from the signed streams")
    after = image.stat()
    if (not os.path.samestat(before, after) or before.st_mtime_ns != after.st_mtime_ns
            or before.st_size != after.st_size):
        raise ValueError("Apps image changed during CTW component generation")
    return {slug: _LABELS[slug] for slug in bodies}
