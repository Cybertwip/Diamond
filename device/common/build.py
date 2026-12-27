#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Shared Linux/Multipass source-build pipeline for Diamond's two boards."""
from __future__ import annotations

import argparse
import errno
import hashlib
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import uuid

import kernel_source
import multipass_host
import host_tools
import release_package
# Load the signing code alongside the release helpers, before a long VM build
# can span a checkout change and mix two revisions during publication.
import update_package
from release_package import package_files, sha256, verify_checksums, write_checksums
from box_runtime import TARGETS as BOX_TARGETS
from win32_config import win32_setting

REPO = Path(__file__).resolve().parents[2]
BOARDS = ("j36-ultra", "alcatel-pixi7")
# Upper bound accepted by the kernel and Android builders. A Multipass
# worker also applies its actual CPU allocation before spawning any tools.
DEFAULT_MAX_JOBS = 128
J36_KERNEL_FILES = ("zImage", "zImage-j36-ultra", "mt6592-j36-ultra.dtb", "kernel.config")
J36_BOARD_FILES = ("boot.img", "boot-layout.json", "initramfs-j36-ultra.cpio.compressed", "firmware-version.txt")
J36_RELEASE_FILES = J36_BOARD_FILES + ("diamond-apps.img", "apps-image.json", "debug-hello")
J36_FEED_RECEIPT = "feed-loader-build.json"
VM_ROOT = "/home/ubuntu/diamond-work"
VM_DEPENDENCIES_MARKER = VM_ROOT + "/dependencies-v5"
VM_ARM64_DEPENDENCIES = ("gcc-aarch64-linux-gnu", "libc6-dev-arm64-cross", "squashfs-tools")
VM_DEPENDENCIES = ("build-essential", "python3", "git", "ca-certificates", "curl", "bc", "bison",
                   "flex", "libssl-dev", "libelf-dev", "libyaml-dev", "bzip2", "xz-utils", "gzip", "cpio", "ccache",
                   "device-tree-compiler", "gcc-arm-linux-gnueabihf", "g++-arm-linux-gnueabihf",
                   "rsync", "zstd", "lz4", "kmod", "e2fsprogs", "dosfstools", "mtools", "cmake",
                   "meson", "ninja-build", "pkg-config", "python3-mako", "python3-ply", "python3-jinja2",
                   "debian-archive-keyring", "clang", "libclang-dev", "patch", "dpkg-dev", "cryptsetup-bin", "mmdebstrap", "qemu-user-static", "binfmt-support", "libglib2.0-bin")


def run(command, **kwargs):
    command = list(map(str, command))
    print("+ " + shlex.join(command), flush=True)
    requested_flags = (kwargs.get("env") or {}).get("MAKEFLAGS", "")
    kwargs["env"] = host_tools.child_environment(kwargs.get("env"))
    # Only pass the standalone job count we generated. A parent make's
    # jobserver file descriptors do not survive the Python/VM boundary.
    if re.fullmatch(r"-j[1-9][0-9]*", requested_flags):
        kwargs["env"]["MAKEFLAGS"] = requested_flags
    return subprocess.run(command, check=True, **kwargs)


