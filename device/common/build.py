#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Shared Linux/Multipass source-build pipeline for Diamond's two boards."""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import uuid

import kernel_source

REPO = Path(__file__).resolve().parents[2]
BOARDS = ("j36-ultra", "alcatel-pixi7")
DEFAULT_MAX_JOBS = 8
J36_KERNEL_FILES = ("zImage", "zImage-j36-ultra", "mt6592-j36-ultra.dtb", "kernel.config")
J36_RELEASE_FILES = ("boot.img", "mixos-apps.img", "initramfs-j36-ultra.cpio.compressed",
                     "debug-hello", "firmware-version.txt")
VM_ROOT = "/home/ubuntu/diamond-work"
VM_DEPENDENCIES_MARKER = VM_ROOT + "/dependencies-v2"
VM_DEPENDENCIES = ("build-essential", "python3", "git", "ca-certificates", "curl", "bc", "bison",
                   "flex", "libssl-dev", "libelf-dev", "libyaml-dev", "bzip2", "xz-utils", "gzip", "cpio", "ccache",
                   "device-tree-compiler", "gcc-arm-linux-gnueabihf", "g++-arm-linux-gnueabihf",
                   "rsync", "zstd", "lz4", "kmod", "e2fsprogs", "dosfstools", "cmake",
                   "meson", "ninja-build", "pkg-config", "python3-mako", "python3-ply", "python3-jinja2")


def run(command, **kwargs):
    command = list(map(str, command))
    print("+ " + shlex.join(command), flush=True)
    return subprocess.run(command, check=True, **kwargs)


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def selected_environment(board, name, default=None):
    """Shared settings win; legacy board settings keep their previous meaning."""
    prefix = "ALCATEL" if board == "alcatel-pixi7" else "J36"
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
    jobs = max(1, min(DEFAULT_MAX_JOBS, os.cpu_count() or 1))
    try:
        flags = shlex.split(os.environ.get("MAKEFLAGS", ""))
    except ValueError:
        flags = []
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


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", choices=(*BOARDS, "alcatel-9006w", "kernel-refresh"))
    parser.add_argument("--kernel-only", action="store_true")
    parser.add_argument("--mali", action="store_true", help="J36 release mode (also the default)")
    parser.add_argument("--host", choices=("auto", "linux", "mac"), default="auto")
    parser.add_argument("--vm")
    parser.add_argument("--jobs", type=int)
    parser.add_argument("--work-root", type=Path)
    parser.add_argument("--stage", type=Path, help="Override this board's work directory")
    parser.add_argument("--package-dir", type=Path)
    parser.add_argument("--output", type=Path, help="Alcatel boot image output path")
    parser.add_argument("--kernel-url")
    parser.add_argument("--kernel-branch")
    parser.add_argument("--update-kernel", action="store_true")
    parser.add_argument("--input-dir", type=Path)
    parser.add_argument("--capture", type=Path)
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
    if args.panel not in ("preferred", "hx8279a", "txd-boe"):
        parser.error("ALCATEL_PANEL must be preferred, hx8279a or txd-boe")
    if args.jobs is None:
        try:
            args.jobs = default_jobs(args.target)
        except ValueError as exc:
            parser.error(str(exc))
    if args.jobs < 1:
        parser.error("--jobs must be positive")
    if args.target != "j36-ultra" and args.mali:
        parser.error("--mali belongs to the J36 MediaTek board")
    if args.kernel_only and args.mali:
        parser.error("choose --kernel-only or --mali")
    if args.target != "alcatel-pixi7" and args.output:
        parser.error("--output is an Alcatel boot-image path; use --package-dir for J36")
    args.kernel_url = args.kernel_url or selected_environment(args.target, "KERNEL_URL", kernel_source.DEFAULT_URL)
    args.kernel_branch = args.kernel_branch or selected_environment(args.target, "KERNEL_BRANCH", kernel_source.DEFAULT_BRANCH)
    update = selected_environment(args.target, "UPDATE_KERNEL", "0")
    if update not in ("0", "1"):
        parser.error("DIAMOND_UPDATE_KERNEL / legacy UPDATE_KERNEL must be 0 or 1")
    args.update_kernel = args.update_kernel or update == "1"
    args.vm = args.vm or selected_environment(args.target, "VM", "darkos-r36")
    if not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9-]{0,62}", args.vm):
        parser.error("invalid Multipass instance name")
    args.work_root = (args.work_root or Path(os.environ.get("DIAMOND_WORK_ROOT", REPO / "build/stage/diamond"))).expanduser().resolve()
    legacy_work = os.environ.get("J36_WORK_DIR") if args.target == "j36-ultra" else None
    board_work = REPO / "build/stage/j36-ultra" if args.target == "j36-ultra" else args.work_root / "boards" / args.target
    args.stage = (args.stage or (Path(legacy_work) if legacy_work else board_work)).expanduser().resolve()
    package_env = os.environ.get("J36_PACKAGE_DIR" if args.target == "j36-ultra" else "ALCATEL_PACKAGE_DIR")
    args.package_dir = (args.package_dir or (args.output.parent if args.output else None)
                        or (Path(package_env) if package_env else REPO / "build/package" / args.target)).expanduser().resolve()
    args.output_name = args.output.name if args.output else "boot.img"
    if args.output_name in (".", "..", "SHA256SUMS", "kernel-source.json"):
        parser.error("boot output filename conflicts with package metadata")
    args.input_dir = (args.input_dir or Path(os.environ.get("ALCATEL_INPUT_DIR", REPO / "firmware/alcatel-9006w"))).expanduser().resolve()
    args.capture = (args.capture or args.input_dir / "capture.json").expanduser().resolve()
    args.busybox = (args.busybox or Path(os.environ.get("ALCATEL_BUSYBOX", args.input_dir / "busybox"))).expanduser().resolve()
    args.cache = Path(os.environ.get("DIAMOND_KERNEL_CACHE", args.work_root / "kernel-cache")).expanduser().resolve()
    if args.host == "auto":
        args.host = {"Linux": "linux", "Darwin": "mac"}.get(platform.system())
        if args.host is None:
            parser.error("build on Linux or macOS with Multipass")
    for destination in (args.stage, args.package_dir):
        for protected in (REPO / "device", REPO / "MVII", REPO / "apps", REPO / "tools", args.input_dir, args.capture.parent):
            protected = protected.resolve()
            if destination == protected or destination in protected.parents or protected in destination.parents:
                parser.error(f"build destination overlaps source or captured inputs: {destination}")
    if args.stage == args.package_dir or args.stage in args.package_dir.parents or args.package_dir in args.stage.parents:
        parser.error("board stage and published package must be separate directories")
    return args


