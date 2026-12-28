#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Compile APK Starter's pinned ATL/ART stack inside Debian ARMhf.

Use a native ARMhf or binfmt/QEMU-enabled Linux build worker. The compiler,
JDK, source checkouts and build cache are not included in the firmware.
"""
from __future__ import annotations
import argparse
import configparser
import copy
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import platform
import re
import shlex
import shutil
import stat
import struct
import subprocess
import tempfile
import zipfile

from build_cache import digest_file, fingerprint_tree, identity, lock, write_marker

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
STARTER = REPO / "apps/apk-starter"
VENDORED = {
    "wolfssl": "configure.ac",
    "bionic_translation": "meson.build",
    "libopensles-standalone": "meson.build",
    "art_standalone": "Makefile",
    "android_translation_layer": "meson.build",
    "atl-doctor": "tools/build-jvmti-plugin.sh",
}
PREFIX = "/opt/diamond-apk"
MIRRORS = ["deb https://deb.debian.org/debian trixie main",
           "deb https://deb.debian.org/debian-security trixie-security main"]

# Keep the boot class path in art/runtime/parsed_options.cc order.
BOOT_JARS = ("core-oj", "apachehttp", "apache-xml", "bouncycastle", "core-junit",
             "core-libart", "hamcrest", "junit-runner", "okhttp", "wolfssljni")

GUEST_MOUNTS = r'''
set -eu
root="$1"; work="$2"; cache="$3"; user="$4"; jobs="$5"
mount --make-rprivate /
mount --bind "$root" "$root"
mount -o remount,bind,ro "$root"
mount -t proc -o nosuid,nodev,noexec proc "$root/proc"
mount --bind /dev "$root/dev"
mount --bind "$work" "$root/build"
mount --bind "$work/tmp" "$root/tmp"
'''

BUILD_COMMAND = GUEST_MOUNTS + r'''
base_key="$6"; art_key="$7"
mount --bind "$cache" "$root/diamond-cache"
# Do not inherit runner JAVA_HOME, Java tool options, or host build flags.
chroot --userspec="$user" "$root" /usr/bin/env -i HOME=/build PATH=/usr/lib/ccache:/usr/bin:/bin \
    LANG=C.UTF-8 LC_ALL=C.UTF-8 DIAMOND_JOBS="$jobs" CCACHE_DIR=/diamond-cache/ccache \
    DIAMOND_APK_STAGE_CACHE=/diamond-cache/stages DIAMOND_APK_BASE_KEY="$base_key" DIAMOND_APK_ART_KEY="$art_key" \
    CCACHE_COMPILERCHECK=content CCACHE_BASEDIR=/build MAKEFLAGS="--output-sync=target -j$jobs" \
    /bin/sh -eu -c '
        cd /build/src
        trap "ccache --show-stats || :" EXIT
        javac=$(readlink -f /usr/bin/javac) || javac=
        JAVA_HOME=${javac%/bin/javac}
        if [ ! -x "$javac" ] || [ ! -r "$JAVA_HOME/include/jni.h" ]; then
            echo "Debian ARMhf guest JDK missing; install openjdk-21-jdk-headless in the guest" >&2
            exit 1
        fi
        export JAVA_HOME
        if [ ! -f /build/native/build.ninja ]; then
            # A failed configure is not a resumable Ninja build.
            rm -rf -- /build/native
            meson setup /build/native native --prefix=/opt/diamond-apk --buildtype=release \
                --wrap-mode=nodownload -Djdk="$JAVA_HOME" -Ddiamond_arm32=true -Ddigitalis=false -Ddownload=false
        fi
        meson compile -C /build/native -j "$DIAMOND_JOBS"
        DESTDIR=/build/output meson install -C /build/native --no-rebuild
    ' diamond-guest
'''

# ART records the installed paths and DEX checksums. Run after alignment,
# with the finished JARs visible at their on-device paths. The verify filter
# avoids generating ARM32 compiled methods or JNI stubs.
PREPARE_ART = GUEST_MOUNTS + r'''
shift 5
mount --bind "$work/output/opt" "$root/opt"
prefix=/opt/diamond-apk
exec chroot --userspec="$user" "$root" /usr/bin/env -i HOME=/build XDG_CACHE_HOME=/build/cache \
    PATH="$prefix/bin:/usr/bin:/bin" LD_LIBRARY_PATH="$prefix/lib/art:$prefix/lib" LANG=C.UTF-8 \
    /bin/sh -eu -c '
        art=/opt/diamond-apk/lib/java/dex/art
        # ATL constructs the class path relative to libart.so.
        atl=/opt/diamond-apk/lib/art/../java/dex/android_translation_layer
        boot="$art/oat/arm/boot"
        mkdir -p "$art/oat/arm" "$atl/oat/arm"
        compile() {
            dex2oat --host --instruction-set=arm --instruction-set-features=default \
                --compiler-filter=verify "-j$jobs" "$@"
        }
        jobs=$1
        shift
        compile --base=0x70000000 --image="$boot.art" --oat-file="$boot.oat" "$@"
        for name in api-impl ghax; do
            context="PCL[]"
            if [ "$name" = ghax ]; then context="PCL[];PCL[$atl/api-impl.jar]"; fi
            compile --boot-image="$art/oat/boot.art" --class-loader-context="$context" \
                --dex-file="$atl/$name.jar" --oat-file="$atl/oat/arm/$name.odex"
        done
    ' diamond-art "$jobs" "$@"
'''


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


def include_source(relative):
    if any(part in {".git", "__pycache__", "packagecache", "build", ".pytest_cache"} for part in relative.parts):
        return False
    return (relative.parts[:2] != ("native", "subprojects")
            or relative.parts[2:3] == ("packagefiles",)
            or len(relative.parts) == 3 and relative.suffix == ".wrap")


def vendored_identities():
    return {p.name: fingerprint_tree(p, include_vendored) for p in vendored_sources()}


def source_id(vendored=None):
    check_tool_jars()
    return identity({"source": fingerprint_tree(STARTER, include_source),
                     "vendored": vendored_identities() if vendored is None else vendored,
                     "builder": digest_file(__file__), "helpers": digest_file(HERE / "build_cache.py")})


def stage_input_ids(root, spec, vendored):
    worker = {"recipe": spec, "installed_packages": digest_file(root / "var/lib/dpkg/status")}
    base = identity({"worker": worker, "sources": {name: vendored[name] for name in
                     ("wolfssl", "bionic_translation", "libopensles-standalone")}})
    art = identity({"base": base, "art": vendored["art_standalone"], "doctor": vendored["atl-doctor"]})
    return base, art


def include_vendored(relative):
    return not any(part in {".git", "__pycache__", ".pytest_cache"} for part in relative.parts)


def vendored_sources():
    sources = []
    for name, sentinel in VENDORED.items():
        src = STARTER.parent / name
        cp = configparser.ConfigParser(interpolation=None)
        cp.read(STARTER / "native/subprojects" / f"{name}.wrap", encoding="utf-8")
        pin = cp["wrap-git"]["revision"]
        marker = src / ".pinned-revision"
        if not (src / sentinel).is_file() or not marker.is_file() or marker.read_text().strip() != pin:
            raise RuntimeError(f"Missing or mismatched apps/{name} snapshot ({pin}); use the complete Diamond source distribution")
        sources.append(src)
    return sources


def check_tool_jars():
    native = STARTER / "native"
    for line in (native / "tool-jars.txt").read_text().splitlines():
        if line and not line.startswith("#"):
            name, _, expected = line.split()
            path = native / "jars" / name
            if not path.is_file() or digest_file(path) != expected:
                raise RuntimeError(f"Missing or corrupt vendored build JAR: {path}")


def bootstrap_spec(packages, keyring, refresh):
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", refresh):
        raise ValueError("DIAMOND_RUNTIME_REFRESH must be a short ASCII label")
    return {"recipe": 1, "arch": "armhf", "suite": "trixie", "variant": "buildd",
            "mirrors": MIRRORS, "keyring_sha256": digest_file(keyring), "packages": sorted(set(packages)),
            "refresh": refresh, "worker_machine": platform.machine()}


def toolchain_paths(work, spec):
    name = "armhf-" + identity(spec)
    return work / "toolchains" / name, work / "builds" / "current"


def prepare_workspace(workspace, spec, source):
    """Under .build.lock, resume only the exact source and compiler inputs."""
    inputs = identity({"toolchain": spec, "source": source})
    marker = workspace / ".diamond-build-inputs"
    if workspace.is_symlink() or marker.is_symlink():
        raise RuntimeError(f"Unexpected Android workspace link: {workspace}")
    if marker.is_file() and marker.read_text().strip() == inputs:
        return
    # Includes generated sources, configured Ninja rules and any incomplete
    # install. Never overlay them on another revision's source tree.
    if workspace.exists():
        shutil.rmtree(workspace)
    workspace.mkdir(parents=True)
    write_marker(marker, inputs + "\n")


def native_packages():
    # The target's runtime closure is resolved separately when staging.
    # A new runtime-only package must not invalidate a working compiler/JDK.
    return package_list(STARTER / "native/packages-debian.txt") + [
        "ca-certificates", "passwd", "util-linux", "ccache"]


def reusable_spec(work, requested):
    """Accept a previously provisioned superset under the same bootstrap policy."""
    directory = work / "toolchains"
    if (directory / ("armhf-" + identity(requested))).exists():
        return requested
    # Older builds also asked mmdebstrap to install all runtime packages.
    # Keep the actual guest's key for compiled stages and source workspaces.
    for root in sorted(directory.glob("armhf-*")):
        receipt = root / ".diamond-bootstrap.json"
        status = root / "var/lib/dpkg/status"
        if root.is_symlink() or receipt.is_symlink() or not receipt.is_file() or not status.is_file():
            continue
        try:
            spec = json.loads(receipt.read_text())
            if (not isinstance(spec, dict) or root.name != "armhf-" + identity(spec)
                    or not isinstance(spec.get("packages"), list)
                    or dict(spec, packages=requested["packages"]) != requested):
                continue
            installed = set()
            for stanza in status.read_text().split("\n\n"):
                fields = dict(line.split(": ", 1) for line in stanza.splitlines()
                              if line.startswith(("Package: ", "Architecture: ", "Status: ")))
                if fields.get("Architecture") in (requested["arch"], "all") and fields.get("Status") == "install ok installed":
                    installed.add(fields.get("Package"))
            if set(requested["packages"]) <= installed:
                return spec
        except (OSError, ValueError):
            continue
    return requested


def bootstrap_chroot(root, spec, keyring, archives, sudo):
    receipt = root / ".diamond-bootstrap.json"
    if root.exists():
        if receipt.is_symlink() or not receipt.is_file() or json.loads(receipt.read_text()) != spec:
            raise RuntimeError(f"Unrecognized Android toolchain preserved: {root}")
        print(f"Reusing Debian ARMhf toolchain: {root}", flush=True)
        return
    root.parent.mkdir(parents=True, exist_ok=True)
    # The enclosing Android build lock also serializes compiler setup.
    # Reclaim a partial install left by a killed worker on its next attempt.
    temporary = root.parent / ".bootstrap-pending"
    if temporary.is_symlink():
        raise RuntimeError(f"Unexpected bootstrap link: {temporary}")
    if temporary.exists():
        run([*sudo, "rm", "-rf", "--one-file-system", "--", temporary])
    temporary.mkdir(mode=0o700)
    # Cache .debs by the Debian archive's own filename. mmdebstrap still resolves
    # and authenticates against its signed index; the cache supplies bytes only.
    # Copy rather than bind so APT cleanup cannot delete the shared originals.
    pool = shlex.quote(str(archives))
    setup = ('mkdir -p "$1/var/cache/apt/archives"; for f in ' + pool +
             '/*.deb; do [ -f "$f" ] || continue; cp --reflink=auto -- "$f" "$1/var/cache/apt/archives/"; done')
    collect = ('for f in "$1"/var/cache/apt/archives/*.deb; do [ -f "$f" ] || continue; '
               'dst=' + pool + '/"${f##*/}"; [ ! -e "$dst" ] || continue; '
               'cp --reflink=auto -- "$f" "$dst.pending"; chmod 0644 "$dst.pending"; mv -f -- "$dst.pending" "$dst"; done')
    try:
        # Allow _apt to traverse to archives/partial without allowing a
        # listing or writes to this directory.
        temporary.chmod(0o711)
        with lock(archives.parent / ".download.lock"):
            archives.mkdir(parents=True, exist_ok=True)
            if not shutil.which("mmdebstrap"):
                raise RuntimeError("Install mmdebstrap and qemu-user-static/binfmt-support on the Linux worker")
            print(f"Provisioning Debian ARMhf toolchain: {root}", flush=True)
            # The checkout can be beneath a private home/runner directory,
            # even when the temporary APT download directory is traversable.
            # Give APT a readable, verified copy of only the public keyring.
            with tempfile.TemporaryDirectory(prefix="diamond-debian-key-", dir="/tmp") as key_dir:
                sandbox_keyring = Path(key_dir) / "debian-archive-keyring.gpg"
                shutil.copyfile(keyring, sandbox_keyring)
                if digest_file(sandbox_keyring) != spec["keyring_sha256"]:
                    raise RuntimeError("The Debian bootstrap keyring changed")
                sandbox_keyring.chmod(0o644)
                Path(key_dir).chmod(0o711)
                # A killed bootstrap must not leave proc, sys or dev mounts
                # attached to the VM's filesystem.
                run([*sudo, "unshare", "--mount", "--propagation", "private",
                     "mmdebstrap", "--mode=root", "--architectures=armhf",
                     "--variant=" + spec["variant"], "--include=" + ",".join(spec["packages"]),
                     "--skip=essential/unlink", "--setup-hook=set -eu; " + setup,
                     # Save downloaded archives before emulated package installation.
                     # An interrupted install can still reuse its downloads.
                     "--extract-hook=set -eu; " + collect,
                     "--customize-hook=set -eu; " + collect, "--keyring=" + str(sandbox_keyring),
                     spec["suite"], temporary, *spec["mirrors"]])
        run([*sudo, "chmod", "0755", temporary])
        run([*sudo, "install", "-d", "-m", "0755", temporary / "build", temporary / "diamond-cache"])
        # Install a root-owned receipt so normal builds cannot accidentally
        # mutate the completed environment; publish only after success.
        with tempfile.NamedTemporaryFile(mode="w", dir=root.parent) as marker:
            json.dump(spec, marker, sort_keys=True)
            marker.flush()
            run([*sudo, "install", "-m", "0644", marker.name, temporary / receipt.name])
        temporary.rename(root)
    finally:
        if temporary.exists():
            run([*sudo, "rm", "-rf", "--one-file-system", "--", temporary])


def validate_prefix(prefix):
    dex = prefix / "lib/java/dex"
    boot = dex / "art/oat/arm"
    atl = dex / "android_translation_layer/oat/arm"
    images = [boot / ("boot" if i == 0 else f"boot-{name}-hostdex")
              for i, name in enumerate(BOOT_JARS)]
    oat_files = {image.with_suffix(".oat") for image in images}
    oat_files.update(atl / name for name in ("api-impl.odex", "ghax.odex"))
    for path in oat_files | {p.with_suffix(".vdex") for p in oat_files} | {p.with_suffix(".art") for p in images}:
        if path.is_symlink() or not path.is_file() or not path.stat().st_size:
            raise RuntimeError(f"Missing Android runtime image: {path}")
    for name in ("bin/android-translation-layer", "bin/dalvikvm", "bin/dex2oat",
                 "lib/art/libart.so", "lib/art/libart-compiler.so",
                 "lib/java/dex/android_translation_layer/natives/libtranslation_layer_main.so",
                 "bin/apk-starter", "share/apk-starter/aurora.apk"):
        if not (prefix / name).is_file():
            raise RuntimeError("Missing built Android component: " + name)
    for path in prefix.rglob("*"):
        if path.is_symlink() or not path.is_file():
            continue
        with path.open("rb") as fp:
            header = fp.read(52)
        # ART writes EABI5 containers without a C floating-point ABI.
        # Only the generated verification files use this format.
        if path in oat_files:
            if (len(header) != 52 or header[:6] != b"\x7fELF\x01\x01"
                    or struct.unpack_from("<HH", header, 16) != (3, 40)
                    or struct.unpack_from("<I", header, 36)[0] != 0x05000000):
                raise RuntimeError(f"Invalid ARM ART container: {path}")
            continue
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


def align_runtime_dex(prefix):
    """Allow ART to map the framework's DEX directly from the read-only image."""
    dex = prefix / "lib/java/dex"
    classes = re.compile(r"classes(?:[2-9]|[1-9][0-9]+)?\.dex")

    def order(item):
        # Preserve manifest-first JARs and keep executable bytes inside the
        # launcher's read-ahead window, ahead of large ICU resource tables.
        if item.filename in ("META-INF/", "META-INF/MANIFEST.MF"):
            return 0
        return 1 if classes.fullmatch(item.filename) else 2

    jars = sorted((dex / "art").glob("*-hostdex.jar"))
    jars.extend(dex / "android_translation_layer" / name for name in ("api-impl.jar", "ghax.jar"))
    for jar in jars:
        # Keep install-time caches untouched, even if an installer used hard links.
        if jar.is_symlink() or not jar.is_file():
            raise RuntimeError(f"Missing Android runtime JAR: {jar}")
        with tempfile.TemporaryDirectory(dir=jar.parent) as work:
            dest = Path(work) / jar.name
            with zipfile.ZipFile(jar) as src, dest.open("w+b") as out, zipfile.ZipFile(out, "w") as archive:
                archive.comment = src.comment
                for item in sorted(src.infolist(), key=order):
                    entry = copy.copy(item)
                    if classes.fullmatch(entry.filename):
                        entry.compress_type = zipfile.ZIP_STORED
                        # The local header, including any extra fields, precedes
                        # the data. Use Android's alignment field (id, size, alignment).
                        start = out.tell() + len(entry.FileHeader())
                        if start % 4:
                            padding = -(start + 6) % 4
                            entry.extra += struct.pack("<HHH", 0xd935, 2 + padding, 4) + bytes(padding)
                    archive.writestr(entry, src.read(item))
            shutil.copymode(jar, dest)
            os.replace(dest, jar)


