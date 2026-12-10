#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Prove an installed dependent patch chain without modifying the kernel tree.

A later patch can change context introduced by an earlier patch, so the
earlier patch's standalone reverse check is no longer an idempotency test.
Only a private copy is unwound here. This helper never applies, reverses,
resets, or updates an index in the supplied source checkout.
"""
from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import tempfile


MAX_PATCH_BYTES = 1024 * 1024
MAX_SOURCE_BYTES = 16 * 1024 * 1024
MAX_TARGETS = 64


class PatchStateError(RuntimeError):
    pass


def _git_environment():
    # GIT_DIR, GIT_WORK_TREE, GIT_INDEX_FILE, injected config, and object-store
    # overrides must not redirect a scratch operation into another checkout.
    environment = {key: value for key, value in os.environ.items()
                   if not key.upper().startswith("GIT_")}
    environment.update({"GIT_CONFIG_NOSYSTEM": "1",
                        "GIT_CONFIG_SYSTEM": os.devnull,
                        "GIT_CONFIG_GLOBAL": os.devnull})
    return environment


def _run_git(tree: Path, *arguments):
    try:
        result = subprocess.run(
            ["git", "-C", str(tree), "-c", "core.hooksPath=" + os.devnull,
             *arguments], env=_git_environment(), text=True,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise PatchStateError("cannot check the private patch copy: " + str(error)) from error
    if result.returncode:
        detail = result.stderr.strip()[:1200]
        raise PatchStateError("dependent patch chain is not fully installed" +
                              (": " + detail if detail else ""))
    return result.stdout


def _safe_target(name: str):
    if (not name or not re.fullmatch(r"[A-Za-z0-9_./-]+", name)
            or name.startswith("/") or "//" in name):
        raise PatchStateError("unsupported patch target path: " + repr(name))
    parts = name.split("/")
    if any(part in ("", ".", "..", ".git") for part in parts):
        raise PatchStateError("unsafe patch target path: " + repr(name))
    if PurePosixPath(name).as_posix() != name:
        raise PatchStateError("non-canonical patch target path: " + repr(name))
    return name


def _patch_targets(data: bytes):
    try:
        lines = data.decode("utf-8").splitlines()
    except UnicodeDecodeError as error:
        raise PatchStateError("only UTF-8 text patches are supported") from error
    forbidden = ("GIT binary patch", "Binary files ", "new file mode ",
                 "deleted file mode ", "old mode ", "new mode ",
                 "rename from ", "rename to ", "copy from ", "copy to ")
    targets = set()
    pending = None
    diff_target = None
    for line in lines:
        if line.startswith(forbidden):
            raise PatchStateError("patch state proof supports existing regular files only")
        if line.startswith("diff --git "):
            match = re.fullmatch(r"diff --git a/([^ ]+) b/([^ ]+)", line)
            if not match or match[1] != match[2]:
                raise PatchStateError("renamed or quoted patch targets are unsupported")
            diff_target = _safe_target(match[1])
        elif line.startswith("--- "):
            if pending is not None or not line.startswith("--- a/"):
                raise PatchStateError("unsupported old-file patch header")
            pending = _safe_target(line[6:])
        elif line.startswith("+++ "):
            if pending is None or not line.startswith("+++ b/"):
                raise PatchStateError("unsupported new-file patch header")
            target = _safe_target(line[6:])
            if target != pending or (diff_target is not None and target != diff_target):
                raise PatchStateError("patch changes its target path")
            targets.add(target)
            pending = None
            diff_target = None
    if pending is not None or diff_target is not None or not targets:
        raise PatchStateError("patch has no complete existing-file header")
    return targets


def _read_regular(path: Path, limit: int):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    descriptor = os.open(path, flags)
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            raise PatchStateError("not a bounded regular file: " + str(path))
        with os.fdopen(descriptor, "rb", closefd=False) as stream:
            data = stream.read(limit + 1)
        if len(data) > limit:
            raise PatchStateError("file grew beyond the proof limit: " + str(path))
        return data
    finally:
        os.close(descriptor)


def _read_source(root_descriptor: int, name: str):
    # Open each component relative to the trusted source directory descriptor.
    # A symlinked parent or final file cannot redirect a read outside it.
    current = os.dup(root_descriptor)
    try:
        parts = name.split("/")
        for part in parts[:-1]:
            next_descriptor = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                                      dir_fd=current)
            os.close(current)
            current = next_descriptor
        descriptor = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                             dir_fd=current)
        try:
            info = os.fstat(descriptor)
            if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_SOURCE_BYTES:
                raise PatchStateError("source target is not a bounded regular file: " + name)
            with os.fdopen(descriptor, "rb", closefd=False) as stream:
                data = stream.read(MAX_SOURCE_BYTES + 1)
            if len(data) > MAX_SOURCE_BYTES:
                raise PatchStateError("source target grew during inspection: " + name)
            return data, stat.S_IMODE(info.st_mode)
        finally:
            os.close(descriptor)
    finally:
        os.close(current)


def verify_installed_chain(source: Path, patches: list[Path]):
    """Confirm patches in application order, leaving source and its index alone.

    This intentionally rejects clean, partial, unknown and conflicting states.
    The caller handles ordinary forward/reverse application first.
    """
    if not 2 <= len(patches) <= 32:
        raise PatchStateError("a dependent proof needs between two and 32 ordered patches")
    contents = [_read_regular(Path(path), MAX_PATCH_BYTES) for path in patches]
    targets = set().union(*(_patch_targets(data) for data in contents))
    if len(targets) > MAX_TARGETS:
        raise PatchStateError("too many patch target files")

    root_descriptor = os.open(source, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        originals = {name: _read_source(root_descriptor, name) for name in sorted(targets)}
        with tempfile.TemporaryDirectory(prefix="j36-patch-state-") as directory:
            private = Path(directory)
            tree = private / "tree"
            patch_directory = private / "patches"
            tree.mkdir()
            patch_directory.mkdir()
            for name, (data, _mode) in originals.items():
                destination = tree / name
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(data)
                destination.chmod(0o600)
            copied_patches = []
            for index, data in enumerate(contents):
                path = patch_directory / (str(index) + ".patch")
                path.write_bytes(data)
                copied_patches.append(path)
            _run_git(tree, "init", "--quiet", "--template=")
            for patch in reversed(copied_patches[1:]):
                _run_git(tree, "apply", "--reverse", "--check", str(patch))
                _run_git(tree, "apply", "--reverse", str(patch))
            _run_git(tree, "apply", "--reverse", "--check", str(copied_patches[0]))
        for name, original in originals.items():
            if _read_source(root_descriptor, name) != original:
                raise PatchStateError("source changed while checking patch state: " + name)
        return {name: hashlib.sha256(data).hexdigest()
                for name, (data, _mode) in originals.items()}
    finally:
        os.close(root_descriptor)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--patch", type=Path, action="append", required=True,
                        help="ordered patch; repeat in original application order")
    args = parser.parse_args(argv)
    try:
        verify_installed_chain(args.source, args.patch)
    except (OSError, PatchStateError) as error:
        parser.exit(1, "J36 patch state was not confirmed: " + str(error) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