def package_files(directory):
    files = []
    for path in sorted(directory.rglob("*")):
        if path.is_symlink() or not (path.is_dir() or path.is_file()):
            raise ValueError(f"package contains a link or special file: {path}")
        if path.is_file() and path.relative_to(directory).as_posix() != "SHA256SUMS":
            files.append(path)
    return files


def write_checksums(directory):
    files = package_files(directory)
    if not files:
        raise ValueError("cannot publish an empty package")
    (directory / "SHA256SUMS").write_text("".join(
        f"{sha256(path)}  {path.relative_to(directory).as_posix()}\n" for path in files))


def verify_checksums(directory, complete=True, required=()):
    expected = {path.relative_to(directory).as_posix() for path in package_files(directory)}
    seen = set()
    for line in (directory / "SHA256SUMS").read_text().splitlines():
        if "  " not in line:
            raise ValueError("malformed package checksum inventory")
        digest, name = line.split("  ", 1)
        if not re.fullmatch(r"[0-9a-f]{64}", digest) or name not in expected or name in seen:
            raise ValueError("unexpected or duplicate package checksum entry")
        if sha256(directory / name) != digest:
            raise ValueError(f"package checksum mismatch: {name}")
        seen.add(name)
    if (complete and seen != expected) or not set(required).issubset(seen):
        raise ValueError("package checksum inventory is incomplete")


def attach_source_receipt(directory, report, args):
    receipt = dict(report, board=args.target, kernel_only=args.kernel_only,
                   build_pipeline="device/common/build.py", hardware_boot_tested=False)
    kernel_source._atomic_json(directory / "kernel-source.json", receipt)
    write_checksums(directory)


