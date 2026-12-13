#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Build the J13 ARMv7 application filesystem with the shared tablet runtime."""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import runpy
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
PIXI = HERE.parent / "alcatel-9006w"
sys.path[:0] = [str(HERE.parent / "common"), str(PIXI)]
import build as pipeline
from build_cache import lock
import application_runtime as runtime
import apps_verity

BOARD = json.loads((HERE / "device.json").read_text())
IMAGE = "diamond-apps.img"
BINARIES = ("dashboard", "diamond-target", "busybox")


@contextlib.contextmanager
def image_tree(source, stage):
    # Keep a single copy of the worker's runtime on disk. Individual hard
    # links would violate the apps filesystem's single-owner file policy.
    with tempfile.TemporaryDirectory(prefix="apps-tree-", dir=stage) as tmp:
        tree = Path(tmp)
        dest = tree / "opt/diamond/runtime"
        dest.parent.mkdir(parents=True)
        source.rename(dest)
        try:
            yield tree
        finally:
            dest.rename(source)


def build_image(inputs, stage, output, cache, jobs):
    """The J13 uses an image file on actd. No GPT or Pixi partition metadata."""
    stage.mkdir(parents=True, exist_ok=True)
    output.mkdir(parents=True, exist_ok=True)
    os.environ["DIAMOND_SHARED_BUILD_CACHE"] = str(cache)
    source, report = runtime.build_application_runtime(
        stage, architecture=32, board=BOARD["id"], jobs=min(jobs, os.cpu_count() or 1))
    if (report["board"] != BOARD["id"] or report["architecture"] != "armhf"
            or runtime.runtime_inventory(source)[1] != report["runtime_sha256"]):
        raise ValueError("J13 application runtime does not match its receipt")
    files = {name: inputs / name for name in BINARIES}
    files["diamond-app-supervisor"] = Path(report["supervisor"])
    for path in files.values():
        if path.is_symlink():
            raise ValueError("expected regular ARM executables")
        runtime.require_arm_elf(path, static=True)
    identities = {name: pipeline.sha256(path) for name, path in files.items()}
    if identities["diamond-app-supervisor"] != report["supervisor_sha256"]:
        raise ValueError("J13 app supervisor changed during the build")
    binding = dict(board=BOARD["id"], architecture="arm", executables=identities,
                   kernel_sha256=BOARD["boot"]["stock_kernel_sha256"], runtime_sha256=report["runtime_sha256"])
    release = hashlib.sha256(json.dumps(binding, sort_keys=True).encode()).hexdigest()
    builder = runpy.run_path(str(HERE.parent / "j36-ultra/build-apps-image.py"))
    init = runpy.run_path(str(PIXI / "build-initramfs.py"))
    with image_tree(source, stage) as tree:
        etc = tree / "etc"
        prefix = tree / "opt/diamond"
        etc.mkdir()
        (prefix / "bin").mkdir(parents=True)
        (prefix / "share/licenses").mkdir(parents=True)
        for path in init["FONT_LICENSES"]:
            shutil.copyfile(path, prefix / "share/licenses" / path.name)
        for name, path in files.items():
            shutil.copyfile(path, prefix / "bin" / name)
            (prefix / "bin" / name).chmod(0o755)
        (etc / "diamond-apps-board").write_text("joinet-j13\narm\n")
        (etc / "diamond-apps-release").write_text(release + "\n")
        (etc / "diamond-apps-kernel").write_text(BOARD["stock_build"]["kernel_release"] + "\n")
        (prefix / "firmware-version").write_text("Diamond joinet-j13 arm " + BOARD["stock_build"]["kernel_release"] + "\n")
        apps_verity.validate_tree_policy(tree)
        manifest = "".join(f"{pipeline.sha256(p)}  {p.relative_to(tree).as_posix()}\n"
                           for p in sorted(tree.rglob("*")) if not p.is_symlink() and p.is_file())
        (etc / "diamond-apps.sha256").write_text(manifest)
        capacity = BOARD["storage"]["observed_sizes_kib"]["actd"] * 1024
        receipt = builder["build"](tree, output / IMAGE, mode="compact", board=BOARD["id"],
                                   partition_bytes=capacity)
    receipt.update(binding, release_id=release, target_path="/data/diamond/" + IMAGE)
    for name, value in (("apps-image.json", receipt), ("application-runtime.json", report)):
        (output / name).write_text(json.dumps(value, sort_keys=True, indent=2) + "\n")
    pipeline.write_checksums(output)


def verify(directory, inputs):
    pipeline.verify_checksums(directory, required=(IMAGE, "apps-image.json", "application-runtime.json"))
    info = json.loads((directory / "apps-image.json").read_text())
    if (info["board"] != BOARD["id"] or info["architecture"] != "arm"
            or info["image_sha256"] != pipeline.sha256(directory / IMAGE)
            or info["kernel_sha256"] != BOARD["boot"]["stock_kernel_sha256"]
            or info["e2fsck"] != "passed"
            or any(info["executables"][name] != pipeline.sha256(inputs / name) for name in BINARIES)):
        raise ValueError("J13 apps image does not match the selected ARMv7 build")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--inputs", type=Path)
    parser.add_argument("--worker", action="store_true")
    parser.add_argument("--jobs", type=int, default=pipeline.default_jobs(BOARD["id"]))
    parser.add_argument("--cache", type=Path, default=ROOT / "build/stage/diamond/shared-build-cache/arm")
    args = parser.parse_args()
    if not 1 <= args.jobs <= pipeline.DEFAULT_MAX_JOBS:
        parser.error("invalid job count")
    stage = args.stage.resolve()
    inputs = args.inputs or stage
    if (args.output.is_symlink() or (not args.worker and args.output.resolve() != stage / "apps")
            or (args.worker and (not args.inputs or args.output.exists()))):
        parser.error("expected a private worker export or the J13 stage apps directory")
    stage.mkdir(parents=True, exist_ok=True)
    with lock(stage / "apps.lock"):
        if args.worker:
            build_image(inputs, stage, args.output, args.cache, args.jobs)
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
                build_image(inputs, stage, output, args.cache, args.jobs)
            else:
                parser.error("build the apps filesystem on Linux or macOS with Multipass")
            verify(output, inputs)
            pipeline.publish(output, args.output, stage)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError, subprocess.CalledProcessError) as exc:
        sys.exit(f"J13 apps build failed: {exc}")
