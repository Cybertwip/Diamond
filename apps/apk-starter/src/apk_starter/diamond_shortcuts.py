# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Read Windows Shell Link display hints without executing or opening their targets."""
import os
from pathlib import Path, PureWindowsPath
import stat
import struct

from .diamond_library import visible


_HEADER = bytes.fromhex("4c000000 01140200 0000 0000 c000 000000000046")
_MAX_LINK = 128 * 1024


def _target(data):
    """MS-SHLLINK 2.1–2.4. Prefer a local LinkInfo path, then RelativePath."""
    if len(data) < 76 or not data.startswith(_HEADER):
        return None
    flags, = struct.unpack_from("<I", data, 20)
    pos = 76
    if flags & 1:  # LinkTargetIDList
        pos += 2 + struct.unpack_from("<H", data, pos)[0]
    if flags & 2:  # LinkInfo
        size, header, kind = struct.unpack_from("<III", data, pos)
        if not (28 <= header <= size <= len(data) - pos):
            return None
        block = data[pos:pos + size]
        pos += size

        def field(offset, wide=False):
            start, = struct.unpack_from("<I", block, offset)
            if not start:
                return ""
            if not header <= start < size:
                raise ValueError("Path outside LinkInfo")
            if wide:
                for end in range(start, size - 1, 2):
                    if block[end:end + 2] == b"\x00\x00":
                        return block[start:end].decode("utf-16le")
                raise ValueError("Unterminated Unicode path")
            return block[start:block.index(b"\x00", start)].decode("cp1252")

        if not kind & 1:  # Network shares are never local program hints.
            return None
        base = (header >= 36 and field(28, True)) or field(16)
        suffix = (header >= 36 and field(32, True)) or field(24)
        if base:
            return base + suffix
    if flags & 8:
        width = 2 if flags & 128 else 1
        if flags & 4:  # NAME_STRING
            pos += 2 + struct.unpack_from("<H", data, pos)[0] * width
        length = struct.unpack_from("<H", data, pos)[0] * width
        pos += 2
        if pos + length <= len(data):
            return data[pos:pos + length].decode("utf-16le" if width == 2 else "cp1252")
    return None


def _key(target, parent, drive):
    path = PureWindowsPath(target)
    if path.suffix.lower() not in (".exe", ".msi") or any(ord(c) < 32 for c in target):
        return None
    if path.is_absolute():
        root = {"c:": drive, "z:": Path("/")}.get(path.drive.lower())
        if root is None or ".." in path.parts:
            return None
        result = root.joinpath(*path.parts[1:])
    elif not path.anchor:
        result = parent.joinpath(*path.parts)
    else:
        return None
    # This key can only match a separately enumerated, validated program.
    # Never follow a link path, run its arguments or consult its icon path.
    return os.path.normpath(result).casefold()


def remember(labels, link, drive, watch):
    if not visible(link.name) or len(labels) >= 2048:
        return
    watch(link)
    try:
        info = link.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size > _MAX_LINK:
            return
        fd = os.open(link, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            if not os.path.samestat(info, os.fstat(fd)):
                return
            target = _target(stream.read(_MAX_LINK))
        if target and (key := _key(target, link.parent, drive)):
            labels.setdefault(key, link.stem)
    except (OSError, ValueError, struct.error):
        pass


def from_profiles(drives, watch):
    labels = {}
    for drive in drives:
        users = drive / "users"
        watch(users)
        roots = [drive / "ProgramData/Microsoft/Windows/Start Menu", drive.parent.parent / "Desktop"]
        if users.is_dir() and not users.is_symlink():
            for user in sorted(users.iterdir()):
                if visible(user.name) and not user.is_symlink() and user.is_dir():
                    roots.extend((user / "Desktop", user / "AppData/Roaming/Microsoft/Windows/Start Menu",
                                  user / "Start Menu"))
        for root in roots:
            watch(root)
            try:
                if root.resolve(strict=True) != root:
                    continue
            except (OSError, RuntimeError):
                continue
            for directory, dirs, files in os.walk(root, followlinks=False):
                base = Path(directory)
                watch(base)
                dirs[:] = sorted(d for d in dirs if visible(d)) if len(base.relative_to(root).parts) < 8 else []
                for name in sorted(files):
                    if name.lower().endswith(".lnk"):
                        remember(labels, base / name, drive, watch)
    return labels
