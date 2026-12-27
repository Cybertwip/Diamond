#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Stage signed Debian Wine32 or x86-64 Wine with both WoW64 PE trees.

Never add multiarch to the host, run package maintainer scripts, read from a
debug payload or install after sealing a Diamond apps filesystem.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import pwd
import re
import shutil
import stat
import struct
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.append(str(HERE))
import debian_cache
from build_cache import lock

SOURCES = ["https://deb.debian.org/debian trixie main",
           "https://deb.debian.org/debian-security trixie-security main"]
WINE_VERSION = "10.0~repack-6"
KEY = HERE.parent / "alcatel-9006w/keys/debian-archive-keyring.gpg"
KEY_SHA256 = "506b815cbb32d9b6066b4a2aa524071e071761e7e7f68c3ac74f3061ba852017"
TREES = ("usr/lib/wine", "usr/lib/i386-linux-gnu", "usr/share/wine")
RECEIPT = "opt/diamond/wine32-debian-packages.json"
LICENSES = "opt/diamond/licenses/wine32"
SQUASHFS = "opt/diamond/wine32-runtime.squashfs"
WOW64_TREES = ("usr/lib/wine", "usr/lib/x86_64-linux-gnu", "usr/share/wine")
WOW64_ROOT = "usr/lib/x86_64-linux-gnu/wine"
WOW64_RECEIPT = "opt/diamond/wow64-debian-packages.json"
WOW64_SQUASHFS = "opt/diamond/wow64-runtime.squashfs"
MAX_BYTES = 1024**3
MAX_FILES = 20000


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def call(command, capture=False, *, cwd=None):
    return subprocess.run(command, check=True, text=True, cwd=cwd,
                          stdout=subprocess.PIPE if capture else None).stdout


def package_options(work, arch="i386"):
    for directory in ("lists/partial", "archives/partial", "cache", "log"):
        (work / directory).mkdir(parents=True, exist_ok=True)
    status = work / "status"
    status.write_text("")
    sources = work / "sources.list"
    sources.write_text("".join(f"deb [arch={arch} signed-by={KEY}] {repo}\n" for repo in SOURCES))
    settings = [
        f"APT::Architecture={arch}", f"APT::Architectures={arch}", "Dir::Etc::sourceparts=-",
        f"Dir::Etc::sourcelist={sources}", f"Dir::State::lists={work/'lists'}",
        f"Dir::State::status={status}", f"Dir::Cache={work/'cache'}",
        f"Dir::Cache::archives={work/'archives'}", f"Dir::Log={work/'log'}",
        f"APT::Sandbox::User={pwd.getpwuid(os.getuid()).pw_name}",
        "Debug::NoLocking=true", "Acquire::Languages=none",
        "APT::Get::AllowUnauthenticated=false", "Acquire::AllowInsecureRepositories=false",
    ]
    return [item for setting in settings for item in ("-o",setting)]


def packages(work, arch="i386", *, pe_only=False):
    if not KEY.is_file() or KEY.is_symlink() or sha256(KEY) != KEY_SHA256:
        raise ValueError("Bundled Debian archive key did not verify")
    package = "libwine" if pe_only else {"i386": "wine32", "amd64": "wine64"}[arch]
    request = f"{package}={WINE_VERSION}"
    with lock(work / ".download.lock"):
        return debian_cache.resolve(work, work / "archives", arch=arch, packages=[request],
                                    sources=SOURCES, keyring_sha256=KEY_SHA256,
                                    fetch=lambda: _download(work, request, arch))