def alcatel_model_module():
    spec = importlib.util.spec_from_file_location("diamond_device_profile", REPO / "device/alcatel-9006w/device_profile.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def alcatel_input_options(args):
    return ["--device", args.device] if getattr(args, "device", None) else ["--capture", args.capture]


def selected_environment(board, name, default=None):
    """Shared settings win; legacy board settings keep their previous meaning."""
    prefix = {"alcatel-pixi7": "ALCATEL", "joinet-j13": "J13", "apps": "APPS"}.get(board, "J36")
    return os.environ.get("DIAMOND_" + name) or os.environ.get(prefix + "_" + name) or default


def default_jobs(board):
    """Honor explicit settings and outer make -jN without inheriting jobserver FDs."""
    requested = selected_environment(board, "JOBS")
    if requested is not None:
        try:
            jobs = int(requested)
        except ValueError as exc:
            raise ValueError("DIAMOND_JOBS / legacy JOBS must be a positive integer") from exc
        if jobs < 1:
            raise ValueError("DIAMOND_JOBS / legacy JOBS must be a positive integer")
        return jobs
    try:
        jobs = make_jobs(shlex.split(os.environ.get("MAKEFLAGS", "")))
    except ValueError:
        jobs = None
    if jobs is None and sys.platform == "darwin" and os.environ.get("MAKELEVEL"):
        # Apple's Make 3.81 exports a bare -j with jobserver FDs, and
        # nothing for -j1. Check only the make process running this recipe.
        try:
            parent = subprocess.check_output(
                ["/bin/ps", "-ww", "-p", str(os.getppid()), "-o", "command="],
                stderr=subprocess.DEVNULL, text=True).split()
            if parent and Path(parent[0]).name in ("make", "gmake"):
                jobs = make_jobs(parent[1:])
        except (OSError, subprocess.CalledProcessError, ValueError):
            pass
    return jobs or max(1, min(DEFAULT_MAX_JOBS, os.cpu_count() or 1))


def make_jobs(flags):
    jobs = None
    for index, flag in enumerate(flags):
        if flag == "--":
            break
        value = None
        if re.fullmatch(r"-j[0-9]+", flag):
            value = flag[2:]
        elif flag.startswith("--jobs="):
            value = flag.split("=", 1)[1]
        elif flag in ("-j", "--jobs") and index + 1 < len(flags):
            value = flags[index + 1]
        if value and value.isdecimal() and int(value) > 0:
            jobs = int(value)
    return jobs


def kernel_architecture(architecture):
    return {32: "arm", 64: "arm64"}[architecture]


def validate_board_architecture(board, architecture):
    if board in ("kernel-refresh", "alcatel-pixi7") or architecture == 32:
        return
    if board == "j36-ultra":
        raise ValueError("J36 Ultra's MediaTek MT6592 uses ARMv7 Cortex-A7 cores and cannot execute an ARM64 kernel; use --architecture 32. No build was started.")
    raise ValueError(f"Unknown ARM64 board: {board}")


def build_path(path, tree):
    """Keep local working files and releases separate, including through aliases."""
    root = REPO.resolve() / "build"
    path = Path(os.path.abspath(path.expanduser()))
    resolved = path.resolve()
    for candidate in (path, resolved):
        if candidate.is_relative_to(root):
            if root / tree not in candidate.parents or not resolved.is_relative_to(root / tree):
                raise ValueError(f"expected a directory under build/{tree}/, got {path}")
    return resolved


def validate_output_architecture(path, kernel_arch):
    """Keep architecture-labelled package/report paths consistent with the build."""
    # Check both the user's spelling and symlink-resolved path. Unlabelled
    # custom output directories remain valid and carry the architecture receipt.
    for candidate in (path.expanduser().absolute(), path.expanduser().resolve()):
        parts = candidate.parts
        for index, part in enumerate(parts[:-1]):
            if part in ("package", "reports") and parts[index + 1] in ("arm", "arm64"):
                if parts[index + 1] != kernel_arch:
                    raise ValueError(f"output namespace {candidate} declares {parts[index + 1]}, but this build targets {kernel_arch}")


def job_environment(jobs):
    count = str(jobs)
    return dict(DIAMOND_JOBS=count, CARGO_BUILD_JOBS=count, CMAKE_BUILD_PARALLEL_LEVEL=count,
                GOMAXPROCS=count, MAKEFLAGS="-j" + count)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", choices=(*BOARDS, "alcatel-9006w", "kernel-refresh"))
    parser.add_argument("--architecture", choices=("32", "64"),
                        default=os.environ.get("DIAMOND_ARCHITECTURE") or os.environ.get("ARCHITECTURE") or "32",
                        help="Target kernel bits (32 by default, experimental 64 for Pixi 7)")
    parser.add_argument("--check-architecture", action="store_true",
                        help="Validate the board architecture without building or creating directories")
    parser.add_argument("--kernel-only", action="store_true")
    parser.add_argument("--board-only", action="store_true", help="build firmware without building or binding an apps image")
    parser.add_argument("--mali", action="store_true", help="J36 release mode (also the default)")
    parser.add_argument("--raw-images-only", action="store_true",
                        help="J36 full build: publish raw flash images and loader without signing an update.ctw")
    parser.add_argument("--host", choices=("auto", "linux", "mac"), default="auto")
    parser.add_argument("--vm")
    parser.add_argument("--jobs", type=int)
    parser.add_argument("--work-root", type=Path)
    parser.add_argument("--stage", type=Path, help="Override this board's work directory")
    parser.add_argument("--package-dir", type=Path)
    parser.add_argument("--reports-dir", type=Path, help="Separate directory for build reports and kernel evidence")
    parser.add_argument("--output", type=Path, help="Alcatel boot image output path")
    parser.add_argument("--kernel-url")
    parser.add_argument("--kernel-branch")
    parser.add_argument("--update-kernel", action="store_true")
    parser.add_argument("--input-dir", type=Path)
    parser.add_argument("--capture", type=Path)
    parser.add_argument("--device", type=Path, help="Portable Alcatel model; defaults to the bundled device.json")
    parser.add_argument("--busybox", type=Path)
    parser.add_argument("--panel", choices=("preferred", "hx8279a", "txd-boe"),
                        default=os.environ.get("ALCATEL_PANEL", "preferred"),
                        help="Alcatel panel selected from the captured board variants")
    parser.add_argument("--cross-compile")
    parser.add_argument("--kernel-work", type=Path)
    parser.add_argument("--cargo")
    parser.add_argument("--rustc")
    parser.add_argument("--go", default=os.environ.get("GO", "go"))
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.target == "alcatel-9006w":
        args.target = "alcatel-pixi7"
    if args.architecture not in ("32", "64"):
        parser.error("DIAMOND_ARCHITECTURE / ARCHITECTURE must be 32 or 64")
    args.architecture = int(args.architecture)
    args.kernel_arch = kernel_architecture(args.architecture)
    try:
        validate_board_architecture(args.target, args.architecture)
    except ValueError as exc:
        parser.error(str(exc))
    if args.target == "j36-ultra" and not args.board_only and os.environ.get("J36_APPS_IMAGE_MODE", "compact") not in ("compact", "legacy"):
        parser.error("J36_APPS_IMAGE_MODE must be compact or legacy")
    if args.panel not in ("preferred", "hx8279a", "txd-boe"):
        parser.error("ALCATEL_PANEL must be preferred, hx8279a or txd-boe")
    if args.jobs is None:
        try:
            args.jobs = default_jobs(args.target)
        except ValueError as exc:
            parser.error(str(exc))
    if args.jobs < 1:
        parser.error("--jobs must be positive")
    if args.worker:
        available = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count() or 1
        args.jobs = min(args.jobs, available, DEFAULT_MAX_JOBS)
    if args.target != "j36-ultra" and args.mali:
        parser.error("--mali belongs to the J36 MediaTek board")
    if args.board_only and (args.kernel_only or args.target not in BOARDS):
        parser.error("--board-only requires a board firmware build")
    if args.kernel_only and args.mali:
        parser.error("choose --kernel-only or --mali")
    if args.raw_images_only and (args.target != "j36-ultra" or args.kernel_only or args.worker):
        parser.error("--raw-images-only requires a full J36 Ultra host build")
    if args.target != "alcatel-pixi7" and args.output:
        parser.error("--output is an Alcatel boot-image path; use --package-dir for J36")
    args.kernel_url = args.kernel_url or selected_environment(args.target, "KERNEL_URL", kernel_source.DEFAULT_URL)
    args.kernel_branch = args.kernel_branch or selected_environment(args.target, "KERNEL_BRANCH", kernel_source.DEFAULT_BRANCH)
    update = selected_environment(args.target, "UPDATE_KERNEL", "0")
    if update not in ("0", "1"):
        parser.error("DIAMOND_UPDATE_KERNEL / legacy UPDATE_KERNEL must be 0 or 1")
    args.update_kernel = args.update_kernel or update == "1"
    args.vm = args.vm or selected_environment(args.target, "VM", "diamond")
    if not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9-]{0,62}", args.vm):
        parser.error("invalid Multipass instance name")
    work_root = args.work_root or Path(os.environ.get("DIAMOND_WORK_ROOT", REPO / "build/stage/diamond"))
    try:
        args.work_root = build_path(work_root, "stage")
        args.cache = build_path(Path(os.environ.get("DIAMOND_KERNEL_CACHE", args.work_root / "kernel-cache")), "stage")
    except ValueError as exc:
        parser.error(str(exc))
    legacy_work = os.environ.get("J36_WORK_DIR") if args.target == "j36-ultra" and args.architecture == 32 else None
    if args.architecture == 32 or args.target == "kernel-refresh":
        board_work = REPO / "build/stage/j36-ultra" if args.target == "j36-ultra" else args.work_root / "boards" / args.target
    else:
        # Keep ARM64 kernel configuration and mixed-ABI staging isolated.
        board_work = args.work_root / "boards" / args.kernel_arch / args.target
    stage = args.stage or (Path(legacy_work) if legacy_work else board_work)
    package_env = os.environ.get("J36_PACKAGE_DIR" if args.target == "j36-ultra" else "ALCATEL_PACKAGE_DIR")
    package_dir = (args.package_dir or (args.output.parent if args.output else None)
                   or (Path(package_env) if package_env else REPO / "build/package" / args.kernel_arch / args.target))
    reports_dir = args.reports_dir or REPO / "build/stage/reports" / args.kernel_arch / args.target
    try:
        args.stage = build_path(stage, "stage")
        validate_output_architecture(package_dir, args.kernel_arch)
        args.package_dir = build_path(package_dir, "package")
        if args.output:
            validate_output_architecture(args.output.parent, args.kernel_arch)
            if args.package_dir != build_path(args.output.parent, "package"):
                raise ValueError("--package-dir and --output must select the same package directory")
        validate_output_architecture(reports_dir, args.kernel_arch)
        args.reports_dir = build_path(reports_dir, "stage")
    except ValueError as exc:
        parser.error(str(exc))
    args.output_name = args.output.name if args.output else "boot.img"
    if args.output_name in (".", "..", "SHA256SUMS", "kernel-source.json"):
        parser.error("boot output filename conflicts with package metadata")
    args.input_dir = (args.input_dir or Path(os.environ.get("ALCATEL_INPUT_DIR", REPO / "firmware/alcatel-9006w"))).expanduser().resolve()
    if args.capture is not None and args.device is not None:
        parser.error("choose --device or the legacy per-unit --capture")
    if args.capture is not None:
        args.capture = args.capture.expanduser().resolve()
        args.board_input = args.capture
    else:
        args.device = (args.device or REPO / "device/alcatel-9006w/device.json").expanduser().resolve()
        args.board_input = args.device
    args.busybox_explicit = args.busybox is not None or bool(os.environ.get("ALCATEL_BUSYBOX"))
    args.busybox = (args.busybox or Path(os.environ.get("ALCATEL_BUSYBOX") or args.input_dir / "busybox")).expanduser().absolute()
    if args.host == "auto":
        args.host = {"Linux": "linux", "Darwin": "mac"}.get(platform.system())
        if args.host is None:
            parser.error("build on Linux or macOS with Multipass")
    for destination in (args.stage, args.package_dir, args.reports_dir):
        for protected in (REPO / "device", REPO / "MVII", REPO / "apps", REPO / "tools", args.input_dir, args.board_input.parent):
            protected = protected.resolve()
            if destination == protected or destination in protected.parents or protected in destination.parents:
                parser.error(f"build destination overlaps source or captured inputs: {destination}")
    if args.stage == args.package_dir or args.stage in args.package_dir.parents or args.package_dir in args.stage.parents:
        parser.error("board stage and published package must be separate directories")
    for other in (args.stage, args.package_dir):
        if args.reports_dir == other or args.reports_dir in other.parents or other in args.reports_dir.parents:
            parser.error("build reports, board stage and published package must be separate directories")
    return args


