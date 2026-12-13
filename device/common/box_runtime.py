#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Cross-build Diamond's Linux x86 emulator for the selected ARM userspace."""
import argparse
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
from typing import NamedTuple

from build_cache import digest_file, fingerprint_tree, identity, lock, write_marker

REPO = Path(__file__).resolve().parents[2]


class BoxTarget(NamedTuple):
    name: str
    abi: str
    processor: str
    compiler: str
    options: tuple


TARGETS = {
    32: BoxTarget("box86", "armhf", "arm", "arm-linux-gnueabihf-gcc",
                  ("-DCMAKE_C_FLAGS=-march=armv7-a -mfpu=neon-vfpv4 -mfloat-abi=hard -marm",)),
    64: BoxTarget("box64", "arm64", "aarch64", "aarch64-linux-gnu-gcc",
                  ("-DARM64=ON", "-DBOX32=ON", "-DBOX32_BINFMT=OFF", "-DWOW64=OFF")),
}


def require_elf(path, architecture):
    with path.open("rb") as stream:
        header = stream.read(64)
    ehsize, elf_class, machine = {32: (52, 1, 40), 64: (64, 2, 183)}[architecture]
    if (len(header) < ehsize or header[:6] != b"\x7fELF" + bytes([elf_class, 1])
            or struct.unpack_from("<H", header, 18)[0] != machine
            or struct.unpack_from("<H", header, 16)[0] not in (2, 3)
            or (architecture == 32 and not struct.unpack_from("<I", header, 36)[0] & 0x400)):
        raise RuntimeError(f"Expected a little-endian {TARGETS[architecture].abi} executable: {path}")


def compiler_identity(cc, architecture):
    # GCC's driver, compiler executable, linker and ABI startup objects can be
    # upgraded independently by the distro. Keep their CMake objects isolated.
    target = subprocess.check_output([cc, "-dumpmachine"], text=True).strip()
    if architecture == 64:
        compatible = target.startswith("aarch64-") and target.endswith("-linux-gnu")
    else:
        compatible = target.startswith("arm") and target.endswith("gnueabihf")
    if not compatible:
        raise RuntimeError(f"Expected {TARGETS[architecture].abi} compiler, got {target}: {cc}")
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


def build(work, output, compiler, jobs, *, architecture=32):
    profile = TARGETS[architecture]
    source = REPO / "apps" / profile.name
    if not (source / "CMakeLists.txt").is_file():
        raise RuntimeError(f"Vendored apps/{profile.name} source is missing")
    cc = shutil.which(compiler)
    if cc is None:
        raise RuntimeError(f"Missing {profile.abi} compiler: {compiler}")
    cc = str(Path(cc).absolute())
    toolchain = compiler_identity(cc, architecture)
    work = Path(work).resolve() / (profile.abi + "-" + toolchain)
    output = Path(output).resolve()
    with lock(work / ".build.lock"):
        local = work / "source"
        local.mkdir(exist_ok=True)
        source_key = fingerprint_tree(source, source_file)
        build_dir = work / "build"
        binary = build_dir / profile.name
        marker = work / ".diamond-built.json"
        hit = False
        try:
            if marker.is_file() and binary.is_file() and not binary.is_symlink():
                require_elf(binary, architecture)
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
            if architecture == 64:
                # The archive build uses NOGIT, but upstream still declares
                # this generated header as a dependency of the Box64 target.
                (local / "src/git_head.h").touch()
            subprocess.run([
                "cmake", "-S", str(local), "-B", str(build_dir),
                "-DCMAKE_SYSTEM_NAME=Linux", "-DCMAKE_SYSTEM_PROCESSOR=" + profile.processor,
                "-DCMAKE_C_COMPILER=" + cc, "-DCMAKE_ASM_COMPILER=" + cc,
                *profile.options,
                "-DCMAKE_BUILD_TYPE=Release", "-DARM_DYNAREC=ON", "-DNOGIT=ON",
                "-DBUILD_TESTING=OFF", "-DNO_LIB_INSTALL=ON", "-DNO_CONF_INSTALL=ON",
            ], check=True)
            subprocess.run(["cmake", "--build", str(build_dir),
                            "--target", profile.name, "--parallel", str(jobs)], check=True)
            require_elf(binary, architecture)
            write_marker(marker, json.dumps({"source": source_key, "sha256": digest_file(binary)}) + "\n")
        else:
            print(f"Reusing verified {profile.name} {profile.abi} executable: {binary}", flush=True)
        output.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=output.parent) as temporary:
            staged = Path(temporary) / output.name
            shutil.copy2(binary, staged)
            staged.chmod(0o755)
            os.replace(staged, output)
    print(f"{profile.name} {profile.abi}: {output}", flush=True)


def main(*, legacy=False):
    from build import default_jobs, kernel_architecture

    parser = argparse.ArgumentParser(description=__doc__)
    if legacy:
        parser.set_defaults(architecture=32)
    else:
        parser.add_argument("--architecture", type=int, choices=TARGETS, required=True)
    parser.add_argument("--work", type=Path, required=legacy)
    parser.add_argument("--output", type=Path, required=legacy)
    parser.add_argument("--compiler")
    parser.add_argument("--jobs", type=int)
    args = parser.parse_args()
    if args.jobs is None:
        args.jobs = default_jobs("x86-runtime")
    if args.jobs < 1:
        parser.error("--jobs must be positive")
    target = TARGETS[args.architecture]
    arch = kernel_architecture(args.architecture)
    stage = REPO / "build/stage/diamond"
    shared = Path(os.environ.get("DIAMOND_SHARED_BUILD_CACHE") or stage / "shared-build-cache" / arch)
    root = stage / "x86-runtime" / arch
    build(args.work or shared / (target.name + "-build"), args.output or root / "usr/bin" / target.name,
          args.compiler or target.compiler, args.jobs, architecture=args.architecture)
    if args.output is None:
        license_dir = root / "opt/diamond/licenses" / target.name
        license_dir.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(REPO / "apps" / target.name / "LICENSE", license_dir / "LICENSE")


if __name__ == "__main__":
    main()