def validate_alcatel_package(args, directory, source_report):
    """Bind compiled products to the selected source and this tablet's capture."""
    capture = json.loads(args.capture.read_text())
    manifest_path = directory / "kernel-build-manifest.json"
    manifest = json.loads(manifest_path.read_text())
    if (manifest.get("schema") != "diamond.alcatel9006w.kernel-build.v1"
            or manifest.get("profile") != "msm8916-mainline" or manifest.get("arch") != "arm"):
        raise ValueError("Alcatel package is not the requested mainline ARM32 board profile")
    source = manifest.get("source", {})
    if source.get("commit") != source_report["commit"] or source.get("url") != source_report["url"]:
        raise ValueError("Alcatel compiled source differs from the shared pipeline selection")
    if manifest.get("stock_boot_sha256") != capture["boot"]["sha256"]:
        raise ValueError("Alcatel kernel products do not match the validated stock capture")
    if args.kernel_only:
        return
    image = directory / args.output_name
    metadata = json.loads(image.with_suffix(image.suffix + ".json").read_text())
    inputs = metadata.get("inputs", {})
    if (inputs.get("stock_boot_sha256") != capture["boot"]["sha256"]
            or inputs.get("kernel_build_manifest_sha256") != sha256(manifest_path)):
        raise ValueError("Alcatel boot metadata is not bound to its capture and compiled kernel products")
    if inputs.get("kernel_origin") != "source-built" or metadata.get("runtime", {}).get("kind") != "diamond":
        raise ValueError("Alcatel boot package does not contain the requested source-built Diamond runtime")
    if metadata.get("sha256") != sha256(image):
        raise ValueError("Alcatel boot image differs from its metadata")


def publish(staged, destination, work):
    """Publish a complete directory; retain the preceding package in board work."""
    verify_checksums(staged)
    destination.parent.mkdir(parents=True, exist_ok=True)
    new = Path(tempfile.mkdtemp(prefix="diamond-package-", dir=destination.parent))
    previous = None
    try:
        shutil.copytree(staged, new, dirs_exist_ok=True)
        if destination.exists() or destination.is_symlink():
            if destination.is_symlink() or not destination.is_dir():
                raise ValueError(f"package output is not a regular directory: {destination}")
            previous = work / "previous-packages" / uuid.uuid4().hex
            previous.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(destination), str(previous))
        try:
            os.replace(new, destination)
        except BaseException:
            if previous is not None and not destination.exists():
                shutil.move(str(previous), str(destination))
            raise
    finally:
        if new.exists():
            shutil.rmtree(new)
    print(f"Published {destination}", flush=True)
    if previous:
        print(f"Previous package preserved in {previous}", flush=True)


def prepare_j36_host(args):
    run([sys.executable, REPO / "device/j36-ultra/generate-localized-font.py"], cwd=REPO)
    environment = dict(os.environ, LK_HEADLESS="0", LK_DISPLAY_TEST="0",
                       LK_STOCK_RECOVERY="0", LK_PANEL="jd9365")
    run(["bash", REPO / "MVII/lk/build.sh", args.stage / "release-lk"], env=environment, cwd=REPO)
    return sha256(args.stage / "release-lk/mixos-lk.img")


def j36_package(args, artifacts, destination):
    # The legacy worker hashes its kernel and image products, but debug-hello
    # is built separately. The common pipeline hashes that file in the export.
    verify_checksums(artifacts, complete=False,
                     required=(*J36_KERNEL_FILES, *[name for name in J36_RELEASE_FILES if name != "debug-hello"]))
    run([sys.executable, REPO / "device/j36-ultra/build-update.py", destination, artifacts,
         args.stage / "release-lk/mixos-lk.img", REPO / "tools/boot/MVIIFlash.bin"], cwd=REPO)
    tools = destination / "tools"
    tools.mkdir()
    for name in ("mixos-debug", "mixos-media"):
        shutil.copy2(REPO / "tools" / (name + ".py"), tools / name)
        (tools / name).chmod(0o755)
    examples = destination / "examples/usb-debug"
    examples.mkdir(parents=True)
    shutil.copy2(artifacts / "debug-hello", examples / "hello")
    (examples / "hello").chmod(0o755)
    for name in ("message.txt", "expected-result.txt"):
        shutil.copy2(REPO / "device/j36-ultra/examples/usb-debug" / name, examples / name)