def _download(work, request, arch="i386"):
    opts = package_options(work, arch)
    common = ["apt-get", *opts]
    call([*common,"update"])
    pe_only = request.startswith("libwine=")
    if pe_only:
        # WoW64 uses only libwine's PE files. Avoid downloading a second
        # Linux dependency closure for an i386 loader we never execute.
        expected = {("libwine", WINE_VERSION)}
    else:
        selected = re.findall(r"^Inst ([a-z0-9][a-z0-9+.:\-]*) \(([^ ]+) ",
                              call([*common,"--simulate","--no-install-recommends","-y","install",request],capture=True),re.M)
        expected = {(name.partition(":")[0],version) for name,version in selected}
        if not (0 < len(expected) <= 512 and {(request.partition("=")[0],WINE_VERSION),("libwine",WINE_VERSION)} <= expected):
            raise ValueError("APT did not resolve the paired Wine/libwine release")
    index = call(["apt-cache",*opts,"show",*[f"{name}={version}" for name,version in sorted(expected)]],capture=True)
    hashes = {}
    for record in index.split("\n\n"):
        values = dict(line.split(": ",1) for line in record.splitlines()
                      if line.startswith(("Package: ", "Version: ", "Architecture: ", "SHA256: ")))
        if values.get("Architecture") in (arch,"all") and re.fullmatch(r"[a-f0-9]{64}",values.get("SHA256","")):
            hashes[(values["Package"],values["Version"],values["Architecture"])] = values["SHA256"]
    if not all((name,version,arch) in hashes or (name,version,"all") in hashes for name,version in expected):
        raise ValueError("Wine dependencies missing from the signed Debian index")
    if pe_only:
        call([*common, "download", request], cwd=work / "archives")
    else:
        call([*common, "--download-only", "--no-install-recommends", "-y", "install", request])
    result = []
    for path in sorted((work/"archives").glob("*.deb")):
        fields = call(["dpkg-deb","-f",str(path),"Package","Version","Architecture"],capture=True)
        values = dict(line.split(": ",1) for line in fields.splitlines())
        key = (values["Package"],values["Version"])
        if key not in expected: continue
        origin = (*key,values["Architecture"])
        actual = sha256(path)
        # APT can retain files across runs. Independently recheck every byte.
        if hashes.get(origin) != actual:
            raise ValueError(f"Wine dependency SHA mismatch: {path.name}")
        expected.remove(key)
        result.append((path,{"package": key[0], "version": key[1],
                     "architecture": origin[2], "sha256": actual}))
    if expected: raise ValueError("Wine resolver did not download its complete selection")
    return result


def elf(path, machine):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Missing real ELF file: {path}")
    elf_class = 2 if machine in (62, 183) else 1
    size = 64 if elf_class == 2 else 52
    with path.open("rb") as stream:
        header = stream.read(size)
    if (len(header)!=size or header[:7]!=b"\x7fELF" + bytes((elf_class, 1, 1)) or
            struct.unpack_from("<H",header,16)[0] not in (2,3) or
            struct.unpack_from("<H",header,18)[0]!=machine or
            machine==40 and not struct.unpack_from("<I",header,36)[0]&0x400):
        raise ValueError(f"Wrong executable architecture: {path}")


def copy_guest(source, staged, trees=TREES, max_bytes=MAX_BYTES):
    # Compare resolved links with the same canonical root (e.g. /var on macOS).
    source = source.resolve(strict=True)
    roots = tuple(PurePosixPath(p) for p in trees)
    count = total = 0
    for top in roots:
        origin = source / top
        if not origin.is_dir() or origin.is_symlink():
            raise ValueError(f"Missing Wine package tree: {top}")
        for path in sorted(origin.rglob("*")):
            relative = path.relative_to(source)
            target = staged / relative
            info = path.lstat()
            count += 1
            if count>MAX_FILES:
                raise ValueError("Wine package file count exceeds build policy")
            target.parent.mkdir(parents=True,exist_ok=True)
            if stat.S_ISDIR(info.st_mode):
                target.mkdir(exist_ok=True)
            elif stat.S_ISREG(info.st_mode):
                total += info.st_size
                if total>max_bytes: raise ValueError("Wine guest exceeds staging bound")
                shutil.copyfile(path,target)
                target.chmod(0o755 if info.st_mode&0o111 else 0o644)
            elif stat.S_ISLNK(info.st_mode):
                link = path.readlink()
                if link.is_absolute():
                    name = PurePosixPath(str(link).lstrip("/"))
                    if name.is_relative_to("lib/i386-linux-gnu") or name.is_relative_to("lib/x86_64-linux-gnu"):
                        name = PurePosixPath("usr") / name
                    resolved = (source / name).resolve()
                else:
                    resolved = (path.parent / link).resolve()
                if not resolved.is_relative_to(source):
                    raise ValueError(f"Guest package link escapes its extracted tree: {relative}")
                rel_link = resolved.relative_to(source)
                # Some drivers point into unsupported package directories. Do
                # not give a guest symlink an alias into the native ARM image.
                if resolved.exists() and any(rel_link.is_relative_to(p) for p in roots):
                    target.symlink_to(os.path.relpath(staged/rel_link,target.parent))
            else:
                raise ValueError(f"Special file in guest package: {relative}")
    return count,total


