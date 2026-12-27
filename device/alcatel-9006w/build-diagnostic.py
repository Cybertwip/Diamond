#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Build the explicitly selected stock-kernel USB recovery and log reader.

Normal `make alcatel-pixi7` remains the shared source-built Diamond target.
This separate package reuses only this tablet's validated original stock
kernel/QCDT, builds the current BusyBox shell and diamond-status helper, and
preserves the final 2 MiB of BOOT when flashed through the diagnostic action.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from boot_image import align, parse_stock
from gpt import load_capture

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
COMMON = REPO / "device/common"
sys.path.insert(0, str(COMMON))
import host_tools
import release_package

STOCK_BOOT_SHA256 = "3ef71674442952d1b7ad1725debec3769406c3edfa9662206b02479d297fce90"
PROGRAMMER_SHA256 = "9da07dbe925d832a93a9aae02b7a3f1837adce443f8af4833d38d65c606c74c4"
RESERVED_TAIL_BYTES = 2 * 1024 * 1024
PACKAGE_NAME = "alcatel-pixi7-diagnostic"


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def shared_publication_helpers():
    # Reuse the normal pipeline's bounded file inventory and transactional
    # publication; importing the module does not launch a VM or build a kernel.
    spec = importlib.util.spec_from_file_location("diamond_shared_diagnostic_publication", COMMON / "build.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.write_checksums, module.verify_checksums


def validate_original_capture(path: Path) -> tuple[dict, Path, bytes, dict]:
    capture = load_capture(path)
    stock_path = path.parent / capture["boot"]["filename"]
    stock = stock_path.read_bytes()
    if sha256(stock) != STOCK_BOOT_SHA256:
        raise ValueError("diagnostic recovery requires this tablet's original validated stock-boot.img; a current Diamond readback must not replace that backup")
    metadata = parse_stock(stock)
    if metadata["kernel_arch"] != "arm" or metadata["dt_layout"] != "separate-qcdt" or metadata["dt_version"] != 3:
        raise ValueError("diagnostic recovery requires the captured ARM32 stock kernel and separate QCDTv3")
    if capture["boot"]["partition_size_bytes"] <= RESERVED_TAIL_BYTES:
        raise ValueError("BOOT has no image space before the protected log tail")
    return capture, stock_path, stock, metadata


def diagnostic_release(directory: Path, capture: dict, stock: bytes, stock_meta: dict) -> dict:
    image = (directory / "boot.img").read_bytes()
    metadata = parse_stock(image)
    capacity = capture["boot"]["partition_size_bytes"]
    # The image is the exact Android header-declared prefix, never a padded
    # whole-partition dump that could overwrite retained log records.
    declared_size = metadata["dt_offset"] + align(metadata["dt_size"], metadata["page_size"])
    if len(image) != declared_size or len(image) % 512 or len(image) > capacity - RESERVED_TAIL_BYTES:
        raise ValueError("diagnostic boot must be the header-declared image prefix and fit before BOOT's final 2 MiB")
    kernel = stock[stock_meta["page_size"]:stock_meta["page_size"] + stock_meta["kernel_size"]]
    dt = stock[stock_meta["dt_offset"]:stock_meta["dt_offset"] + stock_meta["dt_size"]]
    if (image[metadata["page_size"]:metadata["page_size"] + metadata["kernel_size"]] != kernel or
            image[metadata["dt_offset"]:metadata["dt_offset"] + metadata["dt_size"]] != dt):
        raise ValueError("diagnostic kernel or QCDT differs from the original captured stock components")
    if (metadata["cmdline"] != stock_meta["cmdline"] or
            image[64:576] != stock[64:576] or image[608:1632] != stock[608:1632] or
            "diamond.bootlog_id=" in metadata["cmdline"]):
        raise ValueError("diagnostic recovery must preserve the complete original command line fields without enabling the mainline logger")
    loader = release_package.file_record(directory, "prog_firehose.mbn")
    if loader["sha256"] != PROGRAMMER_SHA256 or capture.get("device", {}).get("programmer_sha256") != PROGRAMMER_SHA256:
        raise ValueError("diagnostic programmer differs from the recorded device capture")
    read_mode = capture.get("device", {}).get("read_mode", "direct")
    if read_mode not in ("direct", "standard"):
        raise ValueError("unsupported captured Firehose read mode")
    loader.update(kind="firehose", read_mode=read_mode)
    boot = capture["boot"]
    record = release_package.image_record(directory, "boot.img", ("boot", boot["start_sector"], boot["num_sectors"]))
    layout = {"disk_guid": capture["disk_guid"], "disk_sectors": capture["disk_sectors"]}
    for side in ("primary", "backup"):
        layout["gpt_" + side] = {key: capture["gpt"][side][key] for key in ("start_sector", "num_sectors", "sha256")}
    manifest = {
        "schema": release_package.SCHEMA, "board": "alcatel-pixi7", "role": "diagnostic",
        "architecture": 32, "kernel_arch": "arm", "kernel_only": False,
        "reserved_boot_tail_bytes": RESERVED_TAIL_BYTES,
        "kernel": {"origin": "captured-stock", "stock_boot_sha256": sha256(stock),
                   "image_sha256": sha256(kernel), "device_tree_sha256": sha256(dt)},
        "images": {"diagnostic": record}, "loader": loader, "layout": layout,
    }
    manifest["release_id"] = sha256(json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode())
    return manifest


def build(args) -> Path:
    args.input_dir = args.input_dir.expanduser().resolve()
    capture_path = (args.capture or args.input_dir / "capture.json").expanduser().resolve(strict=True)
    capture, stock_path, stock, stock_meta = validate_original_capture(capture_path)
    busybox = (args.busybox or args.input_dir / "busybox").expanduser().absolute()
    programmer = HERE / "firehose/prog_firehose.mbn"
    if not programmer.is_file() or programmer.is_symlink() or sha256(programmer.read_bytes()) != PROGRAMMER_SHA256:
        raise ValueError("the recorded Alcatel programmer is missing or changed")
    package_destination = REPO / "build/package/arm" / PACKAGE_NAME
    reports_destination = REPO / "build/stage/reports/arm" / PACKAGE_NAME
    work = REPO / "build/stage" / PACKAGE_NAME
    for destination in (package_destination, reports_destination, work):
        host_tools.checked_directory(destination, REPO)
        resolved = destination.resolve()
        if resolved == capture_path.parent or capture_path.parent in resolved.parents:
            raise ValueError("diagnostic output must not be inside the protected capture directory")
    environment = host_tools.child_environment()
    # This explicit recovery target always builds its own current helper and
    # ramdisk against the validated stock kernel. Normal-build overrides must
    # not silently switch it to a source kernel or an unrelated ramdisk.
    for key in list(environment):
        if key.startswith("ALCATEL_"):
            environment.pop(key)
    runtime_command = [sys.executable, str(HERE / "prepare-busybox.py"), "--arch", "arm",
                       "--stock-boot", str(stock_path), "--output", str(busybox)]
    if busybox.exists() or busybox.is_symlink():
        runtime_command.append("--check-existing")
    subprocess.run(runtime_command, check=True, env=environment)
    host_tools.prepare(repo=REPO, go=args.go)
    from emmc_bootlog import profile_for_capture, validate_profile
    profile = profile_for_capture(capture_path)
    profile["image_role"] = "recovery"
    validate_profile(profile)
    write_checksums, verify_checksums = shared_publication_helpers()
    work.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="build-", dir=work) as temporary:
        temporary = Path(temporary)
        package, reports, stage = (temporary / name for name in ("package", "reports", "stage"))
        package.mkdir(); reports.mkdir(); stage.mkdir()
        profile_path = reports / "diamond-bootlog.json"
        profile_path.write_text(json.dumps(profile, indent=2, sort_keys=True) + "\n")
        subprocess.run([sys.executable, str(HERE / "build.py"), "--input-dir", str(args.input_dir),
                        "--capture", str(capture_path), "--stock-boot", str(stock_path),
                        "--busybox", str(busybox), "--arch", "arm", "--runtime", "diagnostic",
                        "--with-target-tools", "--go", args.go, "--stage", str(stage),
                        "--bootlog-config", str(profile_path), "--output", str(package / "boot.img")],
                       check=True, env=environment)
        shutil.copyfile(programmer, package / "prog_firehose.mbn")
        manifest = diagnostic_release(package, capture, stock, stock_meta)
        (package / "firmware-version.txt").write_text(
            "Diamond Alcatel Pixi7 diagnostic recovery\n"
            "Original captured ARM32 kernel and QCDT; current BusyBox USB shell and diamond-status.\n"
            "Normal Diamond remains the source-built alcatel-pixi7 target.\n"
            f"Protected BOOT log tail: {RESERVED_TAIL_BYTES} bytes\n")
        shutil.move(str(package / "boot.img.json"), str(reports / "boot.img.json"))
        for name in ("driver-config-report.json", "observed-kernel.config"):
            if (stage / name).is_file():
                shutil.copyfile(stage / name, reports / name)
        report = {"schema": "diamond.alcatel.diagnostic-build.v1", "board": "alcatel-pixi7",
                  "role": "diagnostic", "release_id": manifest["release_id"],
                  "capture_sha256": release_package.sha256(capture_path),
                  "stock_boot_sha256": sha256(stock), "bootlog": profile,
                  "boot_image_bytes": manifest["images"]["diagnostic"]["size_bytes"],
                  "maximum_boot_prefix_bytes": capture["boot"]["partition_size_bytes"] - RESERVED_TAIL_BYTES,
                  "device_write_operations": [], "hardware_boot_tested": False}
        (reports / "diagnostic-build.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
        write_checksums(reports)
        manifest["reports_sha256"] = release_package.sha256(reports / "SHA256SUMS")
        (package / "release.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
        write_checksums(package)
        release_package.publish_pair(package, reports, package_destination, reports_destination, work, verify_checksums)
    print("Recovery ready: ./flash alcatel-pixi7 diagnostic --yes --reboot", flush=True)
    print("At the recovered USB shell, run diamond-status to read the saved console log.", flush=True)
    return package_destination


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--architecture", type=int, choices=(32, 64),
                        default=int(os.environ.get("DIAMOND_ARCHITECTURE", os.environ.get("ARCHITECTURE", "32"))))
    parser.add_argument("--input-dir", type=Path, default=Path(os.environ.get("ALCATEL_INPUT_DIR", REPO / "firmware/alcatel-9006w")))
    parser.add_argument("--capture", type=Path, default=Path(os.environ["ALCATEL_CAPTURE"]) if os.environ.get("ALCATEL_CAPTURE") else None)
    parser.add_argument("--busybox", type=Path, default=Path(os.environ["ALCATEL_BUSYBOX"]) if os.environ.get("ALCATEL_BUSYBOX") else None)
    parser.add_argument("--go", default=os.environ.get("GO", "go"))
    args = parser.parse_args(argv)
    if args.architecture != 32:
        parser.error("the measured stock diagnostic kernel supports --architecture 32 only")
    try:
        build(args)
        return 0
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        print(f"Alcatel diagnostic build failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
