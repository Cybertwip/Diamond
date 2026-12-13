#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Build the Alcatel ARMhf or mixed ARM64/ARMhf application runtime on the shared Linux worker.

Debian release signatures authenticate application packages; their complete
version/hash receipt is retained. Project executables are compiled from source.
The target root contains neither a cross SDK nor J36 board-specific services.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import fcntl
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import xml.etree.ElementTree as ET

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.append(str(HERE.parent / "common"))
import debian_cache
import box_runtime
TRIPLET = "arm-linux-gnueabihf"
TARGET = "armv7-unknown-linux-gnueabihf"
ARCHIVE_KEYRING_SHA256 = "506b815cbb32d9b6066b4a2aa524071e071761e7e7f68c3ac74f3061ba852017"
RUNTIME_PACKAGES = (
    "dash", "ffmpeg", "xvfb", "x11-xkb-utils", "libgl1-mesa-dri",
    "libegl-mesa0", "libegl1", "libgbm1", "libgles2", "libglu1-mesa", "libglut3.12", "libxtst6", "libxdamage1", "libxkbcommon-x11-0",
    "libnss3", "python3", "python3-tk", "python3-dbus", "python3-gi",
    "modemmanager", "libqmi-utils", "dbus-daemon", "dbus-bin", "polkitd", "udev", "wpasupplicant", "iw", "iproute2", "wireless-regdb",
    "dhcpcd-base", "qrtr-tools", "rmtfs", "alsa-utils", "alsa-ucm-conf", "chrony", "jitterentropy-rngd", "ca-certificates",
    "fonts-dejavu-core", "fontconfig", "libsdl2-2.0-0", "libmpg123-0t64", "libfreetype6",
) + tuple(dict.fromkeys(word for line in (HERE.parent / "common/android-runtime-packages.txt").read_text().splitlines()
                        for word in line.partition("#")[0].split() if word))
SDK_PACKAGES = (
    "libc6-dev", "linux-libc-dev", "libx11-dev", "libxtst-dev", "libxdamage-dev",
    "libvulkan-dev", "libavcodec-dev", "libavformat-dev", "libavutil-dev",
    "libswscale-dev", "libswresample-dev", "libasound2-dev", "libudev-dev",
    "libopus-dev", "libssl-dev", "libsodium-dev", "libdbus-1-dev", "libxkbcommon-dev",
    "libwayland-dev", "libstdc++-14-dev", "libgbm-dev", "libegl-dev", "libgles-dev", "libdrm-dev",
    "libsdl2-dev", "libmpg123-dev", "libfreetype-dev",
)
REQUIRED_ELF = (
    "usr/bin/Xvfb", "usr/bin/ffplay", "usr/bin/diamond-music", "usr/bin/diamond-video",
    "usr/bin/openxcloud", "usr/bin/7zz", "usr/bin/diamond-app-input", "usr/bin/python3.13",
    "usr/bin/dbus-daemon", "usr/bin/dbus-uuidgen", "usr/bin/dbus-send", "usr/lib/polkit-1/polkitd",
    "usr/lib/systemd/systemd-udevd", "usr/bin/udevadm",
    "usr/bin/amixer", "usr/sbin/ModemManager", "usr/bin/mmcli", "usr/bin/qmicli",
    "usr/sbin/wpa_supplicant", "usr/sbin/wpa_cli", "usr/sbin/iw", "usr/sbin/ip",
    "usr/sbin/dhcpcd", "usr/sbin/chronyd", "usr/sbin/jitterentropy-rngd", "usr/bin/qrtr-lookup", "usr/bin/rmtfs",
    "usr/bin/diamond-gpu-render", "usr/bin/diamond-usb-debug",
)
GPU_FIRMWARE_FILES = ("a300_pfp.fw", "a300_pm4.fw")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def run(command, *, env=None, cwd=None, capture=False):
    print("+", " ".join(str(x) for x in command), flush=True)
    return subprocess.run([str(x) for x in command], env=env, cwd=cwd, check=True,
                          text=True, stdout=subprocess.PIPE if capture else None).stdout


def _tool(name):
    path = shutil.which(name)
    if not path:
        raise RuntimeError(f"Application build requires host tool {name}; install it in the Linux build worker")
    return path


def archive_keyring():
    # Ubuntu 24.04's keyring package can predate Debian 13's release keys.
    # Keep this public trust anchor scoped to our APT sources, not the host.
    keyring = HERE / "keys/debian-archive-keyring.gpg"
    if not keyring.is_file() or keyring.is_symlink() or sha256(keyring) != ARCHIVE_KEYRING_SHA256:
        raise RuntimeError("The bundled public Debian archive keyring is missing or changed")
    receipt = json.loads((HERE / "keys/debian-archive-keyring.json").read_text())
    if receipt.get("keyring_sha256") != ARCHIVE_KEYRING_SHA256:
        raise RuntimeError("The bundled public Debian keyring provenance does not match its bytes")
    return keyring, receipt


