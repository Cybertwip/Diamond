#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Build the vendored Box86 ARMhf executable without installing on the host."""
import argparse
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile

from build_cache import digest_file, fingerprint_tree, identity, lock, write_marker

REPO = Path(__file__).resolve().parents[2]


def require_armhf_elf(path):
    with path.open("rb") as stream:
        header = stream.read(52)
    if (len(header) != 52 or header[:6] != b"\x7fELF\x01\x01"
            or struct.unpack_from("<H", header, 18)[0] != 40
            or struct.unpack_from("<H", header, 16)[0] not in (2, 3)
            or not struct.unpack_from("<I", header, 36)[0] & 0x400):
        raise RuntimeError(f"Expected a little-endian ARM32 hard-float executable: {path}")


def compiler_identity(cc):
    # GCC's driver, compiler executable, linker and ABI startup objects can be
    # upgraded independently by the distro. Keep their CMake objects isolated.
    target = subprocess.check_output([cc, "-dumpmachine"], text=True).strip()
    if not target.startswith("arm") or not target.endswith("gnueabihf"):
        raise RuntimeError(f"Expected an ARMhf compiler, not {target}: {cc}")
    members = {}
    for name in ("cc1", "as", "ld"):
        value = subprocess.check_output([cc, "-print-prog-name=" + name], text=True).strip()
        candidate = Path(value) if Path(value).is_absolute() else shutil.which(value)
        if candidate and Path(candidate).is_file():
            members[name] = digest_file(candidate)
    for name in ("crt1.o", "libgcc.a", "libc.so"):
        value = Path(subprocess.check_output([cc, "-print-file-name=" + name], text=True).strip())
        if value.is_file():
            members[name] = digest_file(value)
    return identity({"compiler": str(Path(cc).resolve()), "driver": digest_file(cc), "target": target, "members": members,
                     "cmake": subprocess.check_output(["cmake", "--version"], text=True).splitlines()[0],
                     "recipe": digest_file(__file__)})


def source_file(path):
    return ".git" not in path.parts and path.as_posix() != "src/git_head.h"


def build(work, output, compiler, jobs):
    source = REPO / "apps/box86"
    if not (source / "CMakeLists.txt").is_file():
        raise RuntimeError("Vendored apps/box86 source is missing")
    cc = shutil.which(compiler)
    if cc is None:
        raise RuntimeError(f"Missing ARMhf compiler: {compiler}")
    cc = str(Path(cc).absolute())
    toolchain = compiler_identity(cc)
    work = Path(work).resolve() / ("armhf-" + toolchain)
    output = Path(output).resolve()
    with lock(work / ".build.lock"):
        local = work / "source"
        local.mkdir(exist_ok=True)
        source_key = fingerprint_tree(source, source_file)
        build_dir = work / "build"
        binary = build_dir / "box86"
        marker = work / ".diamond-built.json"
        hit = False
        try:
            if marker.is_file() and binary.is_file():
                require_armhf_elf(binary)
                hit = json.loads(marker.read_text()) == {"source": source_key, "sha256": digest_file(binary)}
        except (RuntimeError, ValueError, OSError):
            pass
        if not hit:
            # An invalid or stale final binary might be newer than every
            # object, so force linking instead of blessing unverified bytes.
            binary.unlink(missing_ok=True)
            # Reuse CMake's tree while updating only modified source bytes.
            # Multipass git archives give files new mtimes across commits.
            subprocess.run(["rsync", "-a", "--checksum", "--no-times", "--omit-dir-times", "--delete",
                            "--exclude=/.git", "--exclude=/src/git_head.h",
                            str(source) + "/", str(local) + "/"], check=True)
            subprocess.run([
                "cmake", "-S", str(local), "-B", str(build_dir),
                "-DCMAKE_SYSTEM_NAME=Linux", "-DCMAKE_SYSTEM_PROCESSOR=arm",
                "-DCMAKE_C_COMPILER=" + cc, "-DCMAKE_ASM_COMPILER=" + cc,
                "-DCMAKE_C_FLAGS=-march=armv7-a -mfpu=neon-vfpv4 -mfloat-abi=hard -marm",
                "-DCMAKE_BUILD_TYPE=Release", "-DARM_DYNAREC=ON", "-DNOGIT=ON",
                "-DBUILD_TESTING=OFF", "-DNO_LIB_INSTALL=ON", "-DNO_CONF_INSTALL=ON",
            ], check=True)
            subprocess.run(["cmake", "--build", str(build_dir),
                            "--target", "box86", "--parallel", str(jobs)], check=True)
            require_armhf_elf(binary)
            write_marker(marker, json.dumps({"source": source_key, "sha256": digest_file(binary)}) + "\n")
        else:
            print(f"Reusing verified Box86 ARMhf executable: {binary}", flush=True)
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
    parser.add_argument("--jobs", type=int, default=int(os.environ.get("DIAMOND_JOBS") or min(128, os.cpu_count() or 1)))
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error("--jobs must be positive")
    build(args.work, args.output, args.compiler, args.jobs)


if __name__ == "__main__":
    main()
