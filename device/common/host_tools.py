#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Build the native, USB-enabled flash command without elevating the build."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile

import kernel_source

REPO = Path(__file__).resolve().parents[2]


def child_environment(environment=None):
    """A Python subprocess does not inherit Make's jobserver descriptors."""
    result = dict(os.environ if environment is None else environment)
    for name in ("MAKEFLAGS", "MFLAGS", "MAKELEVEL", "MAKEOVERRIDES", "CARGO_MAKEFLAGS"):
        result.pop(name, None)
    return result


def checked_directory(path, root):
    for part in path.relative_to(root).parts:
        root = root / part
        if root.is_symlink() or (root.exists() and not root.is_dir()):
            raise ValueError(f"host tool output is not a regular directory: {root}")


def prepare(repo=REPO, go="go", jobs=None):
    repo = Path(repo).resolve()
    destination = repo / "build/package/tools"
    checked_directory(destination, repo)
    output = destination / "flash"
    for path in (output, destination / "diamond-debug"):
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise ValueError(f"existing host tool is not a regular file and was preserved: {path}")
    environment = child_environment()
    if jobs is not None:
        environment["GOMAXPROCS"] = str(jobs)
    go_path = shutil.which(go, path=environment.get("PATH"))
    if not go_path:
        raise ValueError("Go compiler is missing; install Go, then rerun the same make command")
    pkg_config = shlex.split(environment.get("PKG_CONFIG", "pkg-config"))
    if not pkg_config or not shutil.which(pkg_config[0], path=environment.get("PATH")):
        raise ValueError("pkg-config is missing; install pkg-config and libusb, then rerun the same make command")
    check = subprocess.run([*pkg_config, "--exists", "libusb-1.0"], env=environment,
                           stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    if check.returncode:
        raise ValueError("libusb development files are missing; on macOS run brew install libusb pkg-config, then rerun the same make command")
    # Host tools must remain native even when a target build exports GOOS/GOARCH.
    settings = subprocess.run([go_path, "env", "-json", "GOHOSTOS", "GOHOSTARCH"],
                              check=True, env=environment, capture_output=True, text=True)
    host = json.loads(settings.stdout)
    if host.get("GOHOSTOS") not in ("linux", "darwin") or not host.get("GOHOSTARCH"):
        raise ValueError("flash host tools require a native Linux or macOS Go compiler")
    environment.update(GOOS=host["GOHOSTOS"], GOARCH=host["GOHOSTARCH"], CGO_ENABLED="1", GOFLAGS="")
    link_flags = "-s -w"
    # Both USB backends get libusb from pkg-config. Apple's newer linker
    # warns when cgo combines their identical library flags.
    if host["GOHOSTOS"] == "darwin" and shutil.which("ld") and subprocess.run(
            ["ld", "-no_warn_duplicate_libraries", "-v"], env=environment,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0:
        link_flags += " -extldflags=-Wl,-no_warn_duplicate_libraries"
    for name in ("GOARM", "GOARM64", "GOAMD64"):
        environment.pop(name, None)
    with kernel_source._lock(repo / "build/stage/diamond/host-tools.lock"):
        destination.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".flash-build-", dir=destination) as temporary:
            temporary = Path(temporary)
            command = [go_path, "build", "-buildvcs=false", "-trimpath", "-tags", "libusb", "-ldflags=" + link_flags,
                       "-o", str(temporary / "flash"), "./cmd/mvii-flash"]
            print("Preparing native flash tool (MediaTek and Qualcomm USB).", flush=True)
            subprocess.run(command, cwd=repo / "tools", env=environment, check=True)
            binary = temporary / "flash"
            if not stat.S_ISREG(binary.lstat().st_mode) or binary.stat().st_size == 0:
                raise ValueError("Go did not produce a regular, nonempty flash executable")
            binary.chmod(0o755)
            helper = temporary / "diamond-debug"
            shutil.copyfile(repo / "tools/diamond-debug.py", helper)
            helper.chmod(0o755)
            os.replace(binary, output)
            os.replace(helper, destination / "diamond-debug")
    print(f"Host tools ready: {output}", flush=True)
    return output


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--go", default=os.environ.get("GO", "go"))
    args = parser.parse_args(argv)
    try:
        prepare(go=args.go)
        return 0
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        print(f"Host tool preparation failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