def linux_build(args, destination, loader_id=None):
    report = kernel_source.prepare(args.cache, args.stage / "kernel-sources", args.kernel_url,
                                   args.kernel_branch, update=args.update_kernel)
    environment = dict(os.environ, DIAMOND_KERNEL_SOURCE=report["source_directory"],
                       DIAMOND_KERNEL_URL=report["url"], DIAMOND_KERNEL_BRANCH=report["branch"],
                       DIAMOND_UPDATE_KERNEL="0", PYTHONDONTWRITEBYTECODE="1")
    if args.target == "j36-ultra":
        environment.update(J36_WORK_DIR=str(args.stage), J36_JOBS=str(args.jobs),
                           J36_APP_SMP=os.environ.get("J36_APP_SMP", "staged"))
        if loader_id:
            environment["J36_LK_ID"] = loader_id
        run(["bash", REPO / "device/j36-ultra/build-in-vm.sh",
             "--kernel-only" if args.kernel_only else "--mali"], env=environment, cwd=REPO)
        artifacts = args.stage / "artifacts"
        if args.worker or args.kernel_only:
            names = J36_KERNEL_FILES + (() if args.kernel_only else J36_RELEASE_FILES)
            if not args.kernel_only:
                verify_checksums(artifacts, complete=False,
                                 required=[name for name in names if name != "debug-hello"])
            for name in names:
                shutil.copy2(artifacts / name, destination / name)
        else:
            j36_package(args, artifacts, destination)
    else:
        command = [sys.executable, REPO / "device/alcatel-9006w/build-diamond.py", "--host", "linux",
                   "--kernel-source", report["source_directory"], "--input-dir", args.input_dir,
                   "--capture", args.capture, "--busybox", args.busybox,
                   "--stage", args.stage / "runtime", "--output", destination / args.output_name,
                   "--jobs", args.jobs, "--go", args.go, "--panel", args.panel]
        if args.kernel_only:
            command.append("--kernel-only")
        for name in ("cross_compile", "kernel_work", "cargo", "rustc"):
            if getattr(args, name):
                command += ["--" + name.replace("_", "-"), getattr(args, name)]
        run(command, env=environment, cwd=REPO)
        verify_checksums(destination)
        validate_alcatel_package(args, destination, report)
    attach_source_receipt(destination, report, args)


def capture_files(args):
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
    if not args.kernel_only:
        if not args.busybox.is_file():
            raise ValueError("matching BusyBox is missing; run make alcatel-busybox")
        files["busybox"] = args.busybox
    return files


def source_archive(path, args):
    selections = ([REPO / "device/common"] if args.target == "kernel-refresh" else
                  [REPO / "build-j36-ultra-dtb.sh", REPO / "device/common", REPO / "device/j36-ultra",
                   REPO / "device/alcatel-9006w", REPO / "apps/openxcloud"])
    with tarfile.open(path, "w:gz") as archive:
        for selection in selections:
            candidates = sorted(selection.rglob("*")) if selection.is_dir() else [selection]
            for candidate in candidates:
                relative = candidate.relative_to(REPO)
                if any(part in ("target", ".git", "__pycache__") for part in relative.parts):
                    continue
                if candidate.is_file() and not candidate.is_symlink() and candidate.suffix != ".pyc":
                    archive.add(candidate, arcname="Diamond/" + relative.as_posix(), recursive=False)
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
    for name in ("SOURCE_DATE_EPOCH", "J36_APP_SMP", "J36_FORCE_DTB", "J36_ARM_SYSROOT"):
        if os.environ.get(name):
            command.append(name + "=" + os.environ[name])
    if loader_id:
        command.append("J36_LK_ID=" + loader_id)
    command += ["python3", remote + "/Diamond/device/common/build.py", args.target,
                "--host", "linux", "--worker", "--work-root", VM_ROOT,
                "--package-dir", remote + "/export", "--jobs", str(args.jobs),
                "--kernel-url", args.kernel_url, "--kernel-branch", args.kernel_branch]
    if args.target == "j36-ultra":
        # Keep the established ARMhf sysroot, Mesa and app caches in the
        # existing J36 VM. Only upstream kernel objects are shared with Alcatel.
        command += ["--stage", "/home/ubuntu/j36-ultra-work"]
    if args.update_kernel:
        command.append("--update-kernel")
    if args.kernel_only:
        command.append("--kernel-only")
    if args.target == "alcatel-pixi7":
        command += ["--input-dir", remote + "/inputs", "--capture", remote + "/inputs/capture.json",
                    "--busybox", remote + "/inputs/busybox", "--output", remote + "/export/" + args.output_name,
                    "--go", args.go, "--panel", args.panel]
        for name in ("cross_compile", "cargo", "rustc"):
            if getattr(args, name):
                command += ["--" + name.replace("_", "-"), str(getattr(args, name))]
    return command


