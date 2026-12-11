#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Build the vendored Box86 ARMhf executable without installing on the host."""
import argparse
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile

REPO = Path(__file__).resolve().parents[2]


def require_armhf_elf(path):
    with path.open("rb") as stream:
        header = stream.read(52)
    if (len(header) != 52 or header[:6] != b"\x7fELF\x01\x01"
            or struct.unpack_from("<H", header, 18)[0] != 40
            or struct.unpack_from("<H", header, 16)[0] not in (2, 3)
            or not struct.unpack_from("<I", header, 36)[0] & 0x400):
        raise RuntimeError(f"Expected a little-endian ARM32 hard-float executable: {path}")


def build(work, output, compiler, jobs):
    source = REPO / "apps/box86"
    if not (source / "CMakeLists.txt").is_file():
        raise RuntimeError("Vendored apps/box86 source is missing")
    cc = shutil.which(compiler)
    if cc is None:
        raise RuntimeError(f"Missing ARMhf compiler: {compiler}")
    work = Path(work).resolve()
    output = Path(output).resolve()
    work.mkdir(parents=True, exist_ok=True)
    local = work / "source"
    local.mkdir(exist_ok=True)
    # Upstream generators can write into the source tree; isolate their writes
    # from the checkout. Reuse the build directory for incremental compilation.
    subprocess.run(["rsync", "-a", "--delete", "--exclude=/.git",
                    str(source) + "/", str(local) + "/"], check=True)
    subprocess.run([
        "cmake", "-S", str(local), "-B", str(work / "build"),
        "-DCMAKE_SYSTEM_NAME=Linux", "-DCMAKE_SYSTEM_PROCESSOR=arm",
        "-DCMAKE_C_COMPILER=" + cc, "-DCMAKE_ASM_COMPILER=" + cc,
        "-DCMAKE_C_FLAGS=-march=armv7-a -mfpu=neon-vfpv4 -mfloat-abi=hard -marm",
        "-DCMAKE_BUILD_TYPE=Release", "-DARM_DYNAREC=ON", "-DNOGIT=ON",
        "-DNO_LIB_INSTALL=ON", "-DNO_CONF_INSTALL=ON",
    ], check=True)
    subprocess.run(["cmake", "--build", str(work / "build"),
                    "--target", "box86", "--parallel", str(jobs)], check=True)
    binary = work / "build/box86"
    require_armhf_elf(binary)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as temporary:
        staged = Path(temporary) / output.name
        shutil.copy2(binary, staged)
        staged.chmod(0o755)
        os.replace(staged, output)
    print(f"Box86 ARMhf: {output}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--compiler", default="arm-linux-gnueabihf-gcc")
    parser.add_argument("--jobs", type=int, default=max(1, os.cpu_count() or 1))
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error("--jobs must be positive")
    build(args.work, args.output, args.compiler, args.jobs)


if __name__ == "__main__":
    main()
