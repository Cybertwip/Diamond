# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Map Diamond apps image blocks to their files without mounting the filesystem."""
from __future__ import annotations

from collections import Counter, defaultdict
import os
from pathlib import Path
import shutil
import stat
import struct
import subprocess


# Paths are relative to the tablet runtime. A license or icon alone must
# never be identified as the app that it mentions.
PROGRAMS = {
    "opt/diamond/bin/diamond-camera.py": "Camera",
    "opt/diamond/libexec/alice.py": "Alice (SMS)",
    "opt/diamond/libexec/phone.py": "Phone",
    "opt/diamond/libexec/wifi_service.py": "Wi-Fi",
    "opt/diamond-apk/share/apk-starter/aurora.apk": "Aurora Store",
    "opt/diamond-apk/bin/diamond-box86": "Windows",
    "opt/diamond-apk/bin/diamond-virtua": "Virtua",
    "usr/bin/diamond-windows": "Windows",
    "usr/bin/7zz": "7-Zip",
    "usr/bin/box64": "Box64",
    "usr/bin/box86": "Box86",
    "usr/bin/diamond-app-input": "Diamond input",
    "usr/bin/diamond-music": "Music",
    "usr/bin/diamond-ota": "Diamond updater",
    "usr/bin/diamond-video": "Video",
    "usr/bin/ffplay": "FFplay",
    "usr/bin/neogeo": "NeoGeo",
    "usr/bin/openxcloud": "OpenXCloud",
}


def component(name):
    if name == "opt/diamond/bin/diamond-app-supervisor":
        return "Diamond app supervisor"
    if name.startswith("etc/diamond-apps") or name == "etc/diamond-component-content":
        return "Apps inventory"
    path = name.removeprefix("opt/diamond/runtime/")
    if path in PROGRAMS:
        return PROGRAMS[path]
    if path.startswith("opt/diamond/books/"):
        return "Books"
    if path.startswith("opt/diamond-apk/"):
        return "Android runtime"
    if path.startswith(("opt/diamond/licenses/", "opt/diamond/share/licenses/")):
        return "Licenses"
    if path.startswith("opt/diamond/"):
        return "Diamond services"
    if "/wine/" in path:
        return "Wine"
    if path.startswith("usr/lib/python"):
        return "Python"
    if path.startswith("etc/"):
        return "Runtime settings"
    for target in ("arm-linux-gnueabihf", "aarch64-linux-gnu", "i386-linux-gnu", "x86_64-linux-gnu"):
        if path.startswith(f"usr/lib/{target}/"):
            return target + " libraries"
    return "/".join(path.split("/")[:2])


def debugfs_path():
    for prefix in ("/opt/homebrew/opt/e2fsprogs", "/usr/local/opt/e2fsprogs", "/usr", ""):
        if tool := shutil.which(f"{prefix}/sbin/debugfs"):
            return tool
    return shutil.which("debugfs")


def _batch(tool, image, command, inodes):
    # Pass only numeric inode references to debugfs. A filename can contain
    # whitespace or command characters and must never become a command.
    requests = "".join(f"{command} <{number}>\n" for number in inodes)
    result = subprocess.run([tool, "-f", "-", str(image.resolve())], input=requests,
                            capture_output=True, text=True, encoding="utf-8", errors="backslashreplace",
                            env={**os.environ, "LC_ALL": "C"}, check=True)
    replies = result.stdout.split(f"debugfs: {command} <")[1:]
    if len(replies) != len(inodes) or len(result.stderr.splitlines()) > 1:
        raise ValueError(f"Cannot read apps image with debugfs: {result.stderr.strip()}")
    for inode, reply in zip(inodes, replies):
        number, separator, body = reply.partition(">\n")
        if not separator or int(number) != inode:
            raise ValueError("Unexpected debugfs response")
        yield inode, body.strip()


def _regular_files(tool, image):
    directories = {2: ""}
    seen = set()
    files = defaultdict(set)
    while directories:
        current, directories = directories, {}
        seen.update(current)
        for parent, entries in _batch(tool, image, "ls -p", current):
            for entry in entries.splitlines():
                _, inode, mode, _, _, name, size, _ = entry.split("/")
                number = int(inode)
                if not number or name in (".", ".."):
                    continue
                path = current[parent] + name
                if stat.S_ISDIR(int(mode, 8)) and number not in seen:
                    directories[number] = path + "/"
                elif stat.S_ISREG(int(mode, 8)) and int(size):
                    files[number].add(path)
    return files


def image_contents(image: Path, block_size: int):
    """Return labels and example files per CTW position for an ext4 image."""
    with image.open("rb") as source:
        source.seek(1024)
        superblock = source.read(1024)
    if superblock[56:58] != b"\x53\xef" or not int.from_bytes(superblock[:4], "little"):
        return None
    tool = debugfs_path()
    if not tool:
        raise FileNotFoundError("Install e2fsprogs to list the files in each CTW block")
    log_size, = struct.unpack_from("<I", superblock, 24)
    blocks, = struct.unpack_from("<I", superblock, 4)
    if log_size > 6 or not blocks or blocks * (1024 << log_size) > image.stat().st_size:
        raise ValueError("Invalid apps filesystem geometry")
    per_part = block_size // (1024 << log_size)
    files = _regular_files(tool, image)
    labels = defaultdict(set)
    examples = defaultdict(Counter)
    for number, addresses in _batch(tool, image, "blocks", files):
        # Map actual physical addresses, including fragmented files, holes
        # and every hard-link name. Inline symlinks have no data blocks.
        counts = Counter(int(address) // per_part for address in addresses.split())
        for path in sorted(files[number]):
            for index, count in counts.items():
                labels[index].add(component(path))
                examples[index][path] += count
    image_bytes = image.stat().st_size
    if blocks * (1024 << log_size) < image_bytes:
        for index in range(blocks // per_part, (image_bytes + block_size - 1) // block_size):
            labels[index].add("dm-verity tree and padding")
    descriptions = {}
    for index, components in labels.items():
        sample = [path.rsplit("/", 1)[-1] for path, _ in examples[index].most_common(3)]
        descriptions[index] = sorted(components), sample
    return descriptions
