# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Tile positions belong to one private app profile, never the public inbox."""
import json
import os
from pathlib import Path
import stat
import tempfile

MAX_ORDER_BYTES = 1 << 20


def load_order(path: Path) -> list[str]:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
                return []
            data = stream.read(MAX_ORDER_BYTES + 1)
            if len(data) > MAX_ORDER_BYTES:
                return []
            order = json.loads(data)
            if isinstance(order, list) and all(isinstance(key, str) for key in order):
                return list(dict.fromkeys(order))
    except (OSError, ValueError, RecursionError):
        pass
    return []


def save_order(path: Path, keys: list[str]) -> None:
    # The caller supplies an existing, validated private profile. A removed
    # card must fail the save instead of creating a fallback directory.
    data = json.dumps(keys, ensure_ascii=True).encode("ascii")
    if len(data) > MAX_ORDER_BYTES:
        raise OSError("Tile layout exceeds the storage limit")
    temp = tempfile.NamedTemporaryFile(dir=path.parent, prefix=".tiles-", delete=False)
    try:
        with temp:
            temp.write(data)
            temp.flush()
            os.fsync(temp.fileno())
        os.replace(temp.name, path)
    except OSError:
        Path(temp.name).unlink(missing_ok=True)
        raise


def compact(keys, order: list[str]) -> list[str]:
    """Drop absent tiles and keep new tiles in incoming catalog order."""
    remaining = dict.fromkeys(keys)
    result = []
    for key in order:
        if key in remaining:
            result.append(key)
            del remaining[key]
    return result + list(remaining)


def move(keys: list[str], source: str, target: str) -> list[str]:
    """Insert into the destination slot, sliding intervening tiles one place."""
    result = keys.copy()
    destination = result.index(target)
    result.insert(destination, result.pop(result.index(source)))
    return result