def check_pe(path, machine):
    """Validate the CPU and PE optional-header class, including WoW64 DLLs."""
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Missing Wine PE module: {path}")
    with path.open("rb") as stream:
        dos = stream.read(64)
        if len(dos) != 64 or dos[:2] != b"MZ":
            raise ValueError(f"Invalid DOS header: {path}")
        offset = struct.unpack_from("<I", dos, 60)[0]
        if not 64 <= offset <= 1024 * 1024:
            raise ValueError(f"Invalid PE offset: {path}")
        stream.seek(offset)
        header = stream.read(26)
    if (len(header) != 26 or header[:4] != b"PE\0\0" or
            struct.unpack_from("<H", header, 4)[0] != machine or
            struct.unpack_from("<H", header, 24)[0] != (0x20b if machine == 0x8664 else 0x10b)):
        raise ValueError(f"Wrong Wine PE architecture: {path}")


def verify_guest(staged, *, wow64=False):
    libraries, objects = set(), []
    machine = 62 if wow64 else 3
    for tree in (WOW64_TREES if wow64 else TREES)[:2]:
        for path in (staged / tree).rglob("*"):
            if path.is_symlink() and path.is_file():
                libraries.add(path.name)
            elif path.is_file():
                with path.open("rb") as stream:
                    is_elf = stream.read(4) == b"\x7fELF"
                if is_elf:
                    elf(path, machine)
                    libraries.add(path.name)
                    objects.append(path)
    if wow64:
        for name in ("usr/lib/wine/wine64", "usr/lib/wine/wineserver64", WOW64_ROOT + "/x86_64-unix/ntdll.so"):
            elf(staged / name, 62)
        for directory, cpu in (("x86_64-windows", 0x8664), ("i386-windows", 0x14c)):
            for module in ("ntdll.dll", "kernel32.dll", "kernelbase.dll", "wineboot.exe", "cmd.exe",
                           "zlib1.dll", "msiexec.exe", "msi.dll"):
                check_pe(staged / WOW64_ROOT / directory / module, cpu)
        for name in ("wow64.dll", "wow64cpu.dll", "wow64win.dll"):
            check_pe(staged / WOW64_ROOT / "x86_64-windows" / name, 0x8664)
    else:
        for name in ("usr/lib/wine/wine", "usr/lib/wine/wineserver32",
                     "usr/lib/i386-linux-gnu/wine/i386-unix/ntdll.so"):
            elf(staged / name, 3)
        for module in ("ntdll.dll", "kernel32.dll", "kernelbase.dll", "wineboot.exe", "user32.dll",
                       "zlib1.dll", "cmd.exe", "msiexec.exe", "msi.dll"):
            check_pe(staged / "usr/lib/i386-linux-gnu/wine/i386-windows" / module, 0x14c)
    for path in objects:
        needed = re.findall(r"\(NEEDED\).*?\[([^\]]+)\]",call(["readelf","-dW",str(path)],capture=True))
        missing = set(needed) - libraries
        if missing:
            raise ValueError(f"Unresolved Wine dependencies in {path.relative_to(staged)}: {', '.join(sorted(missing))}")
    return len(objects)


