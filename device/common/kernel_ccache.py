#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Configure a local, content-keyed GCC ccache for a Diamond Kbuild invocation."""
from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import re
import shlex
import shutil
import stat
import subprocess
import sys


def which(program, environment):
    return shutil.which(program, path=environment.get("PATH", os.defpath))


def locate_compiler(program, environment):
    """Resolve the real compiler by skipping ccache masquerade symlinks."""
    cache = which("ccache", environment)
    cache_path = Path(cache).resolve() if cache else None
    if os.path.dirname(program):
        candidates = [program]
    else:
        candidates = [str(Path(part) / program) for part in
                      environment.get("PATH", os.defpath).split(os.pathsep)]
    for candidate in candidates:
        # Path('') / name drops './', so use an absolute spelling for which.
        executable = which(os.path.abspath(candidate), environment)
        if not executable:
            continue
        resolved = Path(executable).resolve()
        if resolved == cache_path or resolved.name == "ccache":
            continue
        # Keep GCC's invocation name and toolchain search prefix.
        return executable
    return None


def supported_target(arch, target):
    family = {
        "arm": r"arm[a-z0-9_]*",
        "arm64": r"aarch64(?:_be)?",
        "x86": r"(?:i[3-6]86|x86_64)",
    }.get(arch)
    return family is not None and re.fullmatch(family + r"-[a-zA-Z0-9_.+-]+", target) is not None


def compiler_identity(arch, compiler, environment):
    def probe(option):
        return subprocess.check_output(
            [compiler, option], env=environment, text=True,
            stderr=subprocess.DEVNULL, timeout=8,
        ).strip()

    target = probe("-dumpmachine")
    if not supported_target(arch, target):
        raise ValueError(f"compiler target {target!r} does not match Kbuild ARCH={arch}")
    identity = hashlib.sha256(f"diamond.kernel-ccache.v1\0{arch}\0{target}\0".encode())
    for name, program in (("gcc", compiler), ("cc1", probe("-print-prog-name=cc1")),
                          ("as", probe("-print-prog-name=as"))):
        executable = which(program, environment) if program else None
        if executable is None:
            raise ValueError(f"cannot find GCC's {name}")
        digest = hashlib.sha256()
        with Path(executable).open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        identity.update(name.encode() + b"\0" + digest.digest())
    return target, identity.hexdigest()


def private_directory(path):
    # Multiple builds for the same operator may share it; another OS user's
    # writable cache must never be a source of kernel object files.
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    status = path.lstat()
    if not stat.S_ISDIR(status.st_mode) or status.st_uid != os.geteuid() or status.st_mode & 0o022:
        raise ValueError(f"compiler cache must be an owner-controlled directory: {path}")
    if not os.access(path, os.W_OK | os.X_OK):
        raise ValueError(f"compiler cache is not writable: {path}")


def cache_root(environment):
    configured = (environment.get("DIAMOND_SHARED_BUILD_CACHE")
                  or environment.get("CCACHE_DIR"))
    if configured:
        path = Path(configured).expanduser()
        if not path.is_absolute():
            raise ValueError("configure an absolute DIAMOND_SHARED_BUILD_CACHE or CCACHE_DIR")
        return path.resolve()
    return Path(environment.get("HOME") or Path.home()).resolve() / "diamond-work" / "shared-build-cache"


def configure(arch, compiler, environment):
    """Return Kbuild assignments, scoped environment and a diagnostic.

    A directory hit is not a compile hit. Kbuild keeps its own worktree and O=
    products, and ccache independently checks each fully preprocessed compile.
    """
    env = dict(environment)
    # User/site ccache config must not turn on path-relaxation, remote storage,
    # ignored headers, hardlinks, or other policies for these kernel objects.
    clean = {key: value for key, value in env.items() if not key.startswith("CCACHE_")}
    fallback = [], env
    if compiler is not None and re.search(r"[\r\n\$#]", compiler) is None:
        # Resolve a real compiler on the uncached path too so a legacy
        # masquerade PATH cannot accidentally enable an unscoped cache.
        fallback = [f"CC={shlex.quote(compiler)}"], clean
    if env.get("DIAMOND_KERNEL_CCACHE") == "0" or env.get("CCACHE_DISABLE") not in (None, "", "0"):
        return (*fallback, "disabled by operator")
    usable = which("ccache", env)
    if not usable or not compiler or not fallback[0]:
        return (*fallback, "ccache or a usable GCC command is unavailable")
    if re.search(r"[\r\n\$#]", usable):
        return (*fallback, "unsupported characters in ccache executable path")
    try:
        version = subprocess.check_output([usable, "--version"], env=clean, text=True,
                                          stderr=subprocess.DEVNULL, timeout=8).splitlines()
        release = re.match(r"ccache version ([0-9]+)\.", version[0]) if version else None
        if release is None or int(release[1]) < 4:
            raise ValueError("ccache 4 or later is required")
        target, identity = compiler_identity(arch, compiler, clean)
        root = cache_root(env)
        namespace = root / "kernel-ccache"
        private_directory(namespace)
        key = namespace / f"{arch}-{target}-{identity}"
        private_directory(key)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        return (*fallback, f"uncached: {exc}")
    clean.update(
        CCACHE_CONFIGPATH=os.devnull,
        CCACHE_DIR=str(key),
        CCACHE_COMPILERCHECK="content",
        CCACHE_NODIRECT="1",
        CCACHE_NODEPEND="1",
        CCACHE_NOHARDLINK="1",
        CCACHE_HASHDIR="1",
        CCACHE_MAXSIZE="2G",
    )
    return [f"CC={shlex.quote(usable)} {shlex.quote(compiler)}"], clean, f"local cache {key}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arch", required=True)
    parser.add_argument("--compiler", required=True)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        parser.error("missing Kbuild command")
    compiler = locate_compiler(args.compiler, os.environ)
    variables, environment, note = configure(args.arch, compiler, os.environ)
    print(f"[diamond-kernel-cache] {note}", file=sys.stderr, flush=True)
    os.execvpe(command[0], [command[0], *variables, *command[1:]], environment)


if __name__ == "__main__":
    main()