def compile_runtime(work, jobs):
    if platform.system() != "Linux":
        raise RuntimeError("Android builds must run inside the Linux worker")
    source_hashes = vendored_identities()
    source_key = source_id(source_hashes)
    sudo = [] if os.geteuid() == 0 else ["sudo", "-n"]
    keyring, _ = authenticated_debian().archive_keyring()
    requested = bootstrap_spec(native_packages(), keyring, os.environ.get("DIAMOND_RUNTIME_REFRESH", "default"))
    spec = reusable_spec(work, requested)
    root, workspace = toolchain_paths(work, spec)
    prepare_workspace(workspace, spec, source_key)
    print(f"Android source workspace {source_key[:12]}: " +
          ("resuming" if (workspace / "src").is_dir() else "new source inputs"), flush=True)
    prefix = workspace / "output/opt/diamond-apk"
    marker = workspace / ".diamond-build-complete"
    if marker.is_file() and marker.read_text().strip() == source_key:
        validate_prefix(prefix)
        print(f"Reusing verified ARMhf Android runtime: {prefix}", flush=True)
        return prefix

    pool = Path(os.environ["DIAMOND_SHARED_BUILD_CACHE"]) if os.environ.get("DIAMOND_SHARED_BUILD_CACHE") else work
    bootstrap_chroot(root, spec, keyring, pool / "apt/debian-trixie-armhf/archives", sudo)
    base_key, art_key = stage_input_ids(root, spec, source_hashes)
    uid, gid = (os.getuid(), os.getgid()) if os.getuid() else (1000, 1000)
    source = workspace / "src"
    workspace.mkdir(parents=True, exist_ok=True)
    cache = work / "cache"
    for directory in (workspace, workspace / "tmp", cache, cache / "ccache", cache / "stages"):
        run([*sudo, "install", "-d", "-m", "0755", "-o", str(uid), "-g", str(gid), directory])
    if not source.is_dir():
        with tempfile.TemporaryDirectory(prefix=".source-", dir=workspace) as tmp:
            temp = Path(tmp) / "src"
            temp.mkdir()
            run(["rsync", "-a", "--exclude=.git", "--exclude=__pycache__", "--exclude=.pytest_cache",
                 "--exclude=packagecache", "--exclude=build",
                 "--include=/native/subprojects/*.wrap", "--include=/native/subprojects/packagefiles/***",
                 "--exclude=/native/subprojects/*", str(STARTER) + "/", str(temp) + "/"])
            for src in vendored_sources():
                dest = temp / "native/subprojects" / src.name
                dest.mkdir()
                run(["rsync", "-a", "--exclude=.git", "--exclude=__pycache__", "--exclude=.pytest_cache",
                     str(src) + "/", str(dest) + "/"])
            if os.getuid() == 0:
                run(["chown", "-R", f"{uid}:{gid}", temp])
            temp.rename(source)
    # The compiler runs unprivileged, with a reusable read-only guest and
    # source-specific writable /build. A private mount namespace dies on exit.
    run([*sudo, "unshare", "--mount", "--propagation", "private", "/bin/sh", "-c",
         BUILD_COMMAND, "diamond-android-build", root, workspace, cache, f"{uid}:{gid}", str(jobs), base_key, art_key])
    align_runtime_dex(prefix)
    run([*sudo, "unshare", "--mount", "--net", "--propagation", "private", "/bin/sh", "-c",
         PREPARE_ART, "diamond-android-images", root, workspace, cache, f"{uid}:{gid}", str(min(jobs, 8)),
         *(f"--dex-file={PREFIX}/lib/java/dex/art/{name}-hostdex.jar" for name in BOOT_JARS)])
    validate_prefix(prefix)
    write_marker(marker, source_key + "\n")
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
        debian.copy_extracted_packages(archives, records, work / "deb-runtime-overlay", stage)
        debian.normalize_links(stage, remove_dangling=True)
        for name in ("usr/bin", "usr/sbin", "usr/lib", "usr/share/gtk-4.0",
                     "usr/share/glib-2.0", "usr/share/gir-1.0", "usr/share/icons", "usr/share/tcltk",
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
        if sum((output / "usr/bin" / name).is_file() for name in ("box86", "box64")) != 1:
            raise RuntimeError("Apps image requires exactly one Box86 or Box64 binary")
        for app in ("box86", "virtua"):
            launcher = destination / f"bin/diamond-{app}"
            shutil.copyfile(HERE / f"{app}-launcher.py", launcher)
            launcher.chmod(0o755)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--jobs", type=int, default=int(os.environ.get("DIAMOND_JOBS") or min(128, os.cpu_count() or 1)))
    parser.add_argument("--stage-dependencies", action="store_true")
    args = parser.parse_args()
    build(args.work, args.output, args.jobs, args.stage_dependencies)
