#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Compile APK Starter's pinned ATL/ART stack inside Debian ARMhf.

Use a native ARMhf or binfmt/QEMU-enabled Linux build worker. The compiler,
JDK, source checkouts and build cache are not included in the firmware.
"""
from __future__ import annotations
import argparse
import fcntl
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import platform
import shutil
import stat
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
STARTER = REPO / "apps/apk-starter"
PREFIX = "/opt/diamond-apk"


def package_list(path):
    return [word for line in path.read_text().splitlines()
            for word in line.partition("#")[0].split()]


RUNTIME_PACKAGES = package_list(HERE / "android-runtime-packages.txt")


def run(args, **kwargs):
    args = [str(a) for a in args]
    print("+", " ".join(args), flush=True)
    subprocess.run(args, check=True, **kwargs)


def authenticated_debian():
    path = HERE.parent / "alcatel-9006w/application_runtime.py"
    spec = importlib.util.spec_from_file_location("diamond_debian_runtime", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def source_id():
    digest = hashlib.sha256()
    for path in sorted(STARTER.rglob("*")):
        relative = path.relative_to(STARTER)
        if not path.is_file() or path.is_symlink():
            continue
        if any(part in {".git", "__pycache__", "packagecache", "build", ".pytest_cache"}
               for part in relative.parts):
            continue
        if (relative.parts[:2] == ("native", "subprojects") and path.suffix != ".wrap"
                and relative.parts[2:3] != ("packagefiles",)):
            continue
        digest.update(str(relative).encode() + b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    digest.update(Path(__file__).read_bytes())
    digest.update((HERE / "android-runtime-packages.txt").read_bytes())
    return digest.hexdigest()


def validate_prefix(prefix):
    for name in ("bin/android-translation-layer", "bin/dalvikvm", "bin/dex2oat",
                 "lib/art/libart.so", "lib/art/libart-compiler.so",
                 "bin/apk-starter", "share/apk-starter/aurora.apk"):
        if not (prefix / name).is_file():
            raise RuntimeError("Missing built Android component: " + name)
    for path in prefix.rglob("*"):
        if path.is_symlink() or not path.is_file():
            continue
        with path.open("rb") as fp:
            header = fp.read(52)
        if header[:4] == b"\x7fELF":
            if (header[4:6] != b"\x01\x01" or header[18:20] != b"\x28\x00"
                    or (int.from_bytes(header[16:18], "little") in (2, 3)
                        and not int.from_bytes(header[36:40], "little") & 0x400)):
                raise RuntimeError(f"Non-ARMhf Android payload: {path}")
    # This independently verifies the actual staged seed, not a build marker.
    env = dict(os.environ, PYTHONPATH=str(STARTER / "src"), PYTHONDONTWRITEBYTECODE="1")
    run(["python3", "-c",
         "import sys; from pathlib import Path; from apk_starter.diamond import verify_seed; verify_seed(Path(sys.argv[1]), pinned=True)",
         prefix / "share/apk-starter/aurora.apk"], env=env)


def compile_runtime(work, jobs):
    if platform.system() != "Linux":
        raise RuntimeError("Android builds must run inside the Linux worker")
    identity = source_id()
    root = work / ("armhf-" + identity[:20])
    root.mkdir(parents=True, exist_ok=True)
    prefix = root / "build/output/opt/diamond-apk"
    marker = root / "build/.diamond-build-complete"
    if marker.is_file() and marker.read_text().strip() == identity:
        validate_prefix(prefix)
        return prefix
    sudo = [] if os.geteuid() == 0 else ["sudo", "-n"]
    if not shutil.which("mmdebstrap"):
        raise RuntimeError("Install mmdebstrap and qemu-user-static/binfmt-support on the Linux worker")
    packages = sorted(set(package_list(STARTER / "native/packages-debian.txt") +
                          RUNTIME_PACKAGES + ["ca-certificates", "passwd", "util-linux"]))
    debian = authenticated_debian()
    keyring, _ = debian.archive_keyring()
    # mmdebstrap configures packages (JDK, pkg-config, Java certificates,
    # GLib schemas) that cannot be used from an unconfigured dpkg extraction.
    if not (root / ".diamond-bootstrap-complete").is_file():
        if any(root.iterdir()):
            raise RuntimeError(f"Incomplete Android bootstrap at {root}; remove that build-only directory and retry")
        run([*sudo, "mmdebstrap", "--mode=root", "--architectures=armhf",
             "--variant=buildd", "--include=" + ",".join(packages),
             "--keyring=" + str(keyring), "trixie", root,
             "deb https://deb.debian.org/debian trixie main",
             "deb https://deb.debian.org/debian-security trixie-security main"])
        run([*sudo, "touch", root / ".diamond-bootstrap-complete"])
    uid = os.getuid() if os.getuid() else 1000
    gid = os.getgid() if os.getuid() else 1000
    run([*sudo, "install", "-d", "-m", "0755", "-o", str(uid), "-g", str(gid), root / "build"])
    source = root / "build/src"
    if not source.exists():
        run([*sudo, "install", "-d", "-m", "0755", "-o", str(uid), "-g", str(gid), source])
        run(["rsync", "-a", "--exclude=.git", "--exclude=__pycache__", "--exclude=.pytest_cache",
             "--exclude=packagecache", "--exclude=build",
             "--include=/native/subprojects/*.wrap",
             "--include=/native/subprojects/packagefiles/***",
             "--exclude=/native/subprojects/*",
             str(STARTER) + "/", str(source) + "/"])
        # Vendored upstream sources are not substituted for the exact revisions
        # in native/subprojects/*.wrap, which include the app-store/split hooks.
        if os.getuid() == 0:
            run(["chown", "-R", f"{uid}:{gid}", source])
    # The private mount namespace dies with the build command; no host proc or
    # dev mounts survive a failed compiler. The compiler itself is non-root.
    command = r'''
set -eu
root="$1"; user="$2"; jobs="$3"
mount --make-rprivate /
mount -t proc -o nosuid,nodev,noexec proc "$root/proc"
mount --bind /dev "$root/dev"
chroot --userspec="$user" "$root" /usr/bin/env HOME=/build PATH=/usr/bin:/bin     LANG=C.UTF-8 LC_ALL=C.UTF-8 DIAMOND_JOBS="$jobs" /bin/sh -eu -c '
        cd /build/src
        if [ ! -f /build/native/meson-private/coredata.dat ]; then
            meson setup /build/native native --prefix=/opt/diamond-apk --buildtype=release                 -Ddiamond_arm32=true -Ddigitalis=false
        fi
        meson compile -C /build/native -j "$DIAMOND_JOBS"
        DESTDIR=/build/output meson install -C /build/native --no-rebuild
    '
'''
    run([*sudo, "unshare", "--mount", "--propagation", "private", "/bin/sh", "-c",
         command, "diamond-android-build", root, f"{uid}:{gid}", str(jobs)])
    validate_prefix(prefix)
    marker.write_text(identity + "\n")
    return prefix


def merge_tree(src, dest):
    """Merge authenticated distribution files without following file symlinks."""
    if not src.is_dir():
        return
    dest.mkdir(parents=True, exist_ok=True)
    for path in sorted(src.iterdir()):
        target = dest / path.name
        if path.is_symlink():
            if target.is_symlink() or target.is_file():
                target.unlink()
            elif target.exists():
                continue
            target.symlink_to(os.readlink(path))
        elif path.is_dir():
            if target.is_symlink() and not target.is_dir():
                target.unlink()
            merge_tree(path, target)
        elif path.is_file():
            if target.is_symlink():
                target.unlink()
            if target.is_dir():
                continue
            shutil.copyfile(path, target)
            target.chmod(stat.S_IMODE(path.stat().st_mode) & 0o777)


def stage_dependencies(output, work):
    # J36's existing apps root contains only a selected dependency closure.
    # Supply the complete authenticated runtime package closure, not the SDK.
    debian = authenticated_debian()
    archives, records = debian.apt_download(work / "apt-runtime", RUNTIME_PACKAGES)
    with tempfile.TemporaryDirectory(prefix="android-deps-", dir=work) as tmp:
        stage = Path(tmp)
        debian.extract_packages(archives, stage)
        debian.normalize_links(stage, remove_dangling=True)
        for name in ("usr/bin", "usr/sbin", "usr/lib", "usr/share/gtk-4.0",
                     "usr/share/glib-2.0", "usr/share/gir-1.0", "usr/share/icons",
                     "usr/share/mime", "usr/share/fonts", "usr/share/fontconfig",
                     "usr/share/dbus-1", "usr/share/ca-certificates",
                     "etc/gtk-4.0", "etc/fonts", "etc/dbus-1", "etc/ssl/certs"):
            merge_tree(stage / name, output / name)
        # Keep the distro's copyright notices beside the other J36 licenses.
        for path in (stage / "usr/share/doc").glob("*/copyright"):
            if path.is_file():
                target = output / "licenses" / (path.parent.name + ".copyright")
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, target)
    (output / "opt").mkdir(exist_ok=True)
    (output / "opt/diamond-android-packages.json").write_text(json.dumps(records, indent=2) + "\n")


def build(work, output, jobs, dependencies):
    work = work.resolve()
    work.mkdir(parents=True, exist_ok=True)
    output = output.resolve()
    if not output.is_dir():
        raise RuntimeError("Application runtime staging root must exist")
    if not 1 <= jobs <= 128:
        raise ValueError("Android build jobs must be between 1 and 128")
    with (work / ".build.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        prefix = compile_runtime(work, jobs)
        if dependencies:
            stage_dependencies(output, work)
        destination = output / PREFIX.lstrip("/")
        if destination.exists():
            shutil.rmtree(destination)
        shutil.copytree(prefix, destination, symlinks=True)
        # Headers, static archives and SDK metadata are not target assets.
        for sub in ("include", "lib/pkgconfig", "share/man", "share/doc"):
            path = destination / sub
            if path.is_dir():
                shutil.rmtree(path)
        for path in destination.rglob("*"):
            if path.is_file() and not path.is_symlink():
                if path.suffix in (".a", ".la"):
                    path.unlink()
                else:
                    path.chmod(stat.S_IMODE(path.stat().st_mode) & 0o777)
        validate_prefix(destination)
        # Extracted .deb packages have not executed their schema triggers.
        # Gtk file choosers and settings require the architecture-independent cache.
        schemas = output / "usr/share/glib-2.0/schemas"
        if not schemas.is_dir():
            raise RuntimeError("Missing GTK/GLib schemas in the Android runtime")
        if not shutil.which("glib-compile-schemas"):
            raise RuntimeError("Install libglib2.0-bin on the Linux build worker")
        run(["glib-compile-schemas", "--strict", schemas])
        if not (schemas / "gschemas.compiled").is_file():
            raise RuntimeError("GTK schema compilation did not produce a cache")
        if not (output / "usr/bin/box86").is_file():
            raise RuntimeError("Missing ARMhf Box86 binary in apps image")
        launcher = destination / "bin/diamond-box86"
        shutil.copyfile(HERE / "box86-launcher.py", launcher)
        launcher.chmod(0o755)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--stage-dependencies", action="store_true")
    args = parser.parse_args()
    build(args.work, args.output, args.jobs, args.stage_dependencies)