def j36_artifact_file(directory, name):
    """Only these flat build products cross from staging into a package."""
    if Path(name).name != name or name in (".", ".."):
        raise ValueError("J36 artifact name must be a flat filename")
    path = directory / name
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError(f"J36 artifact is not a regular file: {path}")
    return path


def verify_j36_artifacts(directory, kernel_only=False, board_only=False):
    # artifacts/ is a work directory, not a release: sd-root legitimately
    # contains runtime symlinks such as diamond-shutdown. Never walk or export that
    # tree. Validate only the fixed leaf-file contract; final packages still
    # use verify_checksums() and reject all links/special files recursively.
    if directory.is_symlink() or not directory.is_dir():
        raise ValueError(f"J36 artifacts are not a regular directory: {directory}")
    names = J36_KERNEL_FILES + (() if kernel_only else J36_BOARD_FILES if board_only else J36_RELEASE_FILES)
    for name in names:
        j36_artifact_file(directory, name)
    if kernel_only:
        return names
    inventory = j36_artifact_file(directory, "SHA256SUMS")
    if inventory.stat().st_size > 65536:
        raise ValueError("J36 artifact checksum inventory is too large")
    # The common worker adds these two metadata files when exporting the
    # board artifacts. Check their hashes when present in the inventory.
    allowed = set(names) | {"kernel-source.json", update_package.VERSION_FILE}
    required = set(names) - {"debug-hello"}
    seen = set()
    for line in inventory.read_text().splitlines():
        if "  " not in line:
            raise ValueError("malformed J36 artifact checksum inventory")
        digest, name = line.split("  ", 1)
        if not re.fullmatch(r"[0-9a-f]{64}", digest) or name not in allowed or name in seen:
            raise ValueError(f"unexpected or duplicate J36 artifact checksum entry: {name!r}")
        if sha256(j36_artifact_file(directory, name)) != digest:
            raise ValueError(f"J36 artifact checksum mismatch: {name}")
        seen.add(name)
    if not required.issubset(seen):
        raise ValueError("J36 artifact checksum inventory is incomplete")
    return names


def attach_source_receipt(directory, report, args):
    receipt = dict(report, board=args.target, kernel_only=args.kernel_only,
                   architecture=args.architecture, kernel_arch=args.kernel_arch,
                   build_pipeline="device/common/build.py", hardware_boot_tested=False)
    kernel_source._atomic_json(directory / "kernel-source.json", receipt)
    write_checksums(directory)


def validate_source_receipt(args, report):
    if report.get("board") != args.target or report.get("branch") != args.kernel_branch or report.get("url") != args.kernel_url:
        raise ValueError("VM source receipt differs from requested board or source selection")
    if type(report.get("architecture")) is not int or report["architecture"] != args.architecture or report.get("kernel_arch") != args.kernel_arch:
        raise ValueError("VM source receipt differs from the requested target architecture")


