#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Build a deterministic ARM/ARM64 diagnostic initramfs from a static BusyBox."""
from __future__ import annotations

import argparse
import gzip
import io
import os
import stat
import struct
from pathlib import Path

from safe_output import check_output_paths, write_atomic

HERE = Path(__file__).resolve().parent
APPLETS = ("sh", "mount", "umount", "cat", "ls", "uname", "sleep", "modprobe",
           "setsid", "switch_root", "dmesg", "readlink", "mkdir", "poweroff", "reboot")
# Keep the original APPLETS list stable: prepare-busybox.py records it in the
# provenance of existing local downloads. These additional links are useful
# at the USB shell; runtime scripts also invoke them through BusyBox directly.
CONSOLE_APPLETS = ("rm", "chmod", "mknod", "ln", "mdev", "stty", "cttyhack", "tail")


def require_static_arm(data: bytes, label: str = "BusyBox") -> str:
    if len(data) < 64 or data[:4] != b"\x7fELF" or data[5] != 1:
        raise ValueError(f"{label} must be a little-endian ARM/ARM64 ELF executable")
    if struct.unpack_from("<H", data, 16)[0] not in (2, 3):
        raise ValueError(f"{label} ELF must be an executable or static PIE")
    machine = struct.unpack_from("<H", data, 18)[0]
    if data[4] == 2 and machine == 183:
        arch = "arm64"
        phoff = struct.unpack_from("<Q", data, 32)[0]
        phsize, phnum = struct.unpack_from("<HH", data, 54)
        required_size = 56
    elif data[4] == 1 and machine == 40:
        arch = "arm"
        phoff = struct.unpack_from("<I", data, 28)[0]
        phsize, phnum = struct.unpack_from("<HH", data, 42)
        required_size = 32
    else:
        raise ValueError(f"{label} ELF must identify ARM or ARM64")
    if not phnum or phsize < required_size or phnum > 65535 or phoff + phsize * phnum > len(data):
        raise ValueError(f"{label} ELF program headers are invalid")
    loadable = False
    for index in range(phnum):
        kind = struct.unpack_from("<I", data, phoff + index * phsize)[0]
        if kind == 3:
            raise ValueError(f"{label} has PT_INTERP; supply a statically linked build")
        loadable = loadable or kind == 1
    if not loadable:
        raise ValueError(f"{label} ELF has no loadable segments")
    return arch


def cpio_entry(stream, name: str, content: bytes, mode: int, inode: int,
               rdevmajor: int = 0, rdevminor: int = 0) -> None:
    encoded = name.encode("utf-8") + b"\0"
    fields = (inode, mode, 0, 0, 1, 0, len(content), 0, 0, rdevmajor, rdevminor, len(encoded), 0)
    header = b"070701" + b"".join(f"{value:08x}".encode("ascii") for value in fields)
    stream.write(header + encoded)
    stream.write(bytes((-len(header) - len(encoded)) % 4))
    stream.write(content)
    stream.write(bytes((-len(content)) % 4))


def archive_entries(busybox: Path, modules: Path | None, firmware: Path | None,
                    target_helper: Path | None = None) -> list[tuple[str, bytes, int]]:
    binary = busybox.read_bytes()
    arch = require_static_arm(binary)
    helper_binary = None
    if target_helper is not None:
        if not target_helper.is_file():
            raise ValueError(f"target helper is not a regular file: {target_helper}")
        helper_binary = target_helper.read_bytes()
        helper_arch = require_static_arm(helper_binary, "Target helper")
        if helper_arch != arch:
            raise ValueError(f"target helper architecture {helper_arch} differs from BusyBox architecture {arch}")
    entries = {name: (b"", stat.S_IFDIR | mode) for name, mode in (
        ("bin", 0o755), ("sbin", 0o755), ("dev", 0o755), ("proc", 0o755), ("sys", 0o755),
        ("run", 0o755), ("tmp", 0o1777), ("newroot", 0o755), ("lib", 0o755),
        ("lib/modules", 0o755), ("lib/firmware", 0o755))}
    entries["bin/busybox"] = binary, stat.S_IFREG | 0o755
    entries["init"] = (HERE / "runtime/init").read_bytes(), stat.S_IFREG | 0o755
    entries["sbin/mixos-usb-console"] = (HERE / "runtime/usb-console.sh").read_bytes(), stat.S_IFREG | 0o755
    if helper_binary is not None:
        entries["sbin/mixos-target"] = helper_binary, stat.S_IFREG | 0o755
    for applet in APPLETS + CONSOLE_APPLETS:
        entries[f"bin/{applet}"] = b"busybox", stat.S_IFLNK | 0o777
    for source, dest in ((modules, "lib/modules"), (firmware, "lib/firmware")):
        if source is None:
            continue
        source = source.resolve(strict=True)
        if not source.is_dir():
            raise ValueError(f"not a directory: {source}")
        for path in sorted(source.rglob("*")):
            target = (Path(dest) / path.relative_to(source)).as_posix()
            if path.is_symlink():
                link = os.readlink(path)
                # modules_install's source/build links point at the build host;
                # they are not runtime assets and must not enter the ramdisk.
                if path.name in ("source", "build") or link.startswith("/") or ".." in Path(link).parts:
                    continue
                entries[target] = link.encode(), stat.S_IFLNK | 0o777
            elif path.is_dir():
                entries[target] = b"", stat.S_IFDIR | 0o755
            elif path.is_file():
                entries[target] = path.read_bytes(), stat.S_IFREG | (path.stat().st_mode & 0o777)
            else:
                raise ValueError(f"unsupported runtime file type: {path}")
    return [(name, data, mode) for name, (data, mode) in sorted(entries.items())]


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--busybox", required=True, type=Path)
    p.add_argument("--arch", choices=("arm", "arm64"), help="Check BusyBox against the actual device kernel architecture")
    p.add_argument("--modules", type=Path, help="Contents of matching kernel lib/modules (version directories)")
    p.add_argument("--firmware", type=Path, help="Verified device firmware files; upstream donor blobs are never auto-installed")
    p.add_argument("--target-helper", type=Path, help="Static ARM/ARM64 mixos-target helper matching BusyBox and the actual kernel")
    p.add_argument("--output", required=True, type=Path)
    args = p.parse_args()
    try:
        check_output_paths([args.output], [path for path in (args.busybox, args.modules, args.firmware,
                           args.target_helper, HERE / "runtime/init", HERE / "runtime/usb-console.sh") if path is not None])
        arch = require_static_arm(args.busybox.read_bytes())
        if args.arch and args.arch != arch:
            raise ValueError(f"BusyBox architecture {arch} differs from requested {args.arch}")
        entries = archive_entries(args.busybox, args.modules, args.firmware, args.target_helper)
        buf = io.BytesIO()
        for inode, (name, data, mode) in enumerate(entries, 1):
            cpio_entry(buf, name, data, mode, inode)
        cpio_entry(buf, "dev/console", b"", stat.S_IFCHR | 0o600, len(entries) + 1, 5, 1)
        cpio_entry(buf, "TRAILER!!!", b"", 0, len(entries) + 2)
        buf.write(bytes((-buf.tell()) % 512))
        compressed = io.BytesIO()
        with gzip.GzipFile(filename="", mode="wb", fileobj=compressed, mtime=0) as zipped:
            zipped.write(buf.getvalue())
        write_atomic(args.output, compressed.getvalue())
        print(f"Created {args.output}: {arch} diagnostic init, {len(entries)} entries")
        return 0
    except (OSError, ValueError) as exc:
        p.exit(1, f"initramfs build failed: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
