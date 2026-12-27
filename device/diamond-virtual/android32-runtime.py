#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Prepare a minimal --android32 system directory from local Bionic files."""
import argparse
from pathlib import Path
import shutil
import subprocess
import tempfile
import zipfile


def debugfs_path():
    for directory in (None, "/opt/homebrew/opt/e2fsprogs/sbin", "/usr/local/opt/e2fsprogs/sbin",
                      "/usr/sbin", "/sbin"):
        tool = shutil.which("debugfs", path=directory)
        if tool:
            return tool
    raise ValueError("Install e2fsprogs to read the Runtime APEX payload.")


def check_arm32(path):
    with path.open("rb") as stream:
        header = stream.read(52)
    if len(header) != 52 or header[:6] != b"\x7fELF\x01\x01" or header[16:20] != b"\x03\x00\x28\x00":
        raise ValueError(f"Expected a little-endian ARM32 shared ELF file for {path.name}")
    path.chmod(0o755 if path.name == "linker" else 0o644)


def prepare(apex, output, liblog):
    if output.exists() or output.is_symlink():
        raise ValueError(f"Output {output} already exists. Choose a new directory.")
    debugfs = debugfs_path()
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        image = Path(tmp) / "apex_payload.img"
        with zipfile.ZipFile(apex) as package:
            if package.namelist().count(image.name) != 1:
                raise ValueError("Expected a Runtime APEX containing one apex_payload.img")
            with package.open(image.name) as source, image.open("xb") as dest:
                shutil.copyfileobj(source, dest)

        system = Path(tmp) / "system"
        for directory in (system, system / "bin", system / "lib"):
            directory.mkdir()
            directory.chmod(0o755)
        for name in ("linker", "libc.so", "libm.so", "libdl.so", "libdl_android.so"):
            source = "/bin/linker" if name == "linker" else "/lib/bionic/" + name
            dest = system / ("bin" if name == "linker" else "lib") / name
            # debugfs can exit successfully even when an image path is missing.
            with dest.open("xb") as stream:
                result = subprocess.run([debugfs, "-R", "cat " + source, image],
                                        stdout=stream, stderr=subprocess.PIPE)
            if result.returncode or not dest.stat().st_size:
                error = result.stderr.decode(errors="replace").strip()
                raise ValueError(f"Cannot read {source} from the Runtime APEX. {error}")
            check_arm32(dest)
        if liblog:
            dest = system / "lib/liblog.so"
            shutil.copyfile(liblog, dest)
            check_arm32(dest)
        system.rename(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("apex", type=Path, help="Local com.android.runtime-arm.apex")
    parser.add_argument("output", type=Path, help="New directory for bin/linker and lib/*.so")
    parser.add_argument("--liblog", type=Path, help="Optional ARM32 Android liblog.so")
    args = parser.parse_args()
    try:
        prepare(args.apex, args.output, args.liblog)
    except (OSError, ValueError, zipfile.BadZipFile, RuntimeError) as exc:
        parser.error(str(exc))
    print(f"Prepared Android ARM32 system in {args.output}")


if __name__ == "__main__":
    main()
