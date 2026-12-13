#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Opt-in, build-time staging of the signed Debian i386 Wine guest.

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
MAX_BYTES = 1024**3
MAX_FILES = 20000


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def call(command, capture=False):
    return subprocess.run(command, check=True, text=True,
                          stdout=subprocess.PIPE if capture else None).stdout


def package_options(work):
    for directory in ("lists/partial", "archives/partial", "cache", "log"):
        (work / directory).mkdir(parents=True, exist_ok=True)
    status = work / "status"
    status.write_text("")
    sources = work / "sources.list"
    sources.write_text("".join(f"deb [arch=i386 signed-by={KEY}] {repo}\n" for repo in SOURCES))
    settings = [
        "APT::Architecture=i386", "APT::Architectures=i386", "Dir::Etc::sourceparts=-",
        f"Dir::Etc::sourcelist={sources}", f"Dir::State::lists={work/'lists'}",
        f"Dir::State::status={status}", f"Dir::Cache={work/'cache'}",
        f"Dir::Cache::archives={work/'archives'}", f"Dir::Log={work/'log'}",
        f"APT::Sandbox::User={pwd.getpwuid(os.getuid()).pw_name}",
        "Debug::NoLocking=true", "Acquire::Languages=none",
        "APT::Get::AllowUnauthenticated=false", "Acquire::AllowInsecureRepositories=false",
    ]
    return [item for setting in settings for item in ("-o",setting)]


def packages(work):
    if not KEY.is_file() or KEY.is_symlink() or sha256(KEY) != KEY_SHA256:
        raise ValueError("Bundled Debian archive key did not verify")
    request = f"wine32={WINE_VERSION}"
    with lock(work / ".download.lock"):
        return debian_cache.resolve(work, work / "archives", arch="i386", packages=[request],
                                    sources=SOURCES, keyring_sha256=KEY_SHA256,
                                    fetch=lambda: _download(work, request))


def _download(work, request):
    opts = package_options(work)
    common = ["apt-get", *opts]
    call([*common,"update"])
    selected = re.findall(r"^Inst ([a-z0-9][a-z0-9+.:\-]*) \(([^ ]+) ",
                          call([*common,"--simulate","--no-install-recommends","-y","install",request],capture=True),re.M)
    expected = {(name.partition(":")[0],version) for name,version in selected}
    if not (0 < len(expected) <= 512 and {("wine32",WINE_VERSION),("libwine",WINE_VERSION)} <= expected):
        raise ValueError("APT did not resolve the paired Wine32/libwine release")
    index = call(["apt-cache",*opts,"show",*[f"{name}={version}" for name,version in sorted(expected)]],capture=True)
    hashes = {}
    for record in index.split("\n\n"):
        values = dict(line.split(": ",1) for line in record.splitlines()
                      if line.startswith(("Package: ", "Version: ", "Architecture: ", "SHA256: ")))
        if values.get("Architecture") in ("i386","all") and re.fullmatch(r"[a-f0-9]{64}",values.get("SHA256","")):
            hashes[(values["Package"],values["Version"],values["Architecture"])] = values["SHA256"]
    if not all((name,version,"i386") in hashes or (name,version,"all") in hashes for name,version in expected):
        raise ValueError("Wine dependencies missing from the signed Debian index")
    call([*common,"--download-only","--no-install-recommends","-y","install",request])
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
    with path.open("rb") as stream:
        header = stream.read(52)
    if (len(header)!=52 or header[:7]!=b"\x7fELF\x01\x01\x01" or
            struct.unpack_from("<H",header,16)[0] not in (2,3) or
            struct.unpack_from("<H",header,18)[0]!=machine or
            machine==40 and not struct.unpack_from("<I",header,36)[0]&0x400):
        raise ValueError(f"Wrong executable architecture: {path}")


def copy_guest(source, staged):
    roots = tuple(PurePosixPath(p) for p in TREES)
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
                if total>MAX_BYTES: raise ValueError("Wine guest exceeds 1 GiB")
                shutil.copyfile(path,target)
                target.chmod(0o755 if info.st_mode&0o111 else 0o644)
            elif stat.S_ISLNK(info.st_mode):
                link = path.readlink()
                if link.is_absolute():
                    name = PurePosixPath(str(link).lstrip("/"))
                    if name.is_relative_to("lib/i386-linux-gnu"):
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


def verify_guest(staged):
    libraries, objects = set(), []
    for tree in TREES[:2]:
        for path in (staged / tree).rglob("*"):
            if path.is_symlink() and path.is_file():
                libraries.add(path.name)
            elif path.is_file():
                with path.open("rb") as stream:
                    is_elf = stream.read(4) == b"\x7fELF"
                if is_elf:
                    elf(path,3)
                    libraries.add(path.name)
                    objects.append(path)
    for name in ("usr/lib/wine/wine","usr/lib/wine/wineserver32",
                 "usr/lib/i386-linux-gnu/wine/i386-unix/ntdll.so"):
        elf(staged/name,3)
    with (staged/"usr/lib/i386-linux-gnu/wine/i386-windows/kernel32.dll").open("rb") as dll:
        if dll.read(2)!=b"MZ":
            raise ValueError("Wine core PE DLL is missing")
    for path in objects:
        needed = re.findall(r"\(NEEDED\).*?\[([^\]]+)\]",call(["readelf","-dW",str(path)],capture=True))
        missing = set(needed) - libraries
        if missing:
            raise ValueError(f"Unresolved Wine32 dependencies in {path.relative_to(staged)}: {', '.join(sorted(missing))}")
    return len(objects)


def create_squashfs(staged, work, jobs):
    # Pack only runtime directories. Notices and receipts remain accessible
    # without opening a guest filesystem. All guest files were already checked.
    packed = work / "wine32-runtime.squashfs"
    call(["mksquashfs", str(staged), str(packed), "-noappend", "-no-recovery",
          "-all-root", "-no-xattrs", "-comp", "zstd", "-Xcompression-level", "10",
          "-b", "131072", "-processors", str(jobs), "-no-progress", "-quiet"])
    if not packed.is_file() or not 0 < packed.stat().st_size <= MAX_BYTES:
        raise ValueError("Invalid Wine32 SquashFS size")
    return packed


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

    def populate(staged, temp):
        raw = temp/"raw"
        for path,_ in resolved:
            call(["dpkg-deb","--extract",str(path),str(raw)])
        count,size = copy_guest(raw,staged)
        elf_count=verify_guest(staged)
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

    inputs = [sha256(Path(__file__)), squashfs, [record for _, record in resolved]]
    # J36 stages ARM libraries in lib/ and exposes them via usr/lib -> ../lib.
    # Install the Wine subdirectories there without replacing that alias.
    debian_cache.stage_payload(work / "wine32-staged", inputs, populate, destination,
                               directory_aliases={Path("usr/lib"): Path("lib")})


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--apps-root",required=True,type=Path)
    p.add_argument("--work",required=True,type=Path)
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
    stage(root,work,squashfs=args.squashfs,jobs=args.jobs)


if __name__=="__main__":
    main()
