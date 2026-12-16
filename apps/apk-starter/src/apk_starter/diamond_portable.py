"""Prepare portable Windows programs delivered as 7-Zip self-extractors.

The public library is read-only. Keep a writable copy of each matched payload
in its own SD profile, including companion files and later game saves. Never
interpret an installer script or let the archive tool choose output paths.
"""
import hashlib
import os
from pathlib import Path
import re
import shutil
import stat
import struct
import subprocess
import tempfile
import zlib


TOOL = "/usr/bin/7zz"
MAGIC = b"7z\xbc\xaf\x27\x1c"
MAX_LIST = 4 << 20
MAX_BYTES = 8 << 30
WRITE_BATCH = 4 << 20


def overlay(path):
    """Check the end of the PE sections, not signatures in the SFX stub."""
    with path.open("rb") as f:
        dos = f.read(64)
        if len(dos) != 64 or dos[:2] != b"MZ":
            return False
        offset, = struct.unpack_from("<I", dos, 60)
        if not 64 <= offset <= 1 << 20:
            return False
        f.seek(offset)
        header = f.read(24)
        if len(header) != 24 or not header.startswith(b"PE\0\0"):
            return False
        count, optional = struct.unpack_from("<H12xH", header, 6)
        if not 1 <= count <= 96:
            return False
        f.seek(optional, os.SEEK_CUR)
        sections = f.read(count * 40)
        if len(sections) != count * 40:
            return False
        end = max(size + start for size, start in struct.iter_unpack("<16xII16x", sections))
        if end < f.tell():
            return False
        f.seek(end)
        return f.read(len(MAGIC)) == MAGIC


def entry_name(name):
    return re.sub(r"[\W_]+", "", name.casefold())


def contents(raw, program):
    """Accept a single EXE matching the selected tile, never the first EXE."""
    invalid = "The portable package has an unsupported file list."
    files = []
    seen = set()
    matches = []
    for block in raw.decode("utf-8").strip("\n").split("\n\n"):
        fields = {}
        for line in block.splitlines():
            key, sep, val = line.partition(" = ")
            if not sep or not key or key in fields:
                raise ValueError(invalid)
            fields[key] = val
        name = fields.get("Path", "")
        parts = name.split("/")
        if (len(parts) > 32 or not name.isprintable() or ":" in name or "\\" in name or
                any(not part or part in (".", "..") or part.endswith((" ", ".")) for part in parts) or
                name.casefold() in seen or len(seen) >= 16384 or
                any(k in fields for k in ("Symbolic Link", "Hard Link", "Alternate Stream"))):
            raise ValueError(invalid)
        seen.add(name.casefold())
        if "D" in fields.get("Attributes", "").partition(" ")[0] or fields.get("Folder") == "+":
            continue
        size = int(fields.get("Size", "-1"))
        crc = fields.get("CRC") or ("0" if not size else "")
        if (size < 0 or size > MAX_BYTES or not re.fullmatch("[a-fA-F0-9]{1,8}", crc) or
                fields.get("Encrypted") == "+" or fields.get("Anti") == "+"):
            raise ValueError(invalid)
        path = Path(name)
        files.append((path, size, int(crc, 16)))
        if path.suffix.casefold() == ".exe" and entry_name(path.stem) == entry_name(program.stem):
            matches.append(path)
    if len(matches) != 1 or not entry_name(program.stem):
        return None
    if sum(n for _, n, _ in files) > MAX_BYTES:
        raise ValueError("The portable package is too large for this device.")
    return matches[0], files


def _sync_batch(target):
    # The J13 writes through both the FUSE cache and the underlying SD
    # device. Commit each batch before asking Linux to release clean pages.
    target.flush()
    os.fsync(target.fileno())
    if hasattr(os, "posix_fadvise") and hasattr(os, "POSIX_FADV_DONTNEED"):
        try:
            os.posix_fadvise(target.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
        except OSError:
            pass  # Advisory only. A write or sync error above is fatal.


def _read(stream, files, dest, progress):
    total = sum(n for _, n, _ in files)
    copied, reported = 0, -1
    for path, size, crc in files:
        output = dest / path
        output.parent.mkdir(parents=True, exist_ok=True)
        # The output is always a fresh regular file, even for Unix 7z entries.
        remaining, check = size, 0
        with output.open("xb") as target:
            pending = 0
            while remaining:
                data = stream.read(min(remaining, 64 << 10, WRITE_BATCH - pending))
                if not data:
                    raise ValueError("Incomplete portable package.")
                target.write(data)
                check = zlib.crc32(data, check)
                remaining -= len(data)
                pending += len(data)
                copied += len(data)
                if pending == WRITE_BATCH or not remaining:
                    _sync_batch(target)
                    pending = 0
                percent = copied * 100 // total
                if percent != reported:
                    progress(f"Preparing portable app on SD… {percent}%")
                    reported = percent
        if check != crc:
            raise ValueError("The portable package failed its file check.")
    if stream.read(1):
        raise ValueError("Unexpected data in the portable package.")


def _run(program, args, consume):
    with subprocess.Popen([TOOL, *args, "-t7z", "-p-", "-bd", "-mmt=1", "-sccUTF-8", "--", str(program)],
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        try:
            result = consume(proc.stdout)
        except BaseException:
            proc.kill()
            raise
        if proc.wait() != 0:
            raise ValueError("Cannot read the portable package. Check the file and SD card.")
        return result


def prepare(program, profile, progress):
    """Return the selected program or a ready, CRC-checked portable payload."""
    if not overlay(program):
        return program

    def listing(stream):
        data = stream.read(MAX_LIST + 1)
        if len(data) > MAX_LIST:
            raise ValueError("The portable package contains too many files.")
        return data

    raw = _run(program, ["l", "-slt", "-ba"], listing)
    match = contents(raw, program)
    if not match:
        return program
    entry, files = match
    profile.mkdir(mode=0o700, exist_ok=True)
    st = profile.lstat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise ValueError("Cannot open the private Windows profile.")
    ready = profile / ("portable-" + hashlib.sha256(raw).hexdigest()[:32])
    if not os.path.lexists(ready):
        needed = sum(n for _, n, _ in files)
        if shutil.disk_usage(profile).free < needed:
            raise ValueError(f"Free at least {(needed + 1048575) // 1048576} MiB on the SD card for this app.")
        with tempfile.TemporaryDirectory(dir=profile, prefix=".unpacking-") as stage:
            unpacked = Path(stage) / "payload"
            unpacked.mkdir(mode=0o700)
            _run(program, ["x", "-so"], lambda stream: _read(stream, files, unpacked, progress))
            unpacked.rename(ready)
    selected = ready / entry
    if selected.resolve(strict=True) != selected or not stat.S_ISREG(selected.lstat().st_mode):
        raise ValueError("The prepared Windows app is no longer available.")
    return selected