def apt_download(work: Path, packages, *, refresh=None, components=("main",), arch="armhf"):
    """Resolve a target closure without using host installed packages."""
    if arch not in ("armhf", "arm64"):
        raise ValueError("Unsupported Debian runtime architecture")
    work = Path(work).resolve()
    shared = os.environ.get("DIAMOND_SHARED_BUILD_CACHE")
    archives = (Path(shared) / f"apt/debian-trixie-{arch}/archives") if shared else work / "archives"
    archives = archives.resolve()
    (archives / "partial").mkdir(parents=True, exist_ok=True)
    with (archives.parent / ".download.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        keyring, _ = archive_keyring()
        if components not in (("main",), ("main", "non-free-firmware")):
            raise ValueError("Unsupported authenticated Debian component set")
        packages = tuple(packages)
        sources = [f"https://deb.debian.org/{repo} {suite} {' '.join(components)}"
                   for repo, suite in (("debian", "trixie"), ("debian-security", "trixie-security"))]
        def fetch():
            paths, records = _apt_download(work, archives, packages, refresh=refresh is not False,
                                           keyring=keyring, sources=sources, arch=arch)
            return zip(paths, records, strict=True)
        resolved = debian_cache.resolve(work, archives, arch=arch, packages=packages,
                                        sources=sources, keyring_sha256=ARCHIVE_KEYRING_SHA256,
                                        fetch=fetch, force=refresh is True)
        return [p for p, _ in resolved], [record for _, record in resolved]


def _apt_download(work, archive_dir, packages, *, refresh, keyring, sources, arch="armhf"):
    for name in ("lists/partial", "cache", "log"):
        (work / name).mkdir(parents=True, exist_ok=True)
    source_file = work / "sources.list"
    source_file.write_text("".join(f"deb [arch={arch} signed-by={keyring}] {repo}\n" for repo in sources))
    (work / "status").write_text("")
    # Do not permit a host apt.conf to change roots, architectures, or trust.
    options = ["-o", f"APT::Architecture={arch}", "-o", f"APT::Architectures={arch}",
               "-o", f"Dir::Etc::sourcelist={source_file}", "-o", "Dir::Etc::sourceparts=-",
               "-o", f"Dir::State::lists={work / 'lists'}", "-o", f"Dir::State::status={work / 'status'}",
               "-o", f"Dir::Cache={work / 'cache'}",
               "-o", f"Dir::Cache::pkgcache={work / 'cache/pkgcache.bin'}",
               "-o", f"Dir::Cache::srcpkgcache={work / 'cache/srcpkgcache.bin'}",
               "-o", f"Dir::Cache::archives={archive_dir}", "-o", f"Dir::Log={work / 'log'}",
               "-o", "Debug::NoLocking=true", "-o", "Acquire::Languages=none",
               "-o", "APT::Get::AllowUnauthenticated=false", "-o", "Acquire::AllowInsecureRepositories=false"]
    apt = "/usr/bin/apt-get" if Path("/usr/bin/apt-get").is_file() else _tool("apt-get")
    if refresh:
        run([apt, *options, "update"])
    plan = run([apt, *options, "--simulate", "--no-install-recommends", "-y", "install", *packages], capture=True)
    selected = [(name.split(":", 1)[0], version) for name, version in
                re.findall(r"^Inst ([^ ]+) \(([^ ]+) ", plan, re.M)]
    if not selected:
        raise RuntimeError("APT provided no exact target package resolution")
    index = run(["apt-cache", *options, "show", *[f"{name}={version}" for name, version in selected]], capture=True)
    authenticated = {}
    for stanza in index.split("\n\n"):
        values = dict(line.split(": ", 1) for line in stanza.splitlines()
                      if line.startswith(("Package: ", "Version: ", "Architecture: ", "SHA256: ")))
        if values.get("Architecture") in (arch, "all") and re.fullmatch(r"[0-9a-f]{64}", values.get("SHA256", "")):
            authenticated[(values["Package"], values["Version"])] = values["SHA256"]
    if any(key not in authenticated for key in selected):
        raise RuntimeError("A selected application package has no hash in the authenticated Debian index")
    run([apt, *options, "--download-only", "--no-install-recommends", "-y", "install", *packages])
    names = {name for name, _ in selected}
    archives = sorted(path for path in archive_dir.glob("*.deb") if path.name.partition("_")[0] in names)
    if not archives:
        raise RuntimeError("APT did not provide an authenticated target package closure")
    records = []
    accepted = []
    seen = set()
    for archive in archives:
        fields = subprocess.check_output(["dpkg-deb", "-f", str(archive), "Package", "Version", "Architecture"], text=True)
        values = dict(line.split(": ", 1) for line in fields.splitlines())
        key = (values["Package"], values["Version"])
        if key not in selected or key in seen:
            continue
        if values["Architecture"] not in (arch, "all"):
            raise RuntimeError(f"Foreign architecture in application package set: {archive.name}")
        actual_hash = sha256(archive)
        if actual_hash != authenticated[key]:
            raise RuntimeError(f"Cached package does not match its authenticated Debian index: {archive.name}")
        seen.add(key)
        accepted.append(archive)
        records.append({"package": values["Package"], "version": values["Version"],
                        "architecture": values["Architecture"], "sha256": actual_hash, "file": archive.name})
    if seen != set(selected):
        raise RuntimeError("Some resolved application packages were not present in the authenticated archive cache")
    return accepted, records


def extract_packages(archives, destination: Path):
    destination.mkdir(parents=True, exist_ok=True)
    for name in ("usr/bin", "usr/sbin", "usr/lib"):
        (destination / name).mkdir(parents=True, exist_ok=True)
    for name, target in (("bin", "usr/bin"), ("sbin", "usr/sbin"), ("lib", "usr/lib")):
        (destination / name).symlink_to(target)
    for archive in archives:
        run(["dpkg-deb", "-x", archive, destination])


def copy_extracted_packages(archives, records, cache: Path, destination: Path):
    """Reuse the raw package tree behind an authenticated, ordered APT receipt."""
    if [archive.name for archive in archives] != [record["file"] for record in records]:
        raise ValueError("Package archives do not match the verified extraction receipt")
    key = hashlib.sha256(json.dumps([1, records], sort_keys=True).encode()).hexdigest()
    cache.mkdir(parents=True, exist_ok=True)
    with (cache / ".extract.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        entry = cache / key
        if not entry.exists():
            with tempfile.TemporaryDirectory(prefix=".unpack-", dir=cache) as tmp:
                bundle = Path(tmp) / "entry"
                extract_packages(archives, bundle / "root")
                (bundle / "receipt").write_text(key + "\n", encoding="ascii")
                bundle.rename(entry)
            print(f"Cached extracted Debian runtime packages: {key[:12]}", flush=True)
        elif ((entry / "receipt").is_file() and (entry / "root").is_dir()
              and (entry / "receipt").read_text(encoding="ascii").strip() == key):
            print(f"Reusing extracted Debian runtime packages: {key[:12]}", flush=True)
        else:
            # Do not consume or remove an ambiguous cache entry.
            extract_packages(archives, destination)
            return
        run(["cp", "-a", "--reflink=auto", str(entry / "root") + "/.", destination])


def normalize_links(root: Path, *, remove_dangling=False):
    """Make Debian absolute symlinks refer only to this private filesystem.

    A symlink cannot reach the host at build time or escape its chroot later.
    Distro postinst alternatives that were not configured are pruned only when
    optional; callers validate all required executable/dependency paths next.
    """
    root = root.resolve()
    links = sorted((p for p in root.rglob("*") if p.is_symlink()), key=lambda p: len(p.parts))
    for path in links:
        target = os.readlink(path)
        if target.startswith("/"):
            new = os.path.relpath(root / target.lstrip("/"), path.parent)
            path.unlink()
            path.symlink_to(new)
    for path in links:
        if not path.is_symlink():
            continue
        try:
            resolved = path.resolve(strict=True)
        except (FileNotFoundError, RuntimeError):
            if remove_dangling:
                path.unlink()
                continue
            raise ValueError(f"Dangling application runtime symlink: {path.relative_to(root)}")
        if root != resolved and root not in resolved.parents:
            raise ValueError(f"Application runtime symlink escapes its root: {path.relative_to(root)}")


def _remove(path):
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.is_dir():
        shutil.rmtree(path)


def prepare_certificate_bundle(root: Path):
    """Retain every certificate while keeping boot-verified paths ASCII.

    Debian includes a CA whose descriptive filename has accented characters.
    The boot manifest deliberately accepts printable ASCII paths only, so use
    that certificate's content hash as its filename and adjust references.
    Certificate bytes, enabled/disabled configuration and bundle membership
    are not changed by this filename conversion.
    """
    directory = root / "usr/share/ca-certificates"
    certificates = sorted(directory.rglob("*.crt"))
    if not certificates:
        raise RuntimeError("CA package has no trust certificates")
    previous = root / "opt/diamond/certificate-paths.json"
    aliases = json.loads(previous.read_text()) if previous.is_file() else []
    for certificate in certificates:
        if all(32 <= ord(c) <= 126 for c in certificate.relative_to(root).as_posix()):
            continue
        original = certificate.relative_to(directory).as_posix()
        digest = sha256(certificate)
        replacement = certificate.with_name("diamond-ca-" + digest + ".crt")
        if replacement.exists() or replacement.is_symlink():
            raise RuntimeError("CA certificate ASCII filename collides with an existing path")
        references = [link for link in root.rglob("*")
                      if link.is_symlink() and link.resolve() == certificate.resolve()]
        certificate.rename(replacement)
        for link in references:
            link.unlink()
            link.symlink_to(os.path.relpath(replacement, link.parent))
        config = root / "etc/ca-certificates.conf"
        renamed = replacement.relative_to(directory).as_posix()
        if config.is_file():
            lines = config.read_text().splitlines(keepends=True)
            config.write_text("".join(line.replace(original, renamed) if line.rstrip("\n") in
                                       (original, "!" + original) else line for line in lines))
        aliases.append({"original": original, "bundled": renamed, "sha256": digest})
    originals = {entry["bundled"]: entry["original"] for entry in aliases}
    certificates = sorted(directory.rglob("*.crt"), key=lambda p:
                          originals.get(p.relative_to(directory).as_posix(), p.relative_to(directory).as_posix()))
    (root / "etc/ssl/certs/ca-certificates.crt").write_bytes(b"\n".join(p.read_bytes() for p in certificates))
    previous.write_text(json.dumps(aliases, indent=2) + "\n")


def configure_supervised_system_bus(root: Path):
    """Match Debian's policy configuration to our explicit service manager.

    The image is nosuid and contains no setuid programs. Retaining Debian's
    helper-based activation advertised a launch mechanism that could never
    work. PolicyKit, supplicant and ModemManager are supervised separately;
    their packaged name-ownership/authorization policies remain unchanged.
    """
    path = root / "usr/share/dbus-1/system.conf"
    if not path.is_file() or path.is_symlink():
        raise RuntimeError("Packaged D-Bus system policy is missing")
    config = ET.fromstring(path.read_text())
    if config.tag != "busconfig" or [node.text for node in config.findall("user")] != ["messagebus"]:
        raise RuntimeError("Unexpected packaged system bus identity")
    if [node.text for node in config.findall("auth")] != ["EXTERNAL"]:
        raise RuntimeError("Unexpected packaged system bus authentication")
    if [node.text for node in config.findall("listen")] != ["unix:path=/run/dbus/system_bus_socket"]:
        raise RuntimeError("Unexpected packaged system bus listener")
    for node in list(config):
        if node.tag in ("standard_system_servicedirs", "servicehelper"):
            config.remove(node)
    if config.findall("servicedir") or config.findall("standard_session_servicedirs"):
        raise RuntimeError("Unexpected system-service activation directory")
    path.write_text('<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN"\n'
                    ' "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">\n'
                    + ET.tostring(config, encoding="unicode") + "\n")


def prepare_runtime(root: Path, records):
    normalize_links(root, remove_dangling=True)
    # Copyright notices remain available even when optional documentation goes.
    licenses = root / "opt/diamond/licenses/debian"
    licenses.mkdir(parents=True, exist_ok=True)
    for path in (root / "usr/share/doc").glob("*/copyright"):
        if path.is_file():
            shutil.copyfile(path, licenses / (path.parent.name + ".copyright"))
    for name in ("usr/share/doc", "usr/share/man", "usr/share/info", "usr/share/lintian",
                 "usr/share/bug", "usr/share/doc-base", "var/cache", "var/lib/apt",
                 "usr/include", "usr/share/pkgconfig", "usr/share/aclocal"):
        _remove(root / name)
    locales = root / "usr/share/locale"
    if locales.exists():
        for path in locales.iterdir():
            if path.name not in ("C", "C.UTF-8", "locale.alias"):
                _remove(path)
    for path in root.rglob("*"):
        if path.is_file() and not path.is_symlink():
            mode = path.stat().st_mode
            if mode & (stat.S_ISUID | stat.S_ISGID):
                path.chmod(stat.S_IMODE(mode) & ~(stat.S_ISUID | stat.S_ISGID))
            if path.suffix in (".a", ".la"):
                path.unlink()
    for name in ("tmp", "dev", "proc", "sys", "run", "home/diamond-app", "home/diamond",
                 "storage/Device", "etc/ssl/certs", "etc/dbus-1/system.d", "var/lib/dbus",
                 "opt/diamond/libexec"):
        (root / name).mkdir(parents=True, exist_ok=True)
    (root / "tmp").chmod(0o1777)
    for name in ("etc/resolv.conf", "etc/machine-id"):
        _remove(root / name)
        (root / name).write_text("")
    machine = root / "var/lib/dbus/machine-id"
    _remove(machine)
    machine.symlink_to("../../../etc/machine-id")
    (root / "etc/passwd").write_text("root:x:0:0:root:/root:/bin/sh\nmessagebus:x:102:102:D-Bus:/nonexistent:/usr/sbin/nologin\npolkitd:x:103:103:PolicyKit:/nonexistent:/usr/sbin/nologin\ndiamond:x:1000:1000:Diamond native apps:/home/diamond:/usr/sbin/nologin\ndiamond-app:x:65534:65534:Diamond apps:/home/diamond-app:/usr/sbin/nologin\n")
    (root / "etc/group").write_text("root:x:0:\nmessagebus:x:102:\npolkitd:x:103:\ndiamond:x:1000:\ndiamond-app:x:65534:\n")
    # No package postinst/tmpfiles runs in this private image. Policy rules
    # contain no secrets; make them readable by the explicitly supervised
    # polkitd account, independent of a Debian build host's numeric group.
    for name in ("etc/polkit-1/rules.d", "usr/share/polkit-1/rules.d"):
        directory = root / name
        directory.mkdir(parents=True, exist_ok=True)
        directory.chmod(0o755)
        for rule in directory.glob("*.rules"):
            if rule.is_file() and not rule.is_symlink():
                rule.chmod(0o644)
    (root / "etc/nsswitch.conf").write_text("passwd: files\ngroup: files\nshadow: files\nhosts: files dns\nnetworks: files\n")
    (root / "etc/hosts").write_text("127.0.0.1 localhost\n::1 localhost\n")
    prepare_certificate_bundle(root)
    (root / "opt/diamond/licenses/openxcloud").mkdir(parents=True, exist_ok=True)
    shutil.copyfile(REPO / "apps/openxcloud/LICENSE", root / "opt/diamond/licenses/openxcloud/LICENSE")
    shutil.copyfile(REPO / "apps/openxcloud/Cargo.lock", root / "opt/diamond/licenses/openxcloud/Cargo.lock")
    applications = HERE / "applications"
    for path in applications.glob("*.py"):
        shutil.copyfile(path, root / "opt/diamond/libexec" / path.name)
    for path in applications.glob("*.sh"):
        shutil.copyfile(path, root / "opt/diamond/libexec" / path.name)
        (root / "opt/diamond/libexec" / path.name).chmod(0o755)
    for library, folder in (("libblas.so.3", "blas"), ("liblapack.so.3", "lapack")):
        candidate = root / "usr/lib" / TRIPLET / folder / library
        link = root / "usr/lib" / TRIPLET / library
        if candidate.is_file() and not link.exists():
            link.symlink_to(folder + "/" + library)
    shell = root / "usr/bin/sh"
    if not shell.exists():
        shell.symlink_to("dash")
    for path in applications.glob("*.conf"):
        shutil.copyfile(path, root / "etc/dbus-1/system.d" / path.name)
    configure_supervised_system_bus(root)
    (root / "opt/diamond/debian-packages.json").write_text(json.dumps(records, indent=2) + "\n")
    normalize_links(root, remove_dangling=True)


def require_arm_elf(path: Path, *, static=False):
    with path.open("rb") as stream:
        header = stream.read(52)
    if len(header) != 52 or header[:6] != b"\x7fELF\x01\x01" or int.from_bytes(header[18:20], "little") != 40:
        raise ValueError(f"Required application executable is not ARM32 little-endian ELF: {path}")
    if static:
        program = subprocess.check_output(["readelf", "-lW", str(path)], text=True)
        if "INTERP" in program:
            raise ValueError(f"Application supervisor must be statically linked: {path}")


def compile_helpers(sdk: Path, destination: Path, cross_compile: str, *, arm64=False, cpu="-mcpu=cortex-a53"):
    destination.mkdir(parents=True, exist_ok=True)
    common = [cross_compile + "gcc", "--sysroot=" + str(sdk), "-Os", "-std=c11",
              "-Wall", "-Wextra", "-Werror", "-fstack-protector-strong", "-D_FORTIFY_SOURCE=2",
              cpu, "-mfpu=neon-vfpv4", "-mfloat-abi=hard"]
    supervisor = destination / "diamond-app-supervisor"
    helper = destination / "diamond-app-input"
    run([*common, *(["-DDIAMOND_BOX64"] if arm64 else []), "-static", HERE / "runtime/app-supervisor.c", "-o", supervisor])
    run([*common, "-I" + str(sdk / "usr/include"), "-I" + str(sdk / "usr/include" / TRIPLET),
         HERE / "runtime/app-input.c", "-L" + str(sdk / "usr/lib" / TRIPLET),
         "-Wl,-rpath-link," + str(sdk / "usr/lib" / TRIPLET), "-lX11", "-lXtst", "-o", helper])
    for path in (supervisor, helper):
        run([cross_compile + "strip", "--strip-unneeded", path])
        require_arm_elf(path, static=path == supervisor)
    return supervisor, helper


def compile_usb_debug(sdk: Path, root: Path, cross_compile: str, *, arm64=False):
    """Compile the same Diamond USB Debug bridge against authenticated Debian ARMhf libsodium."""
    sources = HERE.parent / "j36-ultra/tools"
    output = root / "usr/bin/diamond-usb-debug"
    library = sdk / "usr/lib" / TRIPLET / "libsodium.a"
    if not library.is_file():
        raise RuntimeError("Authenticated Debian ARMhf libsodium archive is missing")
    run([cross_compile + "gcc", "-Os", "-Wall", "-Wextra", "-Werror", "-static",
         "-ffunction-sections", "-fdata-sections", "-Wl,--gc-sections",
         "-mcpu=cortex-a53", "-mfpu=neon-vfpv4", "-mfloat-abi=hard", "-DDIAMOND_DEBUG_PIXI7",
         *(["-DDIAMOND_BOX64"] if arm64 else []), sources / "usb-debug.c", library, "-o", output])
    run([cross_compile + "strip", "--strip-unneeded", output])
    require_arm_elf(output, static=True)
    notices = root / "opt/diamond/licenses/libsodium"
    notices.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(sdk / "usr/share/doc/libsodium-dev/copyright", notices / "copyright")
    return output


def compile_gpu_renderer(sdk: Path, destination: Path, cross_compile: str):
    """Build only the board's small GLES/KMS worker; Rust stays static."""
    destination.mkdir(parents=True, exist_ok=True)
    output = destination / "diamond-gpu-render"
    run([cross_compile + "gcc", "--sysroot=" + str(sdk), "-O2", "-std=c11",
         "-Wall", "-Wextra", "-Werror", "-fstack-protector-strong", "-D_FORTIFY_SOURCE=2",
         "-mcpu=cortex-a53", "-mfpu=neon-vfpv4", "-mfloat-abi=hard",
         "-I" + str(sdk / "usr/include/libdrm"), HERE / "runtime/gpu-render.c",
         "-L" + str(sdk / "usr/lib" / TRIPLET),
         "-Wl,-rpath-link," + str(sdk / "usr/lib" / TRIPLET),
         "-lEGL", "-lGLESv2", "-lgbm", "-ldrm", "-o", output])
    run([cross_compile + "strip", "--strip-unneeded", output])
    require_arm_elf(output)
    return output


def compile_media_players(sdk: Path, destination: Path, cross_compile: str, *, cpu="-mcpu=cortex-a53"):
    """Reuse the J36 decoders and adaptive controls, not its board services."""
    tools = HERE.parent / "j36-ultra/tools"
    include, libraries = sdk / "usr/include", sdk / "usr/lib" / TRIPLET
    common = [cross_compile + "gcc", "--sysroot=" + str(sdk), "-O2",
              "-Wall", "-Wextra", "-Werror", "-fstack-protector-strong", "-D_FORTIFY_SOURCE=2",
              cpu, "-mfpu=neon-vfpv4", "-mfloat-abi=hard",
              "-I" + str(include / "SDL2"), "-I" + str(include / TRIPLET), "-I" + str(include / "freetype2"),
              "-L" + str(libraries), "-Wl,-rpath-link," + str(libraries)]
    for source, name, deps in (
        ("music-player.c", "diamond-music", ["-lmpg123", "-lfreetype", "-lm"]),
        ("video-player.c", "diamond-video", ["-lavcodec", "-lavutil", "-lswscale"]),
    ):
        output = destination / name
        run([*common, tools / source, "-lSDL2", "-lavformat", *deps, "-o", output])
        run([cross_compile + "strip", "--strip-unneeded", output])
        require_arm_elf(output)


def prepare_gpu_firmware(root: Path, work: Path, *, include_wcnss=False):
    """Install the two upstream A300 CP files and optionally one WCNSS image.

    Never import a modem or another board's calibration/NV. The WCNSS image
    is separately recorded and is selected only by the 9006W boot profile.

    Resolution and archive hashes come from the authenticated Debian index.
    The large firmware package is not copied into the application image.
    """
    archives, records = apt_download(work / "apt-gpu-firmware", ("firmware-qcom-soc",),
                                    components=("main", "non-free-firmware"))
    # Keep just the selected firmware, license and receipts, never the full
    # extracted Qualcomm archive or files from a different board.
    def populate(root, source):
        extract_packages(archives, source)
        output = root / "usr/lib/firmware/qcom"
        output.mkdir(parents=True, exist_ok=True)
        files = {}
        for name in GPU_FIRMWARE_FILES:
            candidates = [source / prefix / "qcom" / name for prefix in ("usr/lib/firmware", "lib/firmware")]
            matching = [p for p in candidates if p.is_file()]
            if not matching or not 4 <= matching[0].stat().st_size <= 1024 * 1024:
                raise RuntimeError("Authenticated A300 GPU firmware is missing or invalid: " + name)
            if any(sha256(p) != sha256(matching[0]) for p in matching[1:]):
                raise RuntimeError("Conflicting A300 GPU firmware package paths")
            shutil.copyfile(matching[0], output / name)
            files[name] = {"sha256": sha256(output / name), "bytes": (output / name).stat().st_size}
        licenses = root / "opt/diamond/licenses/gpu-firmware"
        licenses.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / "usr/share/doc/firmware-qcom-soc/copyright", licenses / "copyright")
        if include_wcnss:
            # The kernel uses this redistributable monolithic image on APQ8016;
            # Linux also documents its compatibility with MSM8916. Do not
            # install the SBC's separate NV file, or its modem firmware.
            relative = Path("qcom/apq8016/wcnss.mbn")
            candidates = [source / prefix / relative for prefix in ("usr/lib/firmware", "lib/firmware")]
            matching = [p for p in candidates if p.is_file() and not p.is_symlink()]
            if not matching or not 64 <= matching[0].stat().st_size <= 8 * 1024 * 1024:
                raise RuntimeError("Authenticated APQ8016 WCNSS firmware is missing or invalid")
            with matching[0].open("rb") as stream:
                if stream.read(6) != b"\x7fELF\x01\x01":
                    raise RuntimeError("APQ8016 WCNSS firmware is not an ELF32 little-endian image")
            digest = sha256(matching[0])
            if any(sha256(p) != digest for p in matching[1:]):
                raise RuntimeError("Conflicting APQ8016 WCNSS firmware package paths")
            target = root / "usr/lib/firmware" / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(matching[0], target)
            target.chmod(0o644)
            (root / "opt/diamond/wcnss-firmware.sha256").write_text(digest + "\n", encoding="ascii")
            wifi_report = {"file": relative.as_posix(), "sha256": digest,
                           "bytes": target.stat().st_size, "authenticated_packages": records,
                           "policy": "default 9006W upstream WCNSS when installed; same-device OEM NV; hardware PAS authentication required"}
            (root / "opt/diamond/wcnss-firmware.json").write_text(json.dumps(wifi_report, indent=2) + "\n")
        report = {"files": files, "authenticated_packages": records,
                  "purpose": "Adreno 3xx command processor; no modem or per-device NV substitution; WCNSS has its own optional receipt"}
        (root / "opt/diamond/gpu-firmware.json").write_text(json.dumps(report, indent=2) + "\n")
    debian_cache.stage_payload(work / "gpu-firmware", [1, records, GPU_FIRMWARE_FILES, include_wcnss],
                                populate, root, replace=True)
    return json.loads((root / "opt/diamond/gpu-firmware.json").read_text())


def rust_environment(work: Path):
    env = dict(os.environ)
    rustup = shutil.which("rustup")
    cargo = shutil.which("cargo")
    if rustup and cargo:
        return env
    host = {"x86_64": "x86_64-unknown-linux-gnu", "aarch64": "aarch64-unknown-linux-gnu"}.get(platform.machine())
    if not host:
        raise RuntimeError("Rust bootstrap supports x86_64/aarch64 Linux workers")
    bootstrap = work / "rustup-init"
    rust_root = work / "rustup"
    cargo_root = work / "cargo"
    env["RUSTUP_HOME"] = str(rust_root)
    env["CARGO_HOME"] = str(cargo_root)
    env["PATH"] = str(cargo_root / "bin") + os.pathsep + env["PATH"]
    if not (cargo_root / "bin/rustup").exists():
        base = f"https://static.rust-lang.org/rustup/dist/{host}/rustup-init"
        with urllib.request.urlopen(base + ".sha256", timeout=60) as response:
            expected = response.read().decode().split()[0]
        if not re.fullmatch(r"[0-9a-f]{64}", expected):
            raise RuntimeError("Invalid rustup bootstrap checksum response")
        with urllib.request.urlopen(base, timeout=60) as response, bootstrap.open("wb") as output:
            shutil.copyfileobj(response, output)
        if sha256(bootstrap) != expected:
            raise RuntimeError("Rustup bootstrap checksum mismatch")
        bootstrap.chmod(0o755)
        run([bootstrap, "-y", "--no-modify-path", "--profile", "minimal", "--default-toolchain", "none"], env=env)
    return env


OPENXCLOUD_FAST_PROFILE = {
    "CARGO_PROFILE_RELEASE_OPT_LEVEL": "2",
    "CARGO_PROFILE_RELEASE_LTO": "off",
    "CARGO_PROFILE_RELEASE_CODEGEN_UNITS": "16",
    "CARGO_PROFILE_RELEASE_DEBUG": "0",
    "CARGO_PROFILE_RELEASE_INCREMENTAL": "true",
}


def openxcloud_fast_dev():
    value = os.environ.get("DIAMOND_OPENXCLOUD_FAST_DEV", "1")
    if value not in ("0", "1"):
        raise ValueError("DIAMOND_OPENXCLOUD_FAST_DEV must be 0 or 1")
    return value == "1"


def prepare_xcloud_source(source):
    source.mkdir(parents=True, exist_ok=True)
    run(["rsync", "-a", "--delete", "--exclude=/.git", "--exclude=/target", str(REPO / "apps/openxcloud") + "/", str(source) + "/"])
    for filename, patch in (("crates/xcloud-app/src/app.rs", "openxcloud-gl.patch"),
                            ("crates/xcloud-app/src/main.rs", "openxcloud-handheld.patch")):
        run(["patch", "--silent", "--fuzz=0", source / filename, HERE.parent / "j36-ultra" / patch])
    run(["patch", "--silent", "--fuzz=0", "-p1", "-i", HERE / "openxcloud-device-code.patch"], cwd=source)
    run(["patch", "--silent", "--fuzz=0", "-p1", "-i", HERE.parent / "common/openxcloud-session-lifecycle.patch"], cwd=source)


def stage_xcloud_source(cache, fast_dev):
    source = cache / "source"
    if fast_dev:
        # Apply all existing source adaptations to a fresh tree first. Only
        # changed bytes reach Cargo's stable source directory; never restore
        # archive timestamps over changed files or touch unchanged files.
        cache.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="source-stage-", dir=cache) as temporary:
            staged = Path(temporary) / "source"
            prepare_xcloud_source(staged)
            source.mkdir(parents=True, exist_ok=True)
            run(["rsync", "-a", "--no-times", "--omit-dir-times", "--checksum", "--delete",
                 str(staged) + "/", str(source) + "/"])
    else:
        prepare_xcloud_source(source)
    return source