def validate_alcatel_package(args, directory, source_report):
    """Bind compiled products to the selected source and checked board input."""
    expected_binding = {}
    if getattr(args, "device", None):
        model = alcatel_model_module().load_device(args.device)
        stock_sha256 = model["provenance"]["stock_boot_sha256"]
        expected_binding = alcatel_model_module().binding(args.device)
    else:
        capture = json.loads(args.capture.read_text())
        stock_sha256 = capture["boot"]["sha256"]
    manifest_path = directory / "kernel-build-manifest.json"
    manifest = json.loads(manifest_path.read_text())
    if (manifest.get("schema") != "diamond.alcatel9006w.kernel-build.v1"
            or manifest.get("profile") != "msm8916-mainline" or manifest.get("arch") != args.kernel_arch):
        raise ValueError("Alcatel package is not the requested mainline board architecture")
    source = manifest.get("source", {})
    if source.get("commit") != source_report["commit"] or source.get("url") != source_report["url"]:
        raise ValueError("Alcatel compiled source differs from the shared pipeline selection")
    if (manifest.get("stock_boot_sha256") != stock_sha256 or
            any(manifest.get(key) != value for key, value in expected_binding.items())):
        raise ValueError("Alcatel kernel products do not match the validated board input")
    if args.kernel_only:
        return
    image = directory / args.output_name
    metadata = json.loads(image.with_suffix(image.suffix + ".json").read_text())
    inputs = metadata.get("inputs", {})
    if (inputs.get("stock_boot_sha256") != stock_sha256
            or any(inputs.get(key) != value for key, value in expected_binding.items())
            or inputs.get("kernel_build_manifest_sha256") != sha256(manifest_path)):
        raise ValueError("Alcatel boot metadata is not bound to its capture and compiled kernel products")
    if metadata.get("kernel_arch") != args.kernel_arch:
        raise ValueError("Alcatel boot image has the wrong kernel architecture")
    if inputs.get("kernel_origin") != "source-built" or metadata.get("runtime", {}).get("kind") != "diamond":
        raise ValueError("Alcatel boot package does not contain the requested source-built Diamond runtime")
    if metadata.get("sha256") != sha256(image):
        raise ValueError("Alcatel boot image differs from its metadata")
    release_package.alcatel_details(args, directory)
    if getattr(args, "board_only", False):
        return
    apps = release_package.json_file(directory / "apps-build.json")
    runtime_config = release_package.file_record(directory, "apps-runtime.conf")
    if (metadata.get("runtime", {}).get("apps_mount_config_sha256") != runtime_config["sha256"]
            or apps.get("runtime_config_sha256") != runtime_config["sha256"]):
        raise ValueError("Alcatel boot/apps pair does not share its generated runtime mount configuration")


def publish(staged, destination, work):
    """Consume a private staging directory, keeping the current export until verified."""
    verify_checksums(staged)
    destination.parent.mkdir(parents=True, exist_ok=True)
    scratch = release_package.publication_dir(destination)
    new = Path(tempfile.mkdtemp(prefix="diamond-package-", dir=scratch))
    previous = None
    try:
        # The worker's package-run directory is disposable. Move it intact so
        # publishing a multi-gigabyte apps image needs no extra image-sized copy.
        try:
            os.replace(staged, new)
        except OSError as exc:
            if exc.errno != errno.EXDEV:
                raise
            shutil.copytree(staged, new, dirs_exist_ok=True)
            verify_checksums(new)
        if destination.exists() or destination.is_symlink():
            if destination.is_symlink() or not destination.is_dir():
                raise ValueError(f"package output is not a regular directory: {destination}")
            previous = scratch / (".diamond-previous-" + uuid.uuid4().hex + "-" + destination.name)
            os.replace(destination, previous)
        try:
            os.replace(new, destination)
        except BaseException:
            if previous is not None and not destination.exists():
                os.replace(previous, destination)
            raise
    finally:
        if new.exists():
            shutil.rmtree(new)
    print(f"Published {destination}", flush=True)
    if previous is not None:
        release_package.discard_previous(previous)


def publish_release(args, staged):
    verify_checksums(staged)
    with tempfile.TemporaryDirectory(prefix="release-layout-", dir=args.stage) as temporary:
        temporary = Path(temporary)
        package, reports = temporary / "package", temporary / "reports"
        manifest = release_package.split(args, staged, package, reports, package_files(staged),
                                         write_checksums, verify_checksums)
        shared = manifest["images"].get("apps", {}).get("filename") == release_package.SHARED_APPS
        release_package.publish_pair(package, reports, args.package_dir, args.reports_dir, args.stage,
                                     verify_checksums, staged / "diamond-apps.img" if shared else None)


