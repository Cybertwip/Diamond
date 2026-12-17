# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Isolated ARMhf SD formatter and optional userspace ext4 reader for touch devices."""
import hashlib
import io
from pathlib import Path, PurePosixPath
import subprocess
import tarfile
import tempfile
import urllib.error
import urllib.request


# Debian trixie armhf package hashes from signed Packages indexes. Keep the
# loader and its dependencies together, independent of apps and vendor Bionic.
PACKAGES = {
    "e/e2fsprogs/e2fsprogs_1.47.2-3+b12": ("5fb2e333d5fc2c4fdc45318124c52c1d39013a9f9714496e60abfc9a85e2d1ce",
        {"mke2fs": "mke2fs", "mke2fs.conf": "mke2fs.conf", "e2fsck": "e2fsck"}),
    "e/e2fsprogs/fuse2fs_1.47.2-3+b12": ("80aba35501237181748681a851841be7e016fe4b57e03d5eda292b4c4d05055c",
        {"fuse2fs": "fuse2fs"}),
    "e/e2fsprogs/libext2fs2t64_1.47.2-3+b12": ("c29e2ea1ba6db003466fe51c8388ec7ad1d7ea9a9501072161facd5cdd87ed8c",
        {"libext2fs.so.2.4": "libext2fs.so.2", "libe2p.so.2.3": "libe2p.so.2"}),
    "e/e2fsprogs/libcom-err2_1.47.2-3+b12": ("684cf84d3c6d5da50952119aaeaa1be1a853d8de794589d8313a0680dd683f24",
        {"libcom_err.so.2.1": "libcom_err.so.2"}),
    "f/fuse3/libfuse3-4_3.17.2-3": ("82e7d6f6bce3d209f993aec8023518082fc272e95479bebcc8d5bafde2af4f49",
        {"libfuse3.so.3.17.2": "libfuse3.so.4"}),
    "g/glibc/libc6_2.41-12+deb13u5": ("2061abc005d078226a3be33e11e2e422f712827833eedd81fae55b203f792604",
        {"ld-linux-armhf.so.3": "ld-linux-armhf.so.3", "libc.so.6": "libc.so.6"}),
    "u/util-linux/libblkid1_2.41.5-0+deb13u1": ("6372515565c97d522eed8e732e70b58501e27ca626b29fcdbcccc9ac0fbb6142",
        {"libblkid.so.1.1.0": "libblkid.so.1"}),
    "u/util-linux/libuuid1_2.41.5-0+deb13u1": ("a33526c90db21b85b700d72a979dac8c515449fe0f621b0bf76ed112aa60a397",
        {"libuuid.so.1.3.0": "libuuid.so.1"}),
}


def package(cache: Path, path: str, digest: str) -> Path:
    archive = cache / Path(path).name
    if archive.is_symlink():
        raise ValueError(f"Unexpected link in SD tool cache: {archive}")
    if not archive.exists():
        with tempfile.NamedTemporaryFile(dir=cache) as tmp:
            for base in ("https://deb.debian.org/debian/", "https://snapshot.debian.org/archive/debian/20261214T000000Z/"):
                try:
                    with urllib.request.urlopen(base + path, timeout=90) as response:
                        data = response.read(4 << 20)
                    if hashlib.sha256(data).hexdigest() == digest:
                        tmp.write(data)
                        tmp.flush()
                        try:
                            archive.hardlink_to(tmp.name)
                        except FileExistsError:
                            pass  # Another build won the race. Verify its bytes below.
                        break
                except urllib.error.URLError:
                    continue
    if not archive.is_file() or hashlib.sha256(archive.read_bytes()).hexdigest() != digest:
        raise ValueError(f"Missing or mismatched SD input: {archive.name}")
    return archive


def files(stage: Path, *, fuse=True) -> dict[str, bytes]:
    cache = stage / "card-debs"
    cache.mkdir(parents=True, exist_ok=True)
    result = {}
    for stem, (digest, names) in PACKAGES.items():
        if not fuse and "fuse" in stem:
            continue
        archive = package(cache, f"pool/main/{stem}_armhf.deb", digest)
        data = subprocess.check_output(["ar", "-p", archive, "data.tar.xz"])
        pkg = archive.name.split("_")[0]
        sources = {**names, "copyright": f"{pkg}.copyright"}
        if not fuse:
            sources.pop("e2fsck", None)
        with tarfile.open(fileobj=io.BytesIO(data), mode="r|xz") as tar:
            for member in tar:
                name = PurePosixPath(member.name).name
                if member.isfile() and name in sources:
                    result["sd/" + sources.pop(name)] = tar.extractfile(member).read()
        if sources:
            raise ValueError(f"Missing {list(sources)} in {archive.name}")
    return result