def mac_build(args, destination, loader_id=None):
    if platform.machine() not in ("x86_64", "arm64", "aarch64"):
        raise ValueError("unsupported macOS host architecture for Multipass")
    if not shutil.which("multipass"):
        raise ValueError("macOS builds require Multipass; both boards use the same Linux VM")
    if args.kernel_work:
        raise ValueError("--kernel-work is a Linux-only path; the Mac pipeline isolates board outputs in the VM")
    info = subprocess.run(["multipass", "info", args.vm], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if info.returncode:
        run(["multipass", "launch", "24.04", "--name", args.vm, "--cpus", str(min(8, args.jobs)),
             "--memory", "8G", "--disk", "40G"])
    run(["multipass", "start", args.vm])
    token = uuid.uuid4().hex
    remote = VM_ROOT + "/runs/" + token
    remote_input = "/tmp/diamond-" + token + "-input.tar.gz"
    remote_output = "/tmp/diamond-" + token + "-output.tar.gz"
    with tempfile.TemporaryDirectory(prefix="vm-transfer-", dir=args.stage) as temporary:
        local = Path(temporary)
        source_archive(local / "input.tar.gz", args)
        run(["multipass", "transfer", local / "input.tar.gz", args.vm + ":" + remote_input])
        run(["multipass", "exec", args.vm, "--", "mkdir", "-p", remote])
        run(["multipass", "exec", args.vm, "--", "tar", "-xzf", remote_input, "-C", remote])
        dependencies = subprocess.run(["multipass", "exec", args.vm, "--", "test", "-f", VM_DEPENDENCIES_MARKER],
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if dependencies.returncode:
            run(["multipass", "exec", args.vm, "--", "sudo", "apt-get", "update"])
            run(["multipass", "exec", args.vm, "--", "sudo", "env", "DEBIAN_FRONTEND=noninteractive",
                 "apt-get", "install", "-y", *VM_DEPENDENCIES])
            run(["multipass", "exec", args.vm, "--", "touch", VM_DEPENDENCIES_MARKER])
        run(vm_worker_command(args, remote, loader_id))
        if args.target == "kernel-refresh":
            run(["multipass", "exec", args.vm, "--", "rm", "-rf", "--", remote, remote_input])
            return
        run(["multipass", "exec", args.vm, "--", "tar", "-czf", remote_output, "-C", remote + "/export", "."])
        run(["multipass", "transfer", args.vm + ":" + remote_output, local / "output.tar.gz"])
        imported = local / "package"
        imported.mkdir()
        safe_extract(local / "output.tar.gz", imported)
        verify_checksums(imported)
        report = json.loads((imported / "kernel-source.json").read_text())
        if report.get("board") != args.target or report.get("branch") != args.kernel_branch or report.get("url") != args.kernel_url:
            raise ValueError("VM source receipt differs from requested board or source selection")
        if args.target == "alcatel-pixi7":
            validate_alcatel_package(args, imported, report)
        if args.target == "j36-ultra" and not args.kernel_only:
            j36_package(args, imported, destination)
            attach_source_receipt(destination, report, args)
        else:
            shutil.copytree(imported, destination, dirs_exist_ok=True)
        run(["multipass", "exec", args.vm, "--", "rm", "-rf", "--", remote, remote_input, remote_output])


def main(argv=None):
    args = parse_args(argv)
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
                capture_files(args)
            loader_id = None
            if args.target == "j36-ultra" and not args.kernel_only and not args.worker:
                loader_id = prepare_j36_host(args)
            with tempfile.TemporaryDirectory(prefix="package-run-", dir=args.stage) as temporary:
                destination = Path(temporary)
                if args.host == "mac":
                    mac_build(args, destination, loader_id)
                else:
                    linux_build(args, destination, loader_id)
                publish(destination, args.package_dir, args.stage)
        print("Compiled package only; no flash command was run.", flush=True)
        return 0
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        print(f"Diamond {args.target} build failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