def build_xcloud(work: Path, sdk: Path, cross_compile: str, jobs: int, *, cpu="-mcpu=cortex-a53"):
    """Reuse J36's checked portable Glow/FFmpeg source adaptations, not its HW."""
    fast_dev = openxcloud_fast_dev()
    # Keep the distribution compiler cache independent of development builds.
    cache = work / ("openxcloud-build-fast-dev" if fast_dev else "openxcloud-build")
    source = stage_xcloud_source(cache, fast_dev)
    toolchain = re.search(r'^channel\s*=\s*"([^"]+)"', (source / "rust-toolchain.toml").read_text(), re.M).group(1)
    env = rust_environment(work)
    run(["rustup", "toolchain", "install", toolchain, "--profile", "minimal", "--target", TARGET], env=env)
    ffmpeg = cache / "ffmpeg"
    (ffmpeg / "include").mkdir(parents=True, exist_ok=True)
    for library in ("libavcodec", "libavformat", "libavutil", "libswscale", "libswresample"):
        link = ffmpeg / "include" / library
        _remove(link)
        link.symlink_to(sdk / "usr/include" / TRIPLET / library)
    _remove(ffmpeg / "lib")
    (ffmpeg / "lib").symlink_to(sdk / "usr/lib" / TRIPLET)
    env.update({
        "FFMPEG_DIR": str(ffmpeg), "CARGO_TARGET_DIR": str(cache / "target"),
        "CARGO_TARGET_ARMV7_UNKNOWN_LINUX_GNUEABIHF_LINKER": cross_compile + "gcc",
        "CC_armv7_unknown_linux_gnueabihf": cross_compile + "gcc",
        "CXX_armv7_unknown_linux_gnueabihf": cross_compile + "g++",
        "AR_armv7_unknown_linux_gnueabihf": cross_compile + "ar",
        "CFLAGS_armv7_unknown_linux_gnueabihf": f"--sysroot={sdk} {cpu} -mfpu=neon-vfpv4",
        "CXXFLAGS_armv7_unknown_linux_gnueabihf": f"--sysroot={sdk} {cpu} -mfpu=neon-vfpv4",
        "PKG_CONFIG_SYSROOT_DIR_armv7_unknown_linux_gnueabihf": str(sdk),
        "PKG_CONFIG_LIBDIR_armv7_unknown_linux_gnueabihf": f"{sdk}/usr/lib/{TRIPLET}/pkgconfig:{sdk}/usr/share/pkgconfig",
        "BINDGEN_EXTRA_CLANG_ARGS_armv7_unknown_linux_gnueabihf": f"--target={TARGET} {cpu} -mfpu=neon-vfpv4 --sysroot={sdk} -I{sdk}/usr/include -I{sdk}/usr/include/{TRIPLET} -include{sdk}/usr/include/vulkan/vulkan.h",
        "CARGO_TARGET_ARMV7_UNKNOWN_LINUX_GNUEABIHF_RUSTFLAGS": f"-C link-arg=--sysroot={sdk} -L native={sdk}/usr/lib/{TRIPLET} -C link-arg=-Wl,-rpath-link,{sdk}/usr/lib/{TRIPLET}",
    })
    if fast_dev:
        env.update(OPENXCLOUD_FAST_PROFILE)
        print("OpenXCloud: fast development (opt=2, LTO off, 16 codegen units, incremental)", flush=True)
    else:
        print("OpenXCloud: distribution release profile", flush=True)
    run(["cargo", "+" + toolchain, "build", "--locked", "--release", "--target", TARGET,
         "-p", "xcloud-app", "--bin", "openxcloud", "--no-default-features", "--features", "ffmpeg,eframe/glow",
         "-j", str(jobs)], cwd=source, env=env)
    binary = cache / "target" / TARGET / "release/openxcloud"
    require_arm_elf(binary)
    run([cross_compile + "strip", "--strip-unneeded", binary])
    return binary, {"toolchain": toolchain, "target": TARGET, "cargo_lock_sha256": sha256(source / "Cargo.lock"),
                    "build_profile": "fast-dev" if fast_dev else "release",
                    "cargo_profile_overrides": {key: env[key] for key in OPENXCLOUD_FAST_PROFILE if key in env},
                    "source_manifest_sha256": sha256(source / "Cargo.toml"), "features": "ffmpeg,eframe/glow",
                    "alcatel_device_code_patch_sha256": sha256(HERE / "openxcloud-device-code.patch"),
                    "common_session_patch_sha256": sha256(HERE.parent / "common/openxcloud-session-lifecycle.patch"),
                    "j36_portable_patches": {p: sha256(HERE.parent / "j36-ultra" / p) for p in ("openxcloud-gl.patch", "openxcloud-handheld.patch")}}


