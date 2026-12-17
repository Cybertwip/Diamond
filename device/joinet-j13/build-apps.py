#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Build the J13 ARMv7 application filesystem with the shared tablet runtime."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import shutil
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE.parent / "common"))
import build as pipeline
from build_cache import lock
import tablet_apps

BOARD = json.loads((HERE / "device.json").read_text())
IMAGE = tablet_apps.IMAGE


def build_image(output, cache, jobs):
    receipt, report, _ = tablet_apps.build(
        output, cache, bits=32, jobs=min(jobs, os.cpu_count() or 1))
    if receipt["image_bytes"] > BOARD["storage"]["observed_sizes_kib"]["actd"] * 1024:
        raise ValueError("Tablet apps image exceeds J13 userdata capacity")
    receipt.update(board=BOARD["id"], kernel_sha256=BOARD["boot"]["stock_kernel_sha256"],
                   target_path="/data/diamond/" + IMAGE)
    for name, value in (("apps-image.json", receipt), ("application-runtime.json", report)):
        (output / name).write_text(json.dumps(value, sort_keys=True, indent=2) + "\n")
    # Cross-build the early installer on the Linux worker, beside the apps
    # export. It goes in the ramdisk and never changes the shared apps image.
    sdk = tablet_apps.runtime.prepare_sdk(cache / "tablet-apps/arm/app-runtime")
    subprocess.run([sys.executable, HERE.parent / "j36-ultra/update-key-header.py",
                    output / "update-key.h"], check=True)
    subprocess.run(["arm-linux-gnueabihf-gcc", "-Os", "-Wall", "-Wextra", "-Werror",
                    "-ffunction-sections", "-fdata-sections", "-Wl,--gc-sections", "-static", "-s",
                    "-I", output, HERE / "ctw-main.c", sdk / "usr/lib/arm-linux-gnueabihf/libsodium.a",
                    "-o", output / "diamond-update"], check=True)
    (output / "update-key.h").unlink()
    subprocess.run(["arm-linux-gnueabihf-gcc", "-Os", "-Wall", "-Wextra", "-Werror",
                    "-ffunction-sections", "-fdata-sections", "-Wl,--gc-sections", "-static", "-s",
                    HERE.parent / "common/debug-transfer.c", sdk / "usr/lib/arm-linux-gnueabihf/libsodium.a",
                    "-o", output / "diamond-debug-transfer"], check=True)
    shutil.copyfile(sdk / "usr/share/doc/libsodium-dev/copyright", output / "libsodium-copyright")
    pipeline.write_checksums(output)


def verify(directory):
    pipeline.verify_checksums(directory, required=(IMAGE, "apps-image.json", "application-runtime.json"))
    info = json.loads((directory / "apps-image.json").read_text())
    runtime = json.loads((directory / "application-runtime.json").read_text())
    if (info["board"] != BOARD["id"] or info["architecture"] != "arm"
            or info["image_sha256"] != pipeline.sha256(directory / IMAGE)
            or info["kernel_sha256"] != BOARD["boot"]["stock_kernel_sha256"]
            or info["e2fsck"] != "passed" or runtime["architecture"] != "armhf"
            or info["runtime_sha256"] != runtime["runtime_sha256"]
            or info["executables"] != {tablet_apps.SUPERVISOR: runtime["supervisor_sha256"]}):
        raise ValueError("J13 apps image does not match the selected ARMv7 build")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--worker", action="store_true")
    parser.add_argument("--jobs", type=int, default=pipeline.default_jobs(BOARD["id"]))
    parser.add_argument("--cache", type=Path, default=ROOT / "build/stage/diamond/shared-build-cache/arm")
    args = parser.parse_args()
    if not 1 <= args.jobs <= pipeline.DEFAULT_MAX_JOBS:
        parser.error("invalid job count")
    stage = args.stage.resolve()
    if (args.output.is_symlink() or (not args.worker and args.output.resolve() != stage / "apps")
            or (args.worker and args.output.exists())):
        parser.error("expected a private worker export or the J13 stage apps directory")
    stage.mkdir(parents=True, exist_ok=True)
    with lock(stage / "apps.lock"):
        if args.worker:
            build_image(args.output, args.cache, args.jobs)
            return
        with tempfile.TemporaryDirectory(prefix="apps-build-", dir=stage) as tmp:
            output = Path(tmp)
            if platform.system() == "Darwin":
                args.target, args.architecture, args.kernel_work = BOARD["id"], 32, None
                args.vm = pipeline.selected_environment(args.target, "VM", "diamond")
                if not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9-]{0,62}", args.vm):
                    parser.error("invalid Multipass instance name")
                args.stage = stage
                args.work_root = ROOT / "build/stage/diamond"
                pipeline.mac_build(args, output)
            elif platform.system() == "Linux":
                build_image(output, args.cache, args.jobs)
            else:
                parser.error("build the apps filesystem on Linux or macOS with Multipass")
            verify(output)
            pipeline.publish(output, args.output, stage)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError, subprocess.CalledProcessError) as exc:
        sys.exit(f"J13 apps build failed: {exc}")
