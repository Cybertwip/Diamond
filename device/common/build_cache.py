#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Primitives for reusable, architecture-scoped worker caches."""
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile


def digest_file(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def identity(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def fingerprint_tree(root, include):
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*")):
        if not include(path.relative_to(root)):
            continue
        mode = path.lstat().st_mode
        if stat.S_ISLNK(mode):
            data = "link:" + os.readlink(path)
        elif stat.S_ISREG(mode):
            data = f"{mode & 0o111}:{digest_file(path)}"
        else:
            continue
        digest.update(str(path.relative_to(root)).encode() + b"\0" + data.encode() + b"\0")
    return digest.hexdigest()


@contextmanager
def lock(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        yield


def write_marker(path, text):
    fd, name = tempfile.mkstemp(prefix=".marker-", dir=path.parent)
    tmp = Path(name)
    try:
        with os.fdopen(fd, "w") as out:
            out.write(text)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