def runtime_inventory(root: Path):
    entries = []
    for path in sorted(root.rglob("*")):
        name = path.relative_to(root).as_posix()
        if any(not 32 <= ord(c) <= 126 for c in name) or "\\" in name:
            raise ValueError(f"Unsupported runtime pathname {name!r}")
        if path.is_symlink():
            target = os.readlink(path)
            if not target or target.startswith("/") or any(not 32 <= ord(c) <= 126 for c in target) or "\\" in target:
                raise ValueError(f"Unsupported runtime link {name}")
            resolved = path.resolve(strict=True)
            if root.resolve() not in resolved.parents and resolved != root.resolve():
                raise ValueError(f"Runtime link leaves private root: {name}")
            entries.append({"path": name, "link": target})
        elif path.is_file():
            entries.append({"path": name, "sha256": sha256(path), "size": path.stat().st_size})
        elif not path.is_dir():
            raise ValueError(f"Special file in application runtime: {name}")
    encoded = json.dumps(entries, sort_keys=True, separators=(",", ":")).encode()
    return entries, hashlib.sha256(encoded).hexdigest()


def validated_wcnss_image(root: Path):
    """Distinguish the one authenticated DSP image from userspace executables."""
    image = root / "usr/lib/firmware/qcom/apq8016/wcnss.mbn"
    receipt = root / "opt/diamond/wcnss-firmware.sha256"
    if not os.path.lexists(image) and not os.path.lexists(receipt):
        return None
    if (not image.is_file() or image.is_symlink() or image.stat().st_mode & 0o111
            or not receipt.is_file() or receipt.is_symlink()
            or not 64 <= image.stat().st_size <= 8 * 1024 * 1024):
        raise RuntimeError("Invalid packaged WCNSS image or receipt")
    digest = receipt.read_text(encoding="ascii").strip()
    with image.open("rb") as stream:
        header = stream.read(6)
    if (header != b"\x7fELF\x01\x01" or not re.fullmatch(r"[0-9a-f]{64}", digest)
            or sha256(image) != digest):
        raise RuntimeError("Packaged WCNSS firmware integrity check failed")
    return image