def install_zlib(raw, directory, machine):
    """Debian installs MinGW zlib outside Wine. Staging never runs package scripts."""
    target = directory / "zlib1.dll"
    dll = raw / "usr" / f"{machine}-w64-mingw32/lib/zlib1.dll"
    if target.is_symlink():
        raise ValueError(f"Unexpected Wine zlib link: {target}")
    # The supervisor refuses writable guest DLLs. Do not inherit the VM's
    # group-writable umask, including on reuse of a staged runtime.
    if target.is_file():
        check_pe(target, {"i686": 0x14c, "x86_64": 0x8664}[machine])
        target.chmod(0o644)
        return 0, 0
    if dll.is_symlink() or not dll.is_file() or not dll.resolve().is_relative_to(raw.resolve()):
        raise ValueError(f"Missing Debian {machine} zlib1.dll")
    check_pe(dll, {"i686": 0x14c, "x86_64": 0x8664}[machine])
    shutil.copyfile(dll, target)
    target.chmod(0o644)
    return 1, target.stat().st_size


def install_box86_server(staged):
    # Wine also looks up the sibling "wineserver" during prefix setup. The
    # Debian shell wrapper execs an x86 ELF on the ARM kernel, outside Box86.
    server = staged / "usr/lib/wine/wineserver"
    if server.is_symlink() or not server.is_file():
        raise ValueError("Expected Debian's wineserver wrapper")
    old_size = server.stat().st_size
    # A new Box86 client can take seconds to reach the socket on ARMv7.
    # Keep the server around briefly between clients in the same session.
    server.write_text('#!/bin/sh\nexec /usr/bin/box86 /usr/lib/wine/wineserver32 -p8 "$@"\n')
    server.chmod(0o755)
    return server.stat().st_size - old_size


def pe_strip_tool():
    # Native GNU binutils on x86 hosts can also handle i386 Windows images.
    for name in ("i686-w64-mingw32-strip", "strip"):
        tool = shutil.which(name)
        if tool:
            formats = subprocess.run([tool, "--info"], capture_output=True, text=True)
            if not formats.returncode and "pei-i386" in formats.stdout.split():
                return tool
    return None


def strip_wine32_builtins(directory, tool):
    """Wine copies its builtins into each new prefix on the SD card."""
    if not tool:
        return 0

    def builtin(path):
        with path.open("rb") as stream:
            stream.seek(64)
            return stream.read(16) == b"Wine builtin DLL"

    # Leave third-party DLLs (including zlib) and directory links alone.
    modules = [p for p in sorted(directory.iterdir())
               if not p.is_symlink() and p.is_file() and builtin(p)]
    before = sum(p.stat().st_size for p in modules)
    for i in range(0, len(modules), 64):
        call([tool, "--strip-unneeded", "--preserve-dates",
              *(str(p) for p in modules[i:i+64])])
    for path in modules:
        check_pe(path, 0x14c)
        if not builtin(path):
            raise ValueError(f"Wine builtin signature lost during stripping: {path}")
    return before - sum(p.stat().st_size for p in modules)


def create_squashfs(staged, work, jobs):
    # Pack only runtime directories. Notices and receipts remain accessible
    # without opening a guest filesystem. All guest files were already checked.
    packed = work / "wine-runtime.squashfs"
    call(["mksquashfs", str(staged), str(packed), "-noappend", "-no-recovery",
          "-all-root", "-no-xattrs", "-comp", "zstd", "-Xcompression-level", "10",
          "-b", "131072", "-processors", str(jobs), "-no-progress", "-quiet"])
    if not packed.is_file() or not 0 < packed.stat().st_size <= MAX_BYTES:
        raise ValueError("Invalid Wine SquashFS size")
    return packed