def j36_feed_inputs():
    """Fingerprint every source/header used by the freestanding loader recipe."""
    source = REPO / "MVII/flash"
    if source.is_symlink() or not source.is_dir():
        raise ValueError("J36 feed loader sources are not a regular directory")
    inputs = {}
    # Display sources can also select these board headers through
    # MVII_J36_LK_JD9365. Include them even when that branch is inactive.
    board_headers = REPO / "device/j36-ultra/mvii-board"
    roots = [(source, (".c", ".h", ".S", ".ld"))]
    if board_headers.exists() or board_headers.is_symlink():
        if board_headers.is_symlink() or not board_headers.is_dir():
            raise ValueError("J36 feed board headers are not a regular directory")
        roots.append((board_headers, (".h",)))
    for directory, suffixes in roots:
        for path in sorted(directory.rglob("*")):
            if path.is_symlink():
                raise ValueError(f"J36 feed loader source is a symbolic link: {path}")
            if path.is_dir():
                continue
            if path.suffix not in suffixes and path.name != "build.sh":
                continue
            if not stat.S_ISREG(path.lstat().st_mode):
                raise ValueError(f"J36 feed loader source is not a regular file: {path}")
            inputs[path.relative_to(REPO).as_posix()] = sha256(path)
    required = ("build.sh", "flash_stage.c", "flash_stage.S", "flash_stage_linker.ld")
    if any("MVII/flash/" + name not in inputs for name in required):
        raise ValueError("J36 feed loader sources are incomplete")
    fingerprint = hashlib.sha256(json.dumps(inputs, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return {"files": inputs, "sha256": fingerprint}


def verify_j36_feed(args):
    """Never substitute the older tools/boot reference for a source-built loader."""
    directory = args.stage / "release-feed"
    if directory.is_symlink() or not directory.is_dir():
        raise ValueError("source-built J36 feed loader is missing; rerun the full J36 build")
    receipt_path = j36_artifact_file(directory, J36_FEED_RECEIPT)
    if receipt_path.stat().st_size > 256 * 1024:
        raise ValueError("J36 feed loader receipt is too large")
    receipt = json.loads(receipt_path.read_text())
    if (not isinstance(receipt, dict) or receipt.get("schema") != "diamond.j36-feed-build.v1"
            or receipt.get("board") != "j36-ultra" or receipt.get("architecture") != 32
            or receipt.get("build_script") != "MVII/flash/build.sh"
            or receipt.get("inputs") != j36_feed_inputs()):
        raise ValueError("J36 feed loader source fingerprint is stale; rerun the full J36 build")
    payload = j36_artifact_file(directory, "MVIIFlash.bin")
    actual = {"filename": payload.name, "size_bytes": payload.stat().st_size, "sha256": sha256(payload)}
    if not actual["size_bytes"] or receipt.get("payload") != actual:
        raise ValueError("J36 feed loader differs from its build receipt; rerun the full J36 build")
    return payload, receipt


def prepare_j36_feed(args):
    # This small freestanding target is rebuilt on every full host build. A
    # fresh work directory prevents incremental objects or an old .bin from
    # surviving a failed compiler invocation. Its receipt is invalidated first
    # so even an interrupted rebuild cannot later package the previous loader.
    directory = args.stage / "release-feed"
    if directory.is_symlink() or (directory.exists() and not directory.is_dir()):
        raise ValueError("J36 feed loader stage is not a regular directory")
    directory.mkdir(parents=True, exist_ok=True)
    (directory / J36_FEED_RECEIPT).unlink(missing_ok=True)
    inputs = j36_feed_inputs()
    with tempfile.TemporaryDirectory(prefix=".feed-build-", dir=args.stage) as temporary:
        temporary = Path(temporary)
        run(["bash", REPO / "MVII/flash/build.sh", temporary], cwd=REPO)
        if j36_feed_inputs() != inputs:
            raise ValueError("J36 feed loader sources changed during compilation; rerun the full J36 build")
        payload = j36_artifact_file(temporary, "MVIIFlash.bin")
        if not payload.stat().st_size:
            raise ValueError("J36 feed loader build produced an empty payload")
        receipt = {"schema": "diamond.j36-feed-build.v1", "board": "j36-ultra",
                   "architecture": 32, "build_script": "MVII/flash/build.sh",
                   "inputs": inputs, "hardware_boot_tested": False,
                   "payload": {"filename": payload.name, "size_bytes": payload.stat().st_size,
                               "sha256": sha256(payload)}}
        # Keep ELF, map and objects in the board stage for local diagnosis;
        # only the raw payload and its receipt enter the release pipeline.
        for path in temporary.iterdir():
            if not stat.S_ISREG(path.lstat().st_mode):
                raise ValueError(f"J36 feed loader build output is not a regular file: {path}")
            os.replace(path, directory / path.name)
        kernel_source._atomic_json(directory / J36_FEED_RECEIPT, receipt)
    verify_j36_feed(args)


def prepare_j36_host(args):
    run([sys.executable, REPO / "device/j36-ultra/generate-localized-font.py", "--check"], cwd=REPO)
    environment = dict(os.environ, LK_HEADLESS="0", LK_DISPLAY_TEST="0",
                       LK_STOCK_RECOVERY="0", LK_PANEL="jd9365", **job_environment(args.jobs))
    run(["bash", REPO / "MVII/lk/build.sh", args.stage / "release-lk"], env=environment, cwd=REPO)
    prepare_j36_feed(args)
    return sha256(args.stage / "release-lk/diamond-lk.img")


def j36_package(args, artifacts, destination):
    # The legacy worker hashes its kernel and image products, but debug-hello
    # is built separately. The common pipeline hashes that file in the export.
    board_only = getattr(args, "board_only", False)
    verify_j36_artifacts(artifacts, board_only=board_only)
    payload, feed_receipt = verify_j36_feed(args)
    loader = args.stage / "release-lk/diamond-lk.img"
    if args.raw_images_only or board_only:
        # The existing board flash path takes the raw images and verified
        # source-built loaders directly. Only update.ctw needs the key.
        sources = [artifacts / "boot.img", artifacts / "firmware-version.txt", loader, payload]
        if not board_only:
            sources.extend([artifacts / "diamond-apps.img", artifacts / "apps-image.json"])
        for source in sources:
            if not stat.S_ISREG(source.lstat().st_mode) or not source.stat().st_size:
                raise ValueError(f"missing or invalid raw J36 image input: {source.name}")
            shutil.copy2(source, destination / source.name)
    else:
        run([sys.executable, REPO / "device/j36-ultra/build-update.py", destination, artifacts,
             loader, payload], cwd=REPO)
    # On macOS the worker build can run for a long time. Reject changed source
    # or stage imports before publication, and bind the copied bytes as well.
    if (verify_j36_feed(args)[1] != feed_receipt
            or sha256(j36_artifact_file(destination, "MVIIFlash.bin")) != feed_receipt["payload"]["sha256"]):
        raise ValueError("packaged J36 feed loader differs from the current source build")
    kernel_source._atomic_json(destination / J36_FEED_RECEIPT, feed_receipt)
    for name in (*J36_KERNEL_FILES, "boot-layout.json", "initramfs-j36-ultra.cpio.compressed"):
        shutil.copy2(artifacts / name, destination / name)
    tools = destination / "tools"
    tools.mkdir()
    for name in ("diamond-debug", "diamond-media"):
        shutil.copy2(REPO / "tools" / (name + ".py"), tools / name)
        (tools / name).chmod(0o755)
    if board_only:
        return
    examples = destination / "examples/usb-debug"
    examples.mkdir(parents=True)
    shutil.copy2(artifacts / "debug-hello", examples / "hello")
    (examples / "hello").chmod(0o755)
    for name in ("message.txt", "expected-result.txt"):
        shutil.copy2(REPO / "device/j36-ultra/examples/usb-debug" / name, examples / name)


def ensure_veritysetup():
    """Install the independent verifier for the shared apps builder."""
    if shutil.which("veritysetup"):
        return
    if not shutil.which("apt-get"):
        raise ValueError("veritysetup is required; install your distribution's cryptsetup tools")
    privilege = []
    if os.geteuid() != 0:
        if not shutil.which("sudo"):
            raise ValueError("Install cryptsetup-bin before building a sealed apps image")
        privilege = ["sudo"]
    print("Installing required dm-verity image verifier (cryptsetup-bin).", flush=True)
    run([*privilege, "apt-get", "update"])
    run([*privilege, "apt-get", "install", "-y", "cryptsetup-bin"])
    if not shutil.which("veritysetup"):
        raise ValueError("cryptsetup-bin installed but veritysetup is not on PATH")


def linux_build(args, destination, loader_id=None):
    board_only = getattr(args, "board_only", False)
    if not args.kernel_only and not board_only:
        ensure_veritysetup()
    report = kernel_source.prepare(args.cache, args.stage / "kernel-sources", args.kernel_url,
                                   args.kernel_branch, update=args.update_kernel)
    environment = dict(os.environ, DIAMOND_KERNEL_SOURCE=report["source_directory"],
                       DIAMOND_KERNEL_URL=report["url"], DIAMOND_KERNEL_BRANCH=report["branch"],
                       DIAMOND_ARCHITECTURE=str(args.architecture), ARCHITECTURE=str(args.architecture),
                       DIAMOND_UPDATE_KERNEL="0", PYTHONDONTWRITEBYTECODE="1", **job_environment(args.jobs),
                       DIAMOND_SHARED_BUILD_CACHE=str(args.work_root / "shared-build-cache" / args.kernel_arch))
    environment["DIAMOND_CTW_VERSION"] = str(update_package.build_version())
    if args.target == "j36-ultra":
        environment.update(J36_WORK_DIR=str(args.stage), J36_JOBS=str(args.jobs),
                           J36_MESA_JOBS=str(args.jobs),
                           J36_APP_SMP=os.environ.get("J36_APP_SMP", "staged"))
        if loader_id:
            environment["J36_LK_ID"] = loader_id
        run(["bash", REPO / "device/j36-ultra/build-in-vm.sh",
             "--kernel-only" if args.kernel_only else "--board-only" if board_only else "--mali"], env=environment, cwd=REPO)
        artifacts = args.stage / "artifacts"
        if args.worker or args.kernel_only:
            names = verify_j36_artifacts(artifacts, kernel_only=args.kernel_only, board_only=board_only)
            for name in names:
                shutil.copy2(artifacts / name, destination / name)
        else:
            j36_package(args, artifacts, destination)
    else:
        command = [sys.executable, REPO / "device/alcatel-9006w/build-diamond.py", "--host", "linux",
                   "--architecture", str(args.architecture),
                   "--kernel-source", report["source_directory"], "--input-dir", args.input_dir,
                   *alcatel_input_options(args), "--busybox", args.busybox,
                   "--stage", args.stage / "runtime", "--output", destination / args.output_name,
                   "--jobs", args.jobs, "--go", args.go, "--panel", args.panel]
        if args.kernel_only:
            command.append("--kernel-only")
        elif board_only:
            command.append("--board-only")
        for name in ("cross_compile", "kernel_work", "cargo", "rustc"):
            if getattr(args, name):
                command += ["--" + name.replace("_", "-"), getattr(args, name)]
        run(command, env=environment, cwd=REPO)
        verify_checksums(destination)
        validate_alcatel_package(args, destination, report)
    if not args.kernel_only:
        (destination / update_package.VERSION_FILE).write_text(environment["DIAMOND_CTW_VERSION"] + "\n")
    attach_source_receipt(destination, report, args)


def capture_files(args, include_busybox=True):
    if getattr(args, "device", None):
        alcatel_model_module().load_device(args.device)
        files = {"device.json": args.device}
    else:
        spec = importlib.util.spec_from_file_location("diamond_capture_gpt", REPO / "device/alcatel-9006w/gpt.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        capture = module.load_capture(args.capture)
        files = {"capture.json": args.capture}
        for record in (capture["boot"], *capture["gpt"].values()):
            if isinstance(record, dict) and "filename" in record:
                name = record["filename"]
                if Path(name).name != name:
                    raise ValueError("capture filenames must be flat for VM transfer")
                files[name] = args.capture.parent / name
    if not args.kernel_only and include_busybox:
        if not args.busybox.is_file():
            raise ValueError("matching BusyBox is missing after runtime preparation; rerun make alcatel-pixi7")
        files["busybox"] = args.busybox
    return files


def prepare_alcatel_runtime(args):
    if args.kernel_only:
        return
    command = [sys.executable, REPO / "device/alcatel-9006w/prepare-busybox.py",
               "--arch", "arm", "--output", args.busybox]
    if getattr(args, "device", None):
        command += ["--device", args.device]
    else:
        # capture_files validated the actual stock image and complete hash.
        capture = json.loads(args.capture.read_text())
        command += ["--stock-boot", args.capture.parent / capture["boot"]["filename"]]
    if args.busybox_explicit:
        # An explicit local runtime is validated without replacing it or its
        # provenance. Default preparation uses the pinned, idempotent download.
        command.append("--check-existing")
    run(command, cwd=REPO)


def vm_clients(args):
    """Use the same client list for host compilation, transfer and worker paths."""
    if args.target == "kernel-refresh" or getattr(args, "kernel_only", False):
        return {}
    clients = {}
    if not getattr(args, "board_only", False):
        clients.update(DIAMOND_OTA_CLIENT="diamond-ota", DIAMOND_NEOGEO_CLIENT="neogeo",
                       DIAMOND_VAULT_CLIENT="diamond-vault")
    return clients


def source_archive(path, args, client_dir=None):
    selections = ([REPO / "device/common"] if args.target == "kernel-refresh" else
                  [REPO / "build-j36-ultra-dtb.sh", REPO / "device/common", REPO / "device/j36-ultra",
                   REPO / "device/alcatel-9006w"])
    clients = vm_clients(args)
    if "DIAMOND_VAULT_CLIENT" in clients:
        selections.append(REPO / "apps/vault")
    if "DIAMOND_OTA_CLIENT" in clients:
        selections += [REPO / "apps/openxcloud", REPO / "apps/neogeo", REPO / "apps/books",
                   REPO / "apps" / BOX_TARGETS[getattr(args, "architecture", 32)].name, REPO / "apps/apk-starter",
                   REPO / "apps/android_translation_layer", REPO / "apps/art_standalone",
                   REPO / "apps/bionic_translation", REPO / "apps/libopensles-standalone",
                   REPO / "apps/wolfssl", REPO / "apps/atl-doctor"]
    if args.target == "joinet-j13":
        selections += [REPO / "device/joinet-j13" / name for name in
                       ("build-apps.py", "device.json", "ctw-main.c", "ctw-slots.h")]
    with tarfile.open(path, "w:gz") as archive:
        for selection in selections:
            candidates = sorted(selection.rglob("*")) if selection.is_dir() else [selection]
            for candidate in candidates:
                relative = candidate.relative_to(REPO)
                if any(part in (".git", "__pycache__") for part in relative.parts):
                    continue
                # Ignore Cargo output, but AOSP's build/target is source:
                # product_config.mk needs build/target/product/full.mk.
                if ("target" in relative.parts
                        and relative.parts[:4] != ("apps", "art_standalone", "build", "target")):
                    continue
                if candidate.is_symlink() and selection.parent == REPO / "apps":
                    # ART and OpenSLES use relative header links. Preserve only
                    # links contained within their own vendored source tree.
                    target = candidate.readlink()
                    # OpenSLES ships IID_to_MPH.c already generated. Its old
                    # developer-only hash generator still points at a removed
                    # interfaces.c; omit that one obsolete link if dangling.
                    # Do not relax the checks for real headers or other links.
                    if (relative.as_posix() == "apps/libopensles-standalone/tools/hashgen/interfaces.c"
                            and target == Path("../../libopensles/interfaces.c")
                            and not candidate.exists()):
                        continue
                    if target.is_absolute():
                        raise ValueError("Unsafe vendored source symlink: " + str(relative))
                    resolved = candidate.resolve(strict=True)
                    if not resolved.is_relative_to(selection.resolve()):
                        raise ValueError("Unsafe vendored source symlink: " + str(relative))
                    archive.add(candidate, arcname="Diamond/" + relative.as_posix(), recursive=False)
                elif candidate.is_file() and not candidate.is_symlink() and candidate.suffix != ".pyc":
                    archive.add(candidate, arcname="Diamond/" + relative.as_posix(), recursive=False)
        if client_dir is not None:
            for name in clients.values():
                archive.add(client_dir / name, arcname="inputs/" + name, recursive=False)
        if args.target == "alcatel-pixi7":
            for name, source in capture_files(args).items():
                archive.add(source, arcname="inputs/" + name, recursive=False)


def safe_extract(archive, destination):
    with tarfile.open(archive, "r:gz") as source:
        members = source.getmembers()
        if len(members) > 50000 or sum(max(0, item.size) for item in members) > 4 * 1024**3:
            raise ValueError("VM package exceeds export bounds")
        seen = set()
        for item in members:
            name = PurePosixPath(item.name)
            if name.is_absolute() or ".." in name.parts or not (item.isfile() or item.isdir()):
                raise ValueError("VM package contains an unsupported path or file type")
            if name in seen:
                raise ValueError("VM package contains duplicate paths")
            seen.add(name)
        if hasattr(tarfile, "data_filter"):
            source.extractall(destination, members=members, filter="data")
        else:
            source.extractall(destination, members=members)


def vm_worker_command(args, remote, loader_id=None):
    command = ["multipass", "exec", args.vm, "--", "env"]
    for name in ("SOURCE_DATE_EPOCH", "J36_APP_SMP", "J36_FORCE_DTB", "J36_ARM_SYSROOT",
                 "J36_APPS_IMAGE_MODE", "DIAMOND_OPENXCLOUD_FAST_DEV", "DIAMOND_RUNTIME_REFRESH",
                 "DIAMOND_KERNEL_CCACHE"):
        if os.environ.get(name):
            command.append(name + "=" + os.environ[name])
    clients = vm_clients(args)
    for variable, name in clients.items():
        command.append(f"{variable}={remote}/inputs/{name}")
    if args.target == "apps":
        arch = kernel_architecture(args.architecture)
        return command + ["DIAMOND_WIN32=" + win32_setting(),
                          "python3", remote + "/Diamond/device/common/tablet_apps.py",
                          "--architecture", str(args.architecture), "--output", remote + "/export",
                          "--cache", VM_ROOT + "/shared-build-cache/" + arch, "--jobs", str(args.jobs)]
    if args.target == "joinet-j13":
        return command + ["DIAMOND_WIN32=" + win32_setting(),
                          "python3", remote + "/Diamond/device/joinet-j13/build-apps.py",
                          "--worker", "--stage", VM_ROOT + "/boards/arm/joinet-j13",
                          "--output", remote + "/export",
                          "--cache", VM_ROOT + "/shared-build-cache/arm", "--jobs", str(args.jobs)]
    if "DIAMOND_OTA_CLIENT" in clients:
        # Normalize before crossing the host/VM boundary; a stale VM-local
        # default cannot override the caller's explicit 0.
        command.append("DIAMOND_WIN32=" + win32_setting())
    if loader_id:
        command.append("J36_LK_ID=" + loader_id)
    command += ["python3", remote + "/Diamond/device/common/build.py", args.target,
                "--architecture", str(args.architecture),
                "--host", "linux", "--worker", "--work-root", VM_ROOT,
                "--package-dir", remote + "/export", "--jobs", str(args.jobs),
                "--kernel-url", args.kernel_url, "--kernel-branch", args.kernel_branch]
    if args.target == "j36-ultra" and args.architecture == 32:
        # Keep the established ARMhf sysroot, Mesa and app caches in the
        # worker. Board-independent downloads/toolchains use VM_ROOT's
        # architecture-scoped cache; board kernel products remain separate.
        command += ["--stage", "/home/ubuntu/j36-ultra-work"]
    elif args.target in BOARDS and args.architecture == 64:
        command += ["--stage", VM_ROOT + "/boards/arm64/" + args.target]
    if args.update_kernel:
        command.append("--update-kernel")
    if args.kernel_only:
        command.append("--kernel-only")
    elif getattr(args, "board_only", False):
        command.append("--board-only")
    if args.target == "alcatel-pixi7":
        board_input = ["--device", remote + "/inputs/device.json"] if getattr(args, "device", None) else ["--capture", remote + "/inputs/capture.json"]
        command += ["--input-dir", remote + "/inputs", *board_input,
                    "--busybox", remote + "/inputs/busybox", "--output", remote + "/export/" + args.output_name,
                    "--go", args.go, "--panel", args.panel]
        for name in ("cross_compile", "cargo", "rustc"):
            if getattr(args, name):
                command += ["--" + name.replace("_", "-"), str(getattr(args, name))]
    return command


def vm_workspace(target, architecture):
    # Only managed names can reach the cleanup command below.
    if target not in (*BOARDS, "apps", "joinet-j13", "kernel-refresh"):
        raise ValueError("Unknown Multipass build target")
    return f"{VM_ROOT}/workspaces/{kernel_architecture(architecture)}/{target}"


# One flock spans extraction, compilation and export, including for callers
# from different checkouts. Keep the locked directory itself across builds.
# A hard stop can skip EXIT, so also clear stale files on the next entry.
VM_WORKER_SCRIPT = r"""
set -eu
workspace=$1
keep=$2
target=$3
archive=$4
digest=$5
shift 5
cd "$workspace"
# Never clear a linked directory outside the managed workspace.
test "$(pwd -P)" = "$workspace"
printf '%s  %s\n' "$digest" "$archive" | sha256sum --check --quiet - >&2
clean() {
    rm -rf --one-file-system -- Diamond inputs export
}
clean
if [ "$keep" = 1 ]; then
    echo "Keeping workspace until the next build: $workspace" >&2
else
    trap clean EXIT
fi
tar -xzf "$archive"
rm -f -- "$archive"
# Stdout is exclusively the binary result stream.
"$@" </dev/null >&2
if [ "$target" != kernel-refresh ]; then
    tar -czf - -C export .
fi
"""


def mac_build(args, destination, loader_id=None):
    if platform.machine() not in ("x86_64", "arm64", "aarch64"):
        raise ValueError("unsupported macOS host architecture for Multipass")
    if args.kernel_work:
        raise ValueError("--kernel-work is a Linux-only path; the Mac pipeline isolates board outputs in the VM")
    # Both boards and kernel-refresh share the lifecycle lock. A daemon/RPC
    # failure is not evidence that a VM is missing, and never triggers launch.
    with kernel_source._lock(args.work_root / "multipass-lifecycle.lock"):
        multipass_host.ensure_vm(args.vm, args.jobs)
    remote = vm_workspace(args.target, args.architecture)
    with tempfile.TemporaryDirectory(prefix="vm-transfer-", dir=args.stage) as temporary:
        local = Path(temporary)
        clients = vm_clients(args)
        go = getattr(args, "go", "go")
        if "DIAMOND_VAULT_CLIENT" in clients:
            run([sys.executable, REPO / "apps/vault/build.py", local / "diamond-vault", go, str(args.architecture)])
        if "DIAMOND_OTA_CLIENT" in clients:
            run([go, "build", "-buildvcs=false", "-trimpath",
                 "-ldflags=-s -w", "-o", local / "diamond-ota", "."], cwd=REPO / "device/common/ota-client",
                env={**os.environ, "GOOS": "linux", "GOARCH": "arm", "GOARM": "7", "CGO_ENABLED": "0"})
            run([go, "build", "-buildvcs=false", "-trimpath",
                 "-ldflags=-s -w", "-o", local / "neogeo", "."], cwd=REPO / "apps/neogeo",
                env={**os.environ, "GOOS": "linux", "GOARCH": "arm64" if args.architecture == 64 else "arm",
                     "GOARM": "7", "CGO_ENABLED": "0"})
        source = local / "input.tar.gz"
        source_archive(source, args, local)
        run(["multipass", "exec", args.vm, "--", "mkdir", "-p", remote])
        arm64 = args.target in ("alcatel-pixi7", "apps") and args.architecture == 64
        marker = VM_DEPENDENCIES_MARKER + ("-arm64" if arm64 else "")
        packages = VM_DEPENDENCIES + (VM_ARM64_DEPENDENCIES if arm64 else ())
        dependencies = subprocess.run(["multipass", "exec", args.vm, "--", "sh", "-c",
                                       'test -f "$1" && command -v veritysetup >/dev/null '
                                       '&& command -v mkfs.fat >/dev/null && command -v mmd >/dev/null',
                                       "diamond-dependencies", marker],
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if dependencies.returncode:
            run(["multipass", "exec", args.vm, "--", "sudo", "apt-get", "update"])
            run(["multipass", "exec", args.vm, "--", "sudo", "env", "DEBIAN_FRONTEND=noninteractive",
                 "apt-get", "install", "-y", *packages])
            run(["multipass", "exec", args.vm, "--", "touch", marker, *([VM_DEPENDENCIES_MARKER] if arm64 else [])])
        worker = vm_worker_command(args, remote, loader_id)
        keep = "1" if os.environ.get("DIAMOND_KEEP_VM_RUN") == "1" else "0"
        # Multipass exec can truncate large stdin streams. Upload before taking
        # the lock, using a separate file for each caller waiting on this slot.
        archive = f"{VM_ROOT}/input-{uuid.uuid4().hex}.tar.gz"
        digest = sha256(source)
        try:
            run(["multipass", "transfer", source, f"{args.vm}:{archive}"])
            with (local / "output.tar.gz").open("wb") as output:
                run([*worker[:4], "flock", "--exclusive", "--no-fork", remote,
                     "sh", "-c", VM_WORKER_SCRIPT, "diamond-worker", remote, keep, args.target,
                     archive, digest, *worker[4:]], stdin=subprocess.DEVNULL, stdout=output)
        except (OSError, subprocess.SubprocessError, KeyboardInterrupt):
            # An interrupted upload or launch can leave a partial archive.
            try:
                run(["multipass", "exec", args.vm, "--", "rm", "-f", "--", archive], timeout=30)
            except (OSError, subprocess.SubprocessError) as exc:
                print(f"Could not remove VM upload {archive}: {exc}", file=sys.stderr)
            raise
        if args.target == "kernel-refresh":
            return
        imported = local / "package"
        imported.mkdir()
        safe_extract(local / "output.tar.gz", imported)
        verify_checksums(imported)
        if args.target in ("apps", "joinet-j13"):
            shutil.copytree(imported, destination, dirs_exist_ok=True)
            return
        report = json.loads((imported / "kernel-source.json").read_text())
        validate_source_receipt(args, report)
        if args.target == "alcatel-pixi7":
            validate_alcatel_package(args, imported, report)
        if args.target == "j36-ultra" and not args.kernel_only:
            j36_package(args, imported, destination)
            shutil.copy2(imported / update_package.VERSION_FILE, destination)
            attach_source_receipt(destination, report, args)
        else:
            shutil.copytree(imported, destination, dirs_exist_ok=True)


def main(argv=None):
    args = parse_args(argv)
    if args.target == "alcatel-pixi7" and args.architecture == 64 and not args.worker:
        print("Experimental Pixi 7 ARM64 build. Stock bootloader AArch64 handoff is unverified. "
              "The flash tool accepts ARM32 packages.", file=sys.stderr, flush=True)
    if args.check_architecture:
        print("Shared upstream source selection is architecture-independent." if args.target == "kernel-refresh" else
              f"{args.target}: ARM{args.architecture} profile ({args.kernel_arch}).")
        return 0
    try:
        args.stage.mkdir(parents=True, exist_ok=True)
        if args.target == "kernel-refresh":
            if args.host == "mac":
                mac_build(args, None)
            else:
                report = kernel_source.refresh(args.cache, args.kernel_url, args.kernel_branch)
                print(f"Refreshed {report['branch']} to Linux {report['version']} ({report['commit']}).")
            return 0
        with kernel_source._lock(args.stage / "build.lock"):
            if args.target == "alcatel-pixi7":
                capture_files(args, include_busybox=False)
            if not args.worker:
                host_tools.prepare(REPO, args.go, args.jobs)
            if args.target == "alcatel-pixi7":
                prepare_alcatel_runtime(args)
                capture_files(args)
            loader_id = None
            if args.target == "j36-ultra" and not args.kernel_only and not args.worker:
                loader_id = prepare_j36_host(args)
            if args.worker and args.package_dir == Path(vm_workspace(args.target, args.architecture)) / "export":
                # This export is already private to the locked VM transaction.
                # Keep partial images out of the persistent kernel build tree.
                args.package_dir.mkdir(mode=0o700)
                linux_build(args, args.package_dir, loader_id)
                verify_checksums(args.package_dir)
            else:
                with tempfile.TemporaryDirectory(prefix="package-run-", dir=args.stage) as temporary:
                    destination = Path(temporary)
                    if args.host == "mac":
                        mac_build(args, destination, loader_id)
                    else:
                        linux_build(args, destination, loader_id)
                    if args.worker:
                        publish(destination, args.package_dir, args.stage)
                    else:
                        publish_release(args, destination)
        print("Compiled package only; no flash command was run.", flush=True)
        return 0
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        print(f"Diamond {args.target} build failed: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Build interrupted; existing packages and reusable build state were preserved.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