AARCH64_LIB = "usr/lib/aarch64-linux-gnu"
AARCH64_LOADER = "ld-linux-aarch64.so.1"


def stage_arm64_libraries(root, work):
    # Box64 is a Linux AArch64 program. Keep its native loader and wrapped
    # libraries separate from the ARMhf UI and the x86 Wine guest.
    packages = ("libc6", "libgcc-s1", "libstdc++6", "libx11-6", "libxext6", "libxrender1",
                "libxrandr2", "libxi6", "libxcursor1", "libxfixes3", "libxinerama1",
                "libfreetype6", "libfontconfig1", "libasound2t64", "libgl1", "libegl1",
                "libvulkan1", "libudev1", "libxkbcommon0", "libxcomposite1", "libxss1")
    archives, records = apt_download(work / "apt-arm64", packages, arch="arm64")

    def populate(staged, raw):
        extract_packages(archives, raw)
        normalize_links(raw, remove_dangling=True)
        target = staged / AARCH64_LIB
        shutil.copytree(raw / AARCH64_LIB, target, symlinks=True)
        (target.parent / AARCH64_LOADER).symlink_to(f"{target.name}/{AARCH64_LOADER}")
        notices = staged / "opt/diamond/licenses/debian-arm64"
        notices.mkdir(parents=True)
        for path in (raw / "usr/share/doc").glob("*/copyright"):
            if path.is_file() and path.resolve().is_relative_to(raw):
                shutil.copyfile(path, notices / path.parent.name)
        normalize_links(staged, remove_dangling=True)
        box_runtime.require_elf(target / AARCH64_LOADER, 64)

    debian_cache.stage_payload(work / "arm64-libraries", [1, records], populate, root)
    return records