def stage_wow64(destination, work, jobs):
    """Wine's 64-bit Unix loader runs both PE architectures through WoW64."""
    elf(destination / "usr/bin/box64", 183)
    for name in (*WOW64_TREES, WOW64_SQUASHFS, WOW64_RECEIPT, "opt/diamond/licenses/wow64"):
        target = destination / name
        if not target.parent.resolve().is_relative_to(destination) or os.path.lexists(target):
            raise ValueError(f"Unsafe or occupied WoW64 destination: {target}")
    amd64 = packages(work / "amd64", "amd64")
    # Only PE modules from the matching i386 release belong in the guest.
    i386 = packages(work / "i386", pe_only=True)
    if len(i386) != 1 or not all(r["package"] == "libwine" and r["version"] == WINE_VERSION
                                and r["architecture"] == "i386" for _, r in i386):
        raise ValueError("WoW64 requires matching i386 libwine")
    records = [r for _, r in amd64 + i386]

    def populate(staged, temp):
        guest = temp / "guest"
        for arch, resolved in (("amd64", amd64), ("i386", i386)):
            raw = temp / arch
            for path, record in resolved:
                call(["dpkg-deb", "--extract", str(path), str(raw)])
            licenses = staged / "opt/diamond/licenses/wow64" / arch
            licenses.mkdir(parents=True)
            for _, record in resolved:
                notice = raw / "usr/share/doc" / record["package"] / "copyright"
                if notice.is_file() and notice.resolve().is_relative_to(raw):
                    shutil.copyfile(notice, licenses / record["package"])
        count, size = copy_guest(temp / "amd64", guest, WOW64_TREES, 2 * MAX_BYTES)
        pe32 = "usr/lib/i386-linux-gnu/wine/i386-windows"
        count32, size32 = copy_guest(temp / "i386", temp / "pe", (pe32,))
        (temp / "pe" / pe32).rename(guest / WOW64_ROOT / "i386-windows")
        for machine, directory in (("i686", "i386-windows"), ("x86_64", "x86_64-windows")):
            files, added = install_zlib(temp / "amd64", guest / WOW64_ROOT / directory, machine)
            count += files
            size += added
        checked = verify_guest(guest, wow64=True)
        packed = create_squashfs(guest, temp, jobs)
        for name in WOW64_TREES:
            (staged / name).mkdir(parents=True)
        output = staged / WOW64_SQUASHFS
        packed.rename(output)
        output.chmod(0o644)
        report = {"schema": "diamond.wow64-staging.v1", "debian_version": WINE_VERSION,
                  "unix_architecture": "amd64", "pe_architectures": ["i386", "amd64"],
                  "required_host": "AArch64 Box64", "files": count + count32, "bytes": size + size32,
                  "amd64_elf_objects_checked": checked, "packages": records,
                  "storage": {"format": "squashfs-zstd", "path": WOW64_SQUASHFS,
                              "bytes": output.stat().st_size, "sha256": sha256(output)},
                  "application_compatibility_tested_on_device": False}
        (staged / WOW64_RECEIPT).write_text(json.dumps(report, indent=2) + "\n")
        print(f"Staged Wine WoW64 {WINE_VERSION} ({output.stat().st_size} compressed bytes)")

    debian_cache.stage_payload(work / "wow64-staged", [sha256(Path(__file__)), records], populate, destination)


