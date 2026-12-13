#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Pack the static J13 ARMv7 runtime for a board-matched Actions kernel."""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import stat
import sys

HERE = Path(__file__).resolve().parent
PIXI = HERE.parent / "alcatel-9006w"
sys.path.insert(0, str(PIXI))
from safe_output import check_output_paths, write_atomic


def shared(name: str):
    spec = importlib.util.spec_from_file_location(name, PIXI / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cpio = shared("build-initramfs")
ui = shared("build-diamond-ui")
busybox = shared("prepare-busybox")
APPLETS = ("sh", "mount", "mkdir", "mdev", "sleep")


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def regular(path: Path, limit: int) -> bytes:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= limit:
        raise ValueError(f"expected a bounded regular file at {path}")
    return path.read_bytes()


def entries(stage: Path) -> list[tuple[str, bytes, int]]:
    binary = regular(stage / "busybox", busybox.MAX_BINARY_BYTES)
    busybox.validate_binary(binary, "arm", busybox.OFFICIAL)
    helper = regular(stage / "diamond-target", 16 * 1024 * 1024)
    if cpio.require_static_arm(helper, "diamond-target") != "arm" or any(
            token not in helper for token in (b"joinet-j13", b"watch-radio")):
        raise ValueError("diamond-target must be the static J13 ARM32 helper")
    dashboard = regular(stage / "dashboard", ui.MAX_BINARY)
    ui.validate_dashboard_elf(dashboard)
    receipt = json.loads(regular(stage / "dashboard.json", 2 * 1024 * 1024))
    if (not isinstance(receipt, dict) or receipt.get("feature") != "joinet-j13"
            or receipt.get("sha256") != digest(dashboard) or b"Joinet J13" not in dashboard):
        raise ValueError("dashboard and Joinet J13 build receipt do not match")

    files = {name: (b"", stat.S_IFDIR | 0o755) for name in (
        "bin", "dev", "etc", "opt", "opt/diamond", "opt/diamond/bin", "proc", "run",
        "sbin", "storage", "sys", "tmp", "usr", "usr/share", "usr/share/licenses",
        "usr/share/licenses/diamond")}
    files["init"] = (HERE / "runtime/init").read_bytes(), stat.S_IFREG | 0o755
    files["bin/busybox"] = binary, stat.S_IFREG | 0o755
    for applet in APPLETS:
        files["bin/" + applet] = b"busybox", stat.S_IFLNK | 0o777
    files["sbin/diamond-target"] = helper, stat.S_IFREG | 0o755
    files["opt/diamond/bin/dashboard"] = dashboard, stat.S_IFREG | 0o755
    files["etc/mdev.conf"] = (PIXI / "runtime/mdev.conf").read_bytes(), stat.S_IFREG | 0o644
    files["storage/Device"] = b"/run/Device", stat.S_IFLNK | 0o777
    for license_file in cpio.FONT_LICENSES:
        files["usr/share/licenses/diamond/" + license_file.name] = license_file.read_bytes(), stat.S_IFREG | 0o644
    return [(name, data, mode) for name, (data, mode) in sorted(files.items())]


def build(stage: Path, output: Path) -> dict:
    report = output.with_name(output.name + ".json")
    check_output_paths([output, report], [stage, HERE.parent, *cpio.FONT_LICENSES])
    content = entries(stage)
    data = cpio.pack_initramfs(content)
    metadata = {
        "schema": "diamond.j13-initramfs.v1", "board": "joinet-j13", "architecture": "arm",
        "format": "newc+gzip", "size_bytes": len(data), "sha256": digest(data),
        "storage": "ram", "kernel_included": False, "hardware_tested": False, "flash_enabled": False,
        "files": {name: digest(blob) for name, blob, mode in content if stat.S_ISREG(mode)},
    }
    write_atomic(output, data)
    write_atomic(report, (json.dumps(metadata, sort_keys=True, indent=2) + "\n").encode())
    return metadata


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        metadata = build(args.stage, args.output)
    except (OSError, ValueError) as error:
        parser.exit(1, f"J13 ramdisk build failed: {error}\n")
    print(f"Built {args.output} ({metadata['size_bytes']} bytes, SHA256 {metadata['sha256']})")


if __name__ == "__main__":
    main()