def validate_runtime(root: Path, *, staged_wine32=False, jobs=None, architecture=32, pixi=True):
    normalize_links(root)
    wcnss_image = validated_wcnss_image(root) if pixi else None
    box = root / "usr/bin" / box_runtime.TARGETS[architecture].name
    box_runtime.require_elf(box, architecture)
    if architecture == 64:
        loader = root / "lib" / AARCH64_LOADER
        if loader.resolve(strict=True) != (root / AARCH64_LIB / AARCH64_LOADER).resolve(strict=True):
            raise RuntimeError("Invalid Box64 dynamic loader path")
        program = subprocess.check_output(["readelf", "-lW", str(box)], text=True)
        if f"Requesting program interpreter: /lib/{AARCH64_LOADER}]" not in program:
            raise RuntimeError("Box64 requires the staged AArch64 interpreter")
    for name in REQUIRED_ELF:
        if not pixi and name in ("usr/bin/diamond-gpu-render", "usr/bin/diamond-usb-debug"):
            continue
        require_arm_elf(root / name, static=name == "usr/bin/7zz")
    for name in ("phone.py", "network.py", "alice.py", "notifications.py", "wifi_service.py", "services.py", "device_api.py", "touchui.py", "comms_ui.py", "audio.py", "dhcp-hook.sh",
                 "sim_contacts.py", "sim_uim.py", "sim_prepare.py", "sim_records.py", "contact_transfer.py", "contact_ui.py",
                 "modem_diagnostics.py"):
        if not (root / "opt/diamond/libexec" / name).is_file():
            raise RuntimeError(f"Native application/service source missing: {name}")
    if not (root / "etc/dbus-1/system.d/org.diamond.Services1.conf").is_file():
        raise RuntimeError("Native application D-Bus service policy is missing")
    # All ELF DT_NEEDED names must be satisfiable inside this runtime. Xorg
    # modules, Python extensions and Firefox libraries are covered, not merely
    # the directly launched executable. No host ldd execution is involved.
    libraries = {32: set(), 64: set()}
    objects = {}
    def bits(path):
        return 64 if architecture == 64 and (path == box or path.is_relative_to(root / AARCH64_LIB)) else 32
    guest_roots = (root / "usr/lib/wine", root / "usr/lib/i386-linux-gnu") if staged_wine32 else ()
    for path in root.rglob("*"):
        # Signed Wine32 is checked as a separate i386 dependency closure by
        # its build-time stager. Never satisfy a native ARMhf dependency
        # using an identically named guest library.
        if any(path.is_relative_to(guest) for guest in guest_roots):
            continue
        if not path.is_file() or path.is_symlink():
            continue
        with path.open("rb") as stream:
            head = stream.read(20)
        if head[:4] != b"\x7fELF":
            continue
        if path == wcnss_image:
            # PAS-loaded remote-processor firmware is not an ARMhf program
            # and cannot supply a userspace DT_NEEDED library.
            continue
        abi = bits(path)
        if abi == 64:
            box_runtime.require_elf(path, 64)
        else:
            require_arm_elf(path)
        libraries[abi].add(path.name)
        objects[path] = abi
    for path in root.rglob("*"):
        if (path.is_symlink() and path.is_file() and
                not any(path.is_relative_to(guest) or path.resolve().is_relative_to(guest) for guest in guest_roots)):
            target = path.resolve()
            if target in objects:
                libraries[objects[target]].add(path.name)
    missing = []
    def needed(path):
        data = subprocess.check_output(["readelf", "-dW", str(path)], text=True, stderr=subprocess.DEVNULL)
        return path, re.findall(r"\(NEEDED\).*\[([^]]+)\]", data)
    with concurrent.futures.ThreadPoolExecutor(max_workers=jobs or os.cpu_count() or 1) as pool:
        for path, names in pool.map(needed, objects):
            missing.extend(f"{path.relative_to(root)}: {name}" for name in names if name not in libraries[objects[path]])
    if missing:
        raise RuntimeError("Application runtime has unresolved ELF dependencies:\n" + "\n".join(missing[:40]))
    return {"arm_elf_objects_checked": len(objects), "aarch64_elf_objects_checked": sum(v == 64 for v in objects.values()),
            "unresolved_needed": [], "method": "readelf DT_NEEDED inventory per ABI inside private root"}