def stage(destination, work, *, squashfs=False, jobs=None):
    if jobs is None:
        jobs = int(os.environ.get("DIAMOND_JOBS") or min(128, os.cpu_count() or 1))
    if squashfs and not shutil.which("mksquashfs"):
        raise ValueError("Missing mksquashfs; install the squashfs-tools build dependency")
    for path in (*TREES, RECEIPT, LICENSES, SQUASHFS):
        result = destination/path
        if not result.parent.resolve().is_relative_to(destination):
            raise ValueError(f"Apps-image destination escapes its staging root: {result}")
        if result.exists() or result.is_symlink():
            raise ValueError(f"Refusing to replace existing apps-image data: {result}")
    elf(destination/"usr/bin/box86",40)
    resolved = packages(work)
    strip_tool = pe_strip_tool()

    def populate(staged, temp):
        raw = temp/"raw"
        for path,_ in resolved:
            call(["dpkg-deb","--extract",str(path),str(raw)])
        count,size = copy_guest(raw,staged)
        files, added = install_zlib(raw, staged / "usr/lib/i386-linux-gnu/wine/i386-windows", "i686")
        count += files
        size += added
        saved = strip_wine32_builtins(staged / "usr/lib/i386-linux-gnu/wine/i386-windows", strip_tool)
        size -= saved
        elf_count=verify_guest(staged)
        size += install_box86_server(staged)
        packed = create_squashfs(staged, Path(temp), jobs) if squashfs else None
        license_root=staged/LICENSES
        license_root.mkdir(parents=True)
        for _,record in resolved:
            archive_license=raw/"usr/share/doc"/record["package"]/"copyright"
            if archive_license.is_file():
                # Do not follow an installed package's absolute doc link out
                # into the build host.
                copyright=archive_license.resolve()
                if copyright.is_relative_to(raw):
                    shutil.copyfile(copyright,license_root/record["package"])
        report={"schema": "diamond.wine32-staging.v1","debian_version": WINE_VERSION,
                "builtin_symbols_removed_bytes": saved,
                "architecture": "i386", "required_host": "ARMhf Box86",
                "files": count, "bytes": size, "i386_elf_objects_checked": elf_count, "packages": [x[1] for x in resolved],
                "application_compatibility_tested_on_device": False}
        if packed is not None:
            report["storage"] = {"format": "squashfs-zstd", "path": SQUASHFS,
                                 "bytes": packed.stat().st_size, "sha256": sha256(packed)}
            result = staged / SQUASHFS
            result.parent.mkdir(parents=True, exist_ok=True)
            if os.path.lexists(result):
                raise FileExistsError(result)
            packed.rename(result)
            result.chmod(0o644)
            # The runtime binds the three directories at their legacy paths in
            # the Windows-only mount namespace, with no unpack to writable SD.
            for path in TREES:
                shutil.rmtree(staged / path)
                (staged / path).mkdir()
        (staged/RECEIPT).write_text(json.dumps(report,indent=2)+"\n")
        print(f"Staged signed Wine32 {WINE_VERSION} payload: {count} files, {size} bytes" +
              (f"; stored in {report['storage']['bytes']} SquashFS bytes" if packed else ""))

    inputs = [sha256(Path(__file__)), sha256(Path(strip_tool)) if strip_tool else None,
              squashfs, [record for _, record in resolved]]
    # J36 stages ARM libraries in lib/ and exposes them via usr/lib -> ../lib.
    # Install the Wine subdirectories there without replacing that alias.
    debian_cache.stage_payload(work / "wine32-staged", inputs, populate, destination,
                               directory_aliases={Path("usr/lib"): Path("lib")})


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--apps-root",required=True,type=Path)
    p.add_argument("--work",required=True,type=Path)
    p.add_argument("--wow64", action="store_true",
                   help="Stage the compressed x86-64 Wine guest and matching i386 PE modules for Box64")
    p.add_argument("--squashfs", action="store_true",
                   help="Store the validated guest in a read-only SquashFS for J36")
    p.add_argument("--jobs", type=int, default=int(os.environ.get("DIAMOND_JOBS") or min(128, os.cpu_count() or 1)))
    args=p.parse_args()
    root=args.apps_root.resolve(strict=True)
    work=args.work.resolve()
    if root==Path("/") or root==Path("/usr") or not root.is_dir() or work.is_relative_to(root):
        p.error("give a separate staging apps tree and transient package cache, never the host root")
    if not 1 <= args.jobs <= 128:
        p.error("--jobs must be in the range 1 through 128")
    if args.wow64:
        stage_wow64(root, work, args.jobs)
    else:
        stage(root, work, squashfs=args.squashfs, jobs=args.jobs)


if __name__=="__main__":
    main()
