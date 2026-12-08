#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Fetch pinned public kernel source and an official Android GCC toolchain."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request

HERE = Path(__file__).resolve().parent
PINS = json.loads((HERE / "manifest.json").read_text())


def sha256(path: Path) -> str:
    result = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            result.update(chunk)
    return result.hexdigest()


def run(arguments: list[str], **kwargs):
    print("[kernel-prepare] " + " ".join(arguments), file=sys.stderr, flush=True)
    subprocess.run(arguments, check=True, stdout=sys.stderr, stderr=sys.stderr, **kwargs)


def download(url: str, path: Path, expected_bytes: int, expected_hash: str):
    if path.exists():
        if path.stat().st_size != expected_bytes or sha256(path) != expected_hash:
            raise ValueError(f"cached download does not match its pin: {path}")
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=path.name + ".", delete=False) as target:
        temporary = Path(target.name)
        try:
            count = 0
            digest = hashlib.sha256()
            with urllib.request.urlopen(url, timeout=60) as response:
                if not response.geturl().startswith("https://"):
                    raise ValueError("toolchain download redirected outside HTTPS")
                while chunk := response.read(1024 * 1024):
                    count += len(chunk)
                    if count > expected_bytes:
                        raise ValueError("toolchain download exceeds pinned size")
                    target.write(chunk)
                    digest.update(chunk)
            if count != expected_bytes or digest.hexdigest() != expected_hash:
                raise ValueError("toolchain archive size/SHA-256 differs from official pin")
            target.flush()
            os.fsync(target.fileno())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def extract_toolchain(archive: Path, destination: Path):
    with tarfile.open(archive, "r:gz") as stream:
        members = stream.getmembers()
        if len(members) > 10000 or sum(entry.size for entry in members) > 1024 * 1024 * 1024:
            raise ValueError("toolchain archive exceeds extraction bounds")
        for entry in members:
            name = PurePosixPath(entry.name)
            if name.is_absolute() or ".." in name.parts or not (
                    entry.isfile() or entry.isdir() or entry.issym()):
                raise ValueError("invalid toolchain archive entry")
        if destination.exists():
            # Validate the complete cached prebuilt tree against the verified
            # archive before returning compiler executables to the caller.
            for entry in members:
                item = destination / entry.name
                if not item.resolve().is_relative_to(destination.resolve()):
                    raise ValueError("cached toolchain escapes its directory")
                if entry.isfile():
                    original = stream.extractfile(entry)
                    if original is None or item.is_symlink() or not item.is_file() or sha256(item) != hashlib.sha256(original.read()).hexdigest():
                        raise ValueError(f"cached toolchain file differs from archive: {entry.name}")
                elif entry.issym() and (not item.is_symlink() or os.readlink(item) != entry.linkname):
                    raise ValueError(f"cached toolchain link differs from archive: {entry.name}")
                elif entry.isdir() and (item.is_symlink() or not item.is_dir()):
                    raise ValueError(f"cached toolchain directory differs from archive: {entry.name}")
            return
        if not hasattr(tarfile, "data_filter"):
            raise ValueError("Python with tarfile.data_filter is required (use Python 3.12 or newer)")
        temporary = Path(tempfile.mkdtemp(prefix="toolchain-", dir=destination.parent))
        try:
            stream.extractall(temporary, filter="data")
            os.rename(temporary, destination)
        finally:
            if temporary.exists():
                shutil.rmtree(temporary)


def prepare(cache: Path, output: Path | None = None) -> dict:
    cache = cache.resolve()
    cache.mkdir(parents=True, exist_ok=True)
    source = cache / ("source-" + PINS["source"]["commit"][:12])
    if not source.exists():
        temporary = Path(tempfile.mkdtemp(prefix="source-", dir=cache))
        try:
            run(["git", "init", str(temporary)])
            run(["git", "-C", str(temporary), "remote", "add", "origin", PINS["source"]["url"]])
            run(["git", "-C", str(temporary), "fetch", "--depth=1", "origin", PINS["source"]["commit"]])
            run(["git", "-C", str(temporary), "checkout", "--detach", "FETCH_HEAD"])
            os.rename(temporary, source)
        finally:
            if temporary.exists():
                shutil.rmtree(temporary)
    revision = subprocess.check_output(["git", "-C", str(source), "rev-parse", "HEAD"], text=True).strip()
    if revision != PINS["source"]["commit"]:
        raise ValueError("existing source cache is not the pinned revision")
    archive = cache / "arm-eabi-4.8.tar.gz"
    compiler = PINS["toolchain"]
    download(compiler["archive_url"], archive, compiler["archive_bytes"], compiler["archive_sha256"])
    toolchain = cache / ("toolchain-" + compiler["commit"][:12])
    extract_toolchain(archive, toolchain)
    cross_compile = str(toolchain / "bin/arm-eabi-")
    if sha256(Path(cross_compile + "gcc")) != compiler["gcc_sha256"]:
        raise ValueError("extracted GCC executable differs from its pin")
    report = {"schema": "diamond.alcatel9006w.kernel-prepared.v1",
              "source_directory": str(source), "cross_compile": cross_compile,
              "source": PINS["source"], "toolchain": compiler}
    output = output.resolve() if output else cache / "prepared.json"
    if output.is_relative_to(source) or output.is_relative_to(toolchain) or output == archive:
        raise ValueError("preparation manifest would overwrite a source/toolchain input")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=output.parent, prefix=output.name + ".", delete=False) as stream:
        temporary = Path(stream.name)
        json.dump(report, stream, indent=2)
        stream.write("\n")
    os.replace(temporary, output)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, help="Preparation JSON; defaults to CACHE/prepared.json")
    args = parser.parse_args()
    try:
        report = prepare(args.cache_dir, args.output)
    except (OSError, ValueError, subprocess.CalledProcessError, tarfile.TarError) as error:
        parser.exit(1, f"kernel preparation failed: {error}\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