def build_application_runtime(stage, *, cross_compile="arm-linux-gnueabihf-", jobs=None,
                              architecture=32, box_compiler=None, board="alcatel-pixi7"):
    if board not in ("alcatel-pixi7", "joinet-j13") or (board == "joinet-j13" and architecture != 32):
        raise ValueError("Unsupported tablet runtime architecture")
    pixi = board == "alcatel-pixi7"
    cpu = "-mcpu=cortex-a53" if pixi else "-march=armv7-a"
    profile = box_runtime.TARGETS[architecture]
    arm64 = architecture == 64
    if jobs is None:
        jobs = int(os.environ.get("DIAMOND_JOBS") or os.cpu_count() or 1)
    if platform.system() != "Linux":
        raise RuntimeError("Application payloads build inside the shared Linux/Multipass worker")
    windows = subprocess.check_output(
        [sys.executable, str(HERE.parent / "common/win32_config.py")], text=True
    ).strip() == "1"
    work = Path(stage).resolve() / "app-runtime"
    work.mkdir(parents=True, exist_ok=True)
    shared = Path(os.environ.get("DIAMOND_SHARED_BUILD_CACHE") or work)
    for command in ("dpkg-deb", "readelf", "rsync", "patch", "pkg-config", "clang", "cmake", cross_compile + "gcc", cross_compile + "g++"):
        _tool(command)
    archives, packages = apt_download(work / "apt-runtime", RUNTIME_PACKAGES)
    sdk_archives, sdk_packages = apt_download(work / "apt-sdk", SDK_PACKAGES)
    with tempfile.TemporaryDirectory(prefix="root-", dir=work) as temporary:
        root = Path(temporary)
        copy_extracted_packages(archives, packages, work / "deb-runtime-base", root)
        sdk = work / "sdk"
        marker = hashlib.sha256("".join(record["sha256"] for record in sdk_packages).encode()).hexdigest()
        if not (sdk / ".diamond-sdk").is_file() or (sdk / ".diamond-sdk").read_text() != marker:
            _remove(sdk)
            extract_packages(sdk_archives, sdk)
            normalize_links(sdk, remove_dangling=True)
            (sdk / ".diamond-sdk").write_text(marker)
        supervisor, helper = compile_helpers(sdk, work / "bin", cross_compile, arm64=arm64, cpu=cpu)
        gpu_renderer = compile_gpu_renderer(sdk, work / "bin", cross_compile) if pixi else None
        xcloud, xcloud_report = build_xcloud(work, sdk, cross_compile, jobs, cpu=cpu)
        prepare_runtime(root, packages)
        usb_debug = compile_usb_debug(sdk, root, cross_compile, arm64=arm64) if pixi else None
        # Stage the same pinned stand-alone ARMhf executable as J36. This
        # private app root will be part of the sealed ext4 image, not initramfs.
        sevenzip_notices = root / "opt/diamond/licenses/7zip"
        run(["python3", HERE.parent / "common/prepare-sevenzip.py",
             "--cache", shared / "sevenzip", "--bin-dir", root / "usr/bin",
             "--notice-dir", sevenzip_notices])
        sevenzip_report = json.loads((sevenzip_notices / "UPSTREAM.json").read_text())
        compile_media_players(sdk, root / "usr/bin", cross_compile, cpu=cpu)
        shutil.copyfile(helper, root / "usr/bin/diamond-app-input")
        shutil.copyfile(xcloud, root / "usr/bin/openxcloud")
        gpu_firmware = None
        if pixi:
            shutil.copyfile(gpu_renderer, root / "usr/bin/diamond-gpu-render")
            (root / "usr/bin/diamond-gpu-render").chmod(0o755)
            gpu_firmware = prepare_gpu_firmware(root, work, include_wcnss=True)
        for name in ("usr/bin/diamond-app-input", "usr/bin/openxcloud"):
            (root / name).chmod(0o755)
        native64 = stage_arm64_libraries(root, shared) if arm64 else []
        run(["python3", HERE.parent / "common/box_runtime.py", "--architecture", str(architecture),
             "--work", shared / f"{profile.name}-build", "--output", root / "usr/bin" / profile.name,
             "--compiler", box_compiler or (profile.compiler if arm64 else cross_compile + "gcc"), "--jobs", str(jobs)])
        if windows:
            run(["python3", HERE.parent / "common/stage-wine32.py",
                 "--work", shared / ("wow64" if arm64 else "wine32"), "--apps-root", root,
                 "--jobs", str(jobs), *(["--wow64"] if arm64 else [])])
        notices = root / "opt/diamond/licenses" / profile.name
        notices.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(REPO / "apps" / profile.name / "LICENSE", notices / "LICENSE")
        run(["python3", HERE.parent / "common/build-android-runtime.py",
             "--work", shared / "android-build", "--output", root, "--jobs", str(jobs)])
        if pixi:
            # The Qualcomm UDC uses the same GIP/HID encoder as the J36. Build
            # statically so the USB supervisor can run it outside the apps chroot.
            pad = root / "usr/bin/diamond-gamepad-usb"
            run([cross_compile + "gcc", "-Os", "-Wall", "-Wextra", "-static", "-pthread",
                 "-mcpu=cortex-a53", "-mfpu=neon-vfpv4", "-mfloat-abi=hard",
                 '-DFFS_PARENT="/run/diamond-usb"', HERE.parent / "j36-ultra/tools/gamepad-usb.c", "-o", pad])
            require_arm_elf(pad, static=True)
            # A tiny compressed, preformatted PUBLIC transfer image. Never format
            # an SD card, userdata partition, or an existing user's transfer image.
            template = root / "usr/share/diamond/usb-share.img.gz"
            template.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix="usb-share-", dir=work) as usb_tmp:
                image = Path(usb_tmp) / "share.img"
                with image.open("wb") as file:
                    file.truncate(128 * 1024 * 1024)
                run(["mkfs.fat", "-F", "32", "-n", "DIAMOND", image])
                with template.open("wb") as file:
                    subprocess.run(["gzip", "-n", "-c", image], stdout=file, check=True)
        camera = root / "opt/diamond/bin/diamond-camera.py"
        camera.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(HERE.parent / "common/diamond-camera.py", camera)
        camera.chmod(0o644)
        dependencies = validate_runtime(root, staged_wine32=windows and not arm64, jobs=jobs, architecture=architecture, pixi=pixi)
        # Hash the staged binary before publishing the tree renames its path.
        usb_debug_sha256 = sha256(usb_debug) if pixi else None
        entries, identity = runtime_inventory(root)
        final = work / "root"
        _remove(final)
        root.rename(final)
    report = {"schema": "diamond.alcatel.application-runtime.v1" if pixi else "diamond.j13.application-runtime.v1",
              "board": board, "cpu_flag": cpu, "architecture": "arm64+armhf" if arm64 else "armhf",
              "kernel_arch": "arm64" if arm64 else "arm", "arm64_packages": native64,
              "distribution": "Debian trixie + trixie-security", "authenticated_apt": True,
              "apt_trust": archive_keyring()[1],
              "requested_packages": list(RUNTIME_PACKAGES), "packages": packages,
              "runtime_sha256": identity, "regular_file_bytes": sum(e.get("size", 0) for e in entries),
              "files": len(entries), "dependencies": dependencies, "supervisor": str(supervisor),
              "supervisor_sha256": sha256(supervisor), "input_sha256": sha256(helper), "openxcloud": xcloud_report,
              "display": "private Xvfb/XTest; dashboard composites XWD below its landscape title bar",
              "rendering": "Applications: private Xvfb software bridge. Dashboard/spinner: native Freedreno EGL/GBM/KMS worker, hardware renderer checked at runtime.",
              "gpu_renderer_sha256": sha256(gpu_renderer) if pixi else None, "gpu_firmware": gpu_firmware,
              "wcnss_firmware": json.loads((final / "opt/diamond/wcnss-firmware.json").read_text()) if pixi else None,
              "applications": ["openxcloud", "Diamond Music", "Diamond Video", "FFplay fallback", "native ARMhf games", "Phone", "Wi-Fi", "Alice (SMS)", "Camera", "Android Apps (ATL/ART ARMhf)", "Box64 Apps (Linux i386 and x86-64)" if arm64 else "Box86 Apps (Linux i386)"],
              f"{profile.name}_payload_sha256": sha256(final / "usr/bin" / profile.name),
              "wine32_staged": windows and not arm64, "wow64_staged": windows and arm64,
              "windows": json.loads((final / "opt/diamond/wow64-debian-packages.json").read_text()) if windows and arm64 else None,
              "sevenzip": sevenzip_report,
              "usb_debug_sha256": usb_debug_sha256,
              "native_apps_uid": 1000, "external_apps_uid": 65534,
              "system_bus_activation": "explicit supervised services; packaged authorization policies retained; no setuid activation helper",
              "certificate_paths": json.loads((final / "opt/diamond/certificate-paths.json").read_text()),
              "project_sources": {p.relative_to(HERE).as_posix(): sha256(p) for p in
                                  sorted([HERE / "runtime/app-supervisor.c", HERE / "runtime/app-input.c", HERE / "runtime/gpu-render.c",
                                          *(HERE / "applications").glob("*.py"),
                                          *(HERE / "applications").glob("*.sh"),
                                          *(HERE / "applications").glob("*.conf")])},
              "media_sources": {name: sha256(HERE.parent / "j36-ultra/tools" / name) for name in
                                ("music-player.c", "video-player.c", "media-controls.h", "media-audio.h",
                                 "audio-output.h", "video-scale.h", "video-scanout.h")},
              "hardware_tested": False}
    if not pixi:
        report["rendering"] = "J13 act_fb CPU dashboard with private Xvfb software bridge"
        report["applications"] = [name for name in report["applications"] if name not in ("Phone", "Alice (SMS)")]
    (work / "application-runtime.json").write_text(json.dumps(report, indent=2) + "\n")
    return final, report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", type=Path, required=True)
    parser.add_argument("--architecture", type=int, choices=(32, 64), default=32)
    parser.add_argument("--cross-compile", default="arm-linux-gnueabihf-", help="ARMhf helper compiler prefix")
    parser.add_argument("--box-compiler", help="Override the selected Box86 or Box64 compiler")
    parser.add_argument("--jobs", type=int)
    args = parser.parse_args()
    tree, report = build_application_runtime(args.stage, cross_compile=args.cross_compile, jobs=args.jobs,
                                             architecture=args.architecture, box_compiler=args.box_compiler)
    print(f"Built actual ARMhf application runtime: {tree} ({report['regular_file_bytes']} file bytes)")


if __name__ == "__main__":
    main()
