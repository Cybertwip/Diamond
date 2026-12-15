#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Build a deterministic ARM/ARM64 initramfs with an optional Diamond dashboard."""
from __future__ import annotations

import argparse
import gzip
import io
import json
import os
import runpy
import stat
import struct
from pathlib import Path

from safe_output import check_output_paths, write_atomic

HERE = Path(__file__).resolve().parent
FONT_LICENSES = [HERE.parent / "j36-ultra/assets/ui" / name for name in ("LICENSE_DEJAVU", "LICENSE_UNIFONT")]
APPLETS = ("sh", "mount", "umount", "cat", "ls", "uname", "sleep", "modprobe",
           "setsid", "switch_root", "dmesg", "readlink", "mkdir", "poweroff", "reboot")
# Keep the original APPLETS list stable: prepare-busybox.py records it in the
# provenance of existing local downloads. These additional links are useful
# at the USB shell; runtime scripts also invoke them through BusyBox directly.
CONSOLE_APPLETS = ("rm", "chmod", "mknod", "ln", "mdev", "stty", "cttyhack", "tail", "head")
# Expose optional diagnostic applets only if the selected BusyBox contains
# the corresponding name. Keep pinned binary/provenance requirements intact.
DIAGNOSTIC_APPLETS = ("ps", "grep", "zcat", "ifconfig", "route", "ping", "nslookup",
                      "sha256sum", "date", "hwclock", "rfkill", "touch", "stat", "df", "sync", "pidof")
APPS_APPLETS = ("awk", "blkid", "cat", "cmp", "find", "grep", "mkdir", "mktemp",
                "mount", "ln", "readlink", "rm", "sha256sum", "sh", "sleep", "sort",
                "stat", "test", "umount")
FULL_RUNTIME_APPLETS = ("timeout", "dd", "tr", "id", "pidof", "chmod", "chown", "sync", "cp", "usleep")
STORAGE_APPLETS = ("awk", "blkid", "cat", "chmod", "chown", "dd", "grep", "id", "mkdir",
                   "mount", "rm", "sha256sum", "stat", "sync", "test", "timeout", "tr", "umount")


def require_apps_applets(binary: bytes) -> None:
    """Offline applet-name check; it does not execute a target binary."""
    missing = [name for name in APPS_APPLETS if b"\0" + name.encode() + b"\0" not in binary]
    if missing:
        raise ValueError("BusyBox lacks required apps mount applet names: " + ", ".join(missing))


def require_full_runtime_applets(binary: bytes) -> None:
    require_apps_applets(binary)
    missing = [name for name in FULL_RUNTIME_APPLETS if b"\0" + name.encode() + b"\0" not in binary]
    if missing:
        raise ValueError("BusyBox lacks required full runtime applet names: " + ", ".join(missing))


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


def pack_initramfs(entries: list[tuple[str, bytes, int]]) -> bytes:
    """Encode a board's ordered entries, the initial console and newc trailer."""
    buf = io.BytesIO()
    for inode, (name, data, mode) in enumerate(entries, 1):
        cpio_entry(buf, name, data, mode, inode)
    cpio_entry(buf, "dev/console", b"", stat.S_IFCHR | 0o600, len(entries) + 1, 5, 1)
    cpio_entry(buf, "TRAILER!!!", b"", 0, len(entries) + 2)
    buf.write(bytes((-buf.tell()) % 512))
    compressed = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=compressed, mtime=0) as zipped:
        zipped.write(buf.getvalue())
    return compressed.getvalue()


def archive_entries(busybox: Path, modules: Path | None, firmware: Path | None,
                    target_helper: Path | None = None,
                    dashboard: Path | None = None,
                    usb_stack: str = "android",
                    apps_config: Path | None = None,
                    bootlog_config: Path | None = None,
                    application_supervisor: Path | None = None,
                    firmware_profile: Path | None = None,
                    storage_profile: Path | None = None,
                    device: Path | None = None,
                    board_drivers: Path | None = None) -> list[tuple[str, bytes, int]]:
    if usb_stack not in ("android", "configfs"):
        raise ValueError("unknown USB gadget stack")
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
    entries["etc"] = b"", stat.S_IFDIR | 0o755
    entries["etc/mdev.conf"] = (HERE / "runtime/mdev.conf").read_bytes(), stat.S_IFREG | 0o644
    entries["init"] = (HERE / "runtime/init").read_bytes(), stat.S_IFREG | 0o755
    entries["sbin/diamond-usb-console"] = (HERE / "runtime/usb-console.sh").read_bytes(), stat.S_IFREG | 0o755
    if usb_stack == "configfs":
        entries["etc"] = b"", stat.S_IFDIR | 0o755
        entries["etc/diamond-usb-stack"] = b"configfs\n", stat.S_IFREG | 0o644
        entries["sbin/diamond-usb-console-mainline"] = (HERE / "runtime/usb-console-mainline.sh").read_bytes(), stat.S_IFREG | 0o755
        entries["sbin/diamond-usb-debug-mode"] = (HERE / "runtime/usb-debug-mode.sh").read_bytes(), stat.S_IFREG | 0o755
        entries["sbin/diamond-usb-mode"] = (HERE / "runtime/usb-mode.sh").read_bytes(), stat.S_IFREG | 0o755
        entries["sbin/diamond-startup-log"] = (HERE / "runtime/startup-log.sh").read_bytes(), stat.S_IFREG | 0o755
        entries["sbin/diamond-persistent-diagnostics"] = (HERE / "runtime/persistent-diagnostics.sh").read_bytes(), stat.S_IFREG | 0o755
    if helper_binary is not None:
        entries["sbin/diamond-target"] = helper_binary, stat.S_IFREG | 0o755
        entries["sbin/diamond-status"] = b"diamond-target", stat.S_IFLNK | 0o777
    if device is not None:
        if helper_binary is None or arch != "arm" or usb_stack != "configfs":
            raise ValueError("Portable device layout checks require the ARM32 mainline target helper")
        from device_profile import load_device, runtime_layout
        model = load_device(device)
        entries["etc/diamond"] = b"", stat.S_IFDIR | 0o755
        entries["etc/diamond/device-layout.json"] = (json.dumps(runtime_layout(model), sort_keys=True) + "\n").encode(), stat.S_IFREG | 0o644
    if bootlog_config is not None:
        if helper_binary is None:
            raise ValueError("Persistent boot-log status requires the matching target helper")
        if bootlog_config.is_symlink() or not bootlog_config.is_file() or bootlog_config.stat().st_size > 8192:
            raise ValueError("boot-log configuration must be a bounded regular JSON file")
        from emmc_bootlog import validate_profile
        config_data = bootlog_config.read_bytes()
        validate_profile(json.loads(config_data))
        entries["etc"] = b"", stat.S_IFDIR | 0o755
        entries["etc/diamond-bootlog.json"] = config_data, stat.S_IFREG | 0o644
    if dashboard is not None:
        dashboard_binary = dashboard.read_bytes()
        if require_static_arm(dashboard_binary, "Diamond dashboard") != arch:
            raise ValueError("Diamond dashboard architecture differs from BusyBox/kernel architecture")
        if arch != "arm":
            raise ValueError("The Alcatel Diamond dashboard build currently requires ARM32")
        if helper_binary is None:
            raise ValueError("Diamond runtime requires the matching diamond-target helper")
        for directory in ("opt", "opt/diamond", "opt/diamond/bin", "storage", "usr", "usr/share",
                          "usr/share/licenses", "usr/share/licenses/diamond"):
            entries[directory] = b"", stat.S_IFDIR | 0o755
        entries["opt/diamond/bin/dashboard"] = dashboard_binary, stat.S_IFREG | 0o755
        entries["sbin/diamond-session"] = (HERE / "runtime/diamond-session.sh").read_bytes(), stat.S_IFREG | 0o755
        for license_file in FONT_LICENSES:
            entries["usr/share/licenses/diamond/" + license_file.name] = license_file.read_bytes(), stat.S_IFREG | 0o644
    if apps_config is not None:
        if dashboard is None or usb_stack != "configfs" or arch != "arm":
            raise ValueError("An apps filesystem requires the mainline ARM32 Diamond runtime")
        require_apps_applets(binary)
        from apps import validate_config
        config_data = apps_config.read_bytes()
        kernel_arch = validate_config(config_data)["architecture"]
        mount_script = (HERE / "runtime/apps-mount.sh").read_bytes()
        if mount_script.count(b"expected_arch=arm\n") != 1:
            raise ValueError("Apps mount script is missing its kernel architecture setting")
        mount_script = mount_script.replace(b"expected_arch=arm\n", f"expected_arch={kernel_arch}\n".encode())
        entries["etc/diamond-ctw-arch"] = kernel_arch.encode(), stat.S_IFREG | 0o444
        entries["etc/diamond-apps.conf"] = config_data, stat.S_IFREG | 0o644
        entries["sbin/diamond-apps-mount"] = mount_script, stat.S_IFREG | 0o755
    if storage_profile is not None or application_supervisor is not None:
        if application_supervisor is not None:
            require_full_runtime_applets(binary)
        else:
            missing = [name for name in STORAGE_APPLETS if b"\0" + name.encode() + b"\0" not in binary]
            if missing:
                raise ValueError("BusyBox lacks required storage applets: " + ", ".join(missing))
        if dashboard is None or helper_binary is None or arch != "arm" or usb_stack != "configfs":
            raise ValueError("Persistent storage requires the mainline ARM32 Diamond runtime")
        profiles = [("storage-profile.conf", storage_profile)]
        if application_supervisor is not None:
            profiles.append(("firmware-profile.conf", firmware_profile))
        entries["etc/diamond"] = b"", stat.S_IFDIR | 0o755
        for name, path in profiles:
            if path is None or path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= 8192:
                raise ValueError("Full runtime requires bounded capture profiles: " + name)
            data = path.read_bytes()
            if b"\x00" in data or any(c > 127 for c in data):
                raise ValueError("Capture profile is not ASCII data")
            entries["etc/diamond/" + name] = data, stat.S_IFREG | 0o644
        entries["sbin/diamond-storage"] = (HERE / "runtime/diamond-storage.sh").read_bytes(), stat.S_IFREG | 0o755
    if application_supervisor is not None:
        if apps_config is None or helper_binary is None or arch != "arm" or usb_stack != "configfs":
            raise ValueError("The application supervisor requires the verified mainline ARM32 apps runtime")
        supervisor = application_supervisor.read_bytes()
        if require_static_arm(supervisor, "Application supervisor") != arch:
            raise ValueError("Application supervisor architecture differs from BusyBox")
        entries["sbin/diamond-app"] = (HERE / "runtime/diamond-app.sh").read_bytes(), stat.S_IFREG | 0o755
        entries["sbin/diamond-diagnostics"] = (b"#!/bin/sh\nexec /sbin/diamond-app service diamond-diagnostics \"$@\"\n", stat.S_IFREG | 0o755)
        # These programs are ARMhf userspace binaries in the verified apps
        # filesystem, not necessarily compiled BusyBox applets.
        for utility in ("ip", "iw", "qrtr-lookup"):
            entries["sbin/" + utility] = (f'#!/bin/sh\nexec /sbin/diamond-app service {utility} "$@"\n'.encode(), stat.S_IFREG | 0o755)
        for name in ("diamond-firmware", "diamond-services", "diamond-volume"):
            entries["sbin/" + name] = (HERE / "runtime" / (name + ".sh")).read_bytes(), stat.S_IFREG | 0o755
        entries["etc/diamond-application-runtime"] = b"full-v1\n", stat.S_IFREG | 0o644
        # Add only a tiny BusyBox-shell companion. The ARMhf 7-Zip executable
        # lives on the verified apps volume and is not a BusyBox applet.
        tool = (b'#!/bin/sh\n'
                b'archive_tool=/opt/diamond/runtime/usr/bin/7zz\n'
                b'[ -x "$archive_tool" ] || { echo "7-Zip apps volume is unavailable." >&2; exit 127; }\n'
                b'exec "$archive_tool" "$@"\n')
        entries["bin/7zz"] = tool, stat.S_IFREG | 0o755
        entries["bin/7z"] = b"7zz", stat.S_IFLNK | 0o777
        # Ordinary shell power commands use the same typed kernel action as
        # the menu. BusyBox poweroff otherwise signals our non-BusyBox PID 1.
        for verb in ("poweroff", "reboot"):
            entries["sbin/" + verb] = f'#!/bin/sh\nexec /sbin/diamond-target {verb} "$@"\n'.encode(), stat.S_IFREG | 0o755
    optional_applets = tuple(name for name in DIAGNOSTIC_APPLETS
                             if b"\0" + name.encode() + b"\0" in binary)
    for applet in APPLETS + CONSOLE_APPLETS + optional_applets:
        entries[f"bin/{applet}"] = b"busybox", stat.S_IFLNK | 0o777
    if board_drivers is not None:
        if (usb_stack != "configfs" or dashboard is None or board_drivers.is_symlink()
                or not board_drivers.is_dir()):
            raise ValueError("Board drivers require a real Pixi boot payload directory")
        entries["sbin/diamond-gpu-firmware"] = (HERE / "runtime/diamond-gpu-firmware.sh").read_bytes(), stat.S_IFREG | 0o755
        if version := os.environ.get("DIAMOND_CTW_VERSION"):
            entries["etc/diamond-ctw-version"] = (str(int(version)) + "\n").encode(), stat.S_IFREG | 0o444
            entries["etc/diamond-ctw-components"] = b"1\n", stat.S_IFREG | 0o444
        root = "opt/diamond/drivers"
        entries[root] = b"", stat.S_IFDIR | 0o755
        for path in sorted(board_drivers.rglob("*")):
            name = path.relative_to(board_drivers).as_posix()
            if path.is_symlink() or not (path.is_dir() or path.is_file()):
                raise ValueError(f"Invalid board driver entry: {name}")
            if path.is_dir():
                entries[root + "/" + name] = b"", stat.S_IFDIR | 0o755
            else:
                mode = 0o755 if name.startswith("usr/bin/") else 0o644
                entries[root + "/" + name] = path.read_bytes(), stat.S_IFREG | mode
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
    p.add_argument("--arch", choices=("arm", "arm64"), help="Check the static userspace ABI of BusyBox and its helpers")
    p.add_argument("--modules", type=Path, help="Contents of matching kernel lib/modules (version directories)")
    p.add_argument("--firmware", type=Path, help="Verified device firmware files; upstream donor blobs are never auto-installed")
    p.add_argument("--target-helper", type=Path, help="Static ARM/ARM64 diamond-target helper matching BusyBox and the actual kernel")
    p.add_argument("--dashboard", type=Path, help="Static ARM32 Diamond dashboard built with the alcatel-9006w feature")
    p.add_argument("--apps-config", type=Path, help="Validated read-only apps filesystem contract from this board build")
    p.add_argument("--bootlog-config", type=Path, help="Validated BOOT-tail console-log geometry for diamond-status")
    p.add_argument("--device", type=Path, help="Portable model database for live, read-only GPT validation")
    p.add_argument("--application-supervisor", type=Path, help="Static ARM application/service supervisor")
    p.add_argument("--board-drivers", type=Path, help="Pixi boot firmware and hardware helpers")
    p.add_argument("--firmware-profile", type=Path, help="Capture-bound OEM firmware partition profile")
    p.add_argument("--storage-profile", type=Path, help="Capture-bound existing userdata profile; never formats")
    p.add_argument("--usb-stack", choices=("android", "configfs"), default="android",
                   help="Gadget API selected by the verified kernel build profile")
    p.add_argument("--output", required=True, type=Path)
    args = p.parse_args()
    try:
        check_output_paths([args.output], [path for path in (args.busybox, args.modules, args.firmware,
                           args.target_helper, args.dashboard, args.apps_config, args.bootlog_config,
                           args.application_supervisor, args.board_drivers, args.firmware_profile, args.storage_profile, args.device,
                           HERE / "runtime/init", HERE / "runtime/usb-console.sh",
                           HERE / "runtime/diamond-session.sh", HERE / "runtime/usb-console-mainline.sh", HERE / "runtime/usb-mode.sh", HERE / "runtime/usb-debug-mode.sh",
                           HERE / "runtime/apps-mount.sh", HERE / "runtime/startup-log.sh", HERE / "runtime/persistent-diagnostics.sh",
                           HERE / "runtime/mdev.conf") if path is not None] + (FONT_LICENSES if args.dashboard else []))
        arch = require_static_arm(args.busybox.read_bytes())
        if args.arch and args.arch != arch:
            raise ValueError(f"BusyBox architecture {arch} differs from requested {args.arch}")
        entries = archive_entries(args.busybox, args.modules, args.firmware, args.target_helper, args.dashboard, args.usb_stack, args.apps_config, args.bootlog_config,
                                  args.application_supervisor, args.firmware_profile, args.storage_profile, args.device, args.board_drivers)
        if args.dashboard and args.usb_stack == "configfs":
            vault = runpy.run_path(str(HERE.parent / "vault/build.py"))["client"]()
            require_static_arm(vault, "Diamond Vault")
            entries.append(("opt/diamond/bin/diamond-vault", vault, stat.S_IFREG | 0o755))
        write_atomic(args.output, pack_initramfs(entries))
        kind = "Diamond UI with USB console" if args.dashboard else "diagnostic init"
        print(f"Created {args.output}: {arch} {kind}, {len(entries)} entries")
        return 0
    except (OSError, ValueError) as exc:
        p.exit(1, f"initramfs build failed: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
