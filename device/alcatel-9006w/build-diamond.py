#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Compile the 9006W kernel/drivers and Diamond UI, then package boot and apps.

This is the Alcatel board hook of the shared J36-derived build pipeline. The
normal target compiles the selected upstream kernel, its board drivers and the
Diamond UI. The bundled model supplies reviewed bootloader and board facts;
explicit --capture preserves the older per-unit workflow. macOS delegates to
the shared Linux VM runner.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from types import SimpleNamespace

from build import default_jobs
from gpt import load_capture
from device_profile import DEFAULT, binding, is_device, load_device, load_layout
from kernel_products import kernel_release, load_products
from safe_output import check_output_paths, write_atomic

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
GO_VERSION = "1.25.5"
GO_ARCHIVES = {
    "x86_64": ("amd64", "9e9b755d63b36acf30c12a9a3fc379243714c1c6d3dd72861da637f336ebb35b"),
    "aarch64": ("arm64", "b00b694903d126c588c378e72d3545549935d3982635ba3f7a964c9fa23fe3b9"),
}
PACKAGE_FILES = {"dashboard", "dashboard.json", "diamond-target", "driver-config-report.json",
                 "splash.img", "splash-image.json",
                 "kernel-build-manifest.json", "kernel.config", "diamond-build.json",
                 "kernel-config-report.json", "kernel-dt-report.json",
                 "emmc-bootlog.json",
                 "rawprogram0.xml", "rawprogram0.xml.json", "diamond-apps.img", "apps-image.json",
                 "apps-build.json", "apps-runtime.conf", "rawprogram-apps.xml", "rawprogram-apps.xml.json",
                 "application-runtime.json", "oem-firmware.json", "storage-profile.json",
                 "prog_firehose.mbn", "firmware-version.txt"}


def run(command, **kwargs):
    print("+ " + " ".join(map(str, command)), flush=True)
    return subprocess.run(list(map(str, command)), check=True, **kwargs)


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def module(name, filename):
    spec = importlib.util.spec_from_file_location(name, HERE / filename)
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value


def prepare_go(requested, stage, ui_builder):
    executable = shutil.which(requested) if requested else None
    if executable:
        try:
            result = subprocess.run([executable, "version"], capture_output=True, text=True,
                                    stdin=subprocess.DEVNULL, timeout=10, check=True)
            version = re.search(r"\bgo(\d+)\.(\d+)(?:\.|\s)", result.stdout)
            if version and tuple(map(int, version.groups())) >= (1, 23):
                return str(Path(executable).resolve())
        except (OSError, subprocess.SubprocessError):
            pass
    if requested not in (None, "go"):
        raise ValueError(f"requested Go compiler is unavailable or older than 1.23: {requested}")
    if platform.system() != "Linux" or platform.machine() not in GO_ARCHIVES:
        raise ValueError("install Go 1.23+ or pass --go /path/to/go")
    architecture, digest = GO_ARCHIVES[platform.machine()]
    filename = f"go{GO_VERSION}.linux-{architecture}.tar.gz"
    record = {"filename": filename, "sha256": digest, "url": "https://go.dev/dl/" + filename}
    destination = stage / "go-toolchain"
    marker = destination / "diamond-toolchain.json"
    if destination.exists():
        if not marker.is_file() or json.loads(marker.read_text()) != record:
            raise ValueError(f"unrecognized Go toolchain directory preserved: {destination}")
        return str(destination / "bin/go")
    archive = ui_builder.download_component(record, stage / "host-toolchain-downloads")
    with tempfile.TemporaryDirectory(prefix="go-install-", dir=stage) as temporary:
        unpack = Path(temporary)
        with tarfile.open(archive, "r:gz") as source:
            members = source.getmembers()
            if len(members) > 100000 or sum(max(0, m.size) for m in members) > 1024**3:
                raise ValueError("Go archive exceeds extraction bounds")
            for item in members:
                name = PurePosixPath(item.name)
                if (name.is_absolute() or ".." in name.parts or not name.parts or name.parts[0] != "go"
                        or not (item.isdir() or item.isfile())):
                    raise ValueError("unsupported path or link in Go archive")
            source.extractall(unpack, members=members)
        (unpack / "go/diamond-toolchain.json").write_text(json.dumps(record, indent=2) + "\n")
        os.replace(unpack / "go", destination)
    return str(destination / "bin/go")


def checked_inputs(args):
    args.input_dir = args.input_dir.expanduser().resolve()
    args.stage = args.stage.expanduser().resolve()
    args.output = args.output.expanduser().resolve()
    if args.output.name in PACKAGE_FILES | {"SHA256SUMS"} or args.output.name + ".json" in PACKAGE_FILES:
        raise ValueError("boot output name conflicts with another required package file")
    args.device = getattr(args, "device", None)
    if args.capture is not None and args.device is not None:
        raise ValueError("choose --device or the legacy per-unit --capture")
    if args.capture is not None:
        args.capture = args.capture.expanduser().resolve(strict=True)
        args.board_input = args.capture
        capture = load_capture(args.capture)
        stock = args.capture.parent / capture["boot"]["filename"]
    else:
        args.device = (args.device or DEFAULT).expanduser().resolve(strict=True)
        args.board_input = args.device
        capture = load_device(args.device)
        stock = None
    args.busybox = (args.busybox or args.input_dir / "busybox").expanduser().resolve()
    if not args.kernel_only and not args.busybox.is_file():
        raise ValueError("matching static BusyBox is missing; run make alcatel-busybox first")
    protected = [HERE, REPO / "device/j36-ultra/rust", REPO / "device/j36-ultra/assets", args.input_dir, args.board_input.parent]
    if args.stage == REPO.resolve() or args.stage in REPO.resolve().parents:
        raise ValueError("build stage must not be the repository root or one of its ancestors")
    for root in protected:
        if args.stage == root.resolve() or root.resolve() in args.stage.parents:
            raise ValueError(f"build stage must not be inside sources or captures: {args.stage}")
        if args.output == root.resolve() or root.resolve() in args.output.parents:
            raise ValueError("boot output must not be inside sources or captured inputs")
    if args.stage in args.board_input.parents:
        raise ValueError("build stage must not contain the board inputs")
    check_output_paths([args.output, args.output.with_suffix(args.output.suffix + ".json")],
                       protected + [p for p in (args.board_input, stock, args.busybox) if p is not None])
    return capture, stock


def input_options(args):
    return ["--device", args.device] if getattr(args, "device", None) else ["--capture", args.capture]


def board_input(args):
    return getattr(args, "board_input", None) or getattr(args, "device", None) or args.capture


def linux_build(args, stock):
    args.stage.mkdir(parents=True, exist_ok=True)
    source = args.kernel_source or (Path(os.environ["DIAMOND_KERNEL_SOURCE"])
                                   if os.environ.get("DIAMOND_KERNEL_SOURCE") else None)
    bits = args.architecture
    armhf = "arm-linux-gnueabihf-"
    cross = args.cross_compile or os.environ.get("CROSS_COMPILE") or ("aarch64-linux-gnu-" if bits == 64 else armhf)
    if source is None:
        common = module("diamond_kernel_source", "../common/kernel_source.py")
        values = common.prepare(
            Path(os.environ.get("DIAMOND_KERNEL_CACHE", REPO / "build/stage/cache/kernel")),
            args.stage / "kernel-sources",
            os.environ.get("DIAMOND_KERNEL_URL", common.DEFAULT_URL),
            os.environ.get("DIAMOND_KERNEL_BRANCH", common.DEFAULT_BRANCH),
            os.environ.get("DIAMOND_UPDATE_KERNEL", "0").lower() in ("1", "yes", "true"))
        source = Path(values["source_directory"])
        write_atomic(args.stage / "kernel-source.json", (json.dumps(values, indent=2) + "\n").encode())
    source = source.expanduser().resolve(strict=True)
    kernel_work = (args.kernel_work or args.stage / "kernel-products").expanduser().resolve()
    run([sys.executable, HERE / "mainline/build.py", "--architecture", str(bits), "--source", source, "--cross-compile", cross,
         "--output-dir", kernel_work, "--jobs", str(args.jobs),
         *input_options(args), *(["--stock-boot", stock] if stock is not None else []),
         "--panel", getattr(args, "panel", "preferred")])
    kernel_manifest = kernel_work / "manifest.json"
    if args.kernel_only:
        export_kernel_products(kernel_manifest, args.output.parent,
                               [p for p in (stock, board_input(args), args.busybox, HERE, source) if p is not None])
        print(f"Compiled kernel and driver products: {args.output.parent}", flush=True)
        return

    ui_builder = module("alcatel_ui_builder", "build-diamond-ui.py")
    dashboard = args.stage / "runtime/dashboard"
    ui_report = ui_builder.build_ui(dashboard, args.stage / "ui-build", cargo=args.cargo,
                                   rustc=args.rustc, prepare_toolchain=not bool(args.cargo or args.rustc))
    go = prepare_go(args.go, args.stage, ui_builder)
    boot_builder = module("alcatel_apps_boot_builder", "build.py")
    helper_args = SimpleNamespace(go=go, arch="arm", stage=args.stage / "runtime")
    helper = boot_builder.build_target_helper(helper_args, [p for p in (stock, board_input(args), args.busybox, dashboard) if p is not None])
    products, kernel_report = load_products(kernel_manifest)
    sys.path.append(str(HERE.parent / "common"))
    import board_drivers
    compiler = armhf if bits == 64 else cross
    if getattr(args, "board_only", False):
        receipt = application_report = supervisor = None
        driver_work = args.stage / "board-sdk"
    else:
        import tablet_apps
        # Paired builds can reuse the SDK prepared by the apps worker.
        arch = tablet_apps.ARCH[bits]
        cache = Path(os.environ.get("DIAMOND_SHARED_BUILD_CACHE") or
                     REPO / "build/stage/diamond/shared-build-cache" / arch)
        receipt, application_report, supervisor = tablet_apps.build(
            args.output.parent, cache, bits=bits, jobs=args.jobs, compiler=compiler,
            box_compiler=cross + "gcc", supervisor_output=args.stage / "diamond-app-supervisor")
        driver_work = cache / "tablet-apps" / arch / "app-runtime"
    with tempfile.TemporaryDirectory(prefix="boot-drivers-", dir=args.stage) as temp:
        drivers = Path(temp)
        board_drivers.build(drivers, driver_work, compiler, bits == 64)
        assemble_release(args, stock, kernel_manifest, products, kernel_report,
                         dashboard, ui_report, helper, receipt, application_report, supervisor, drivers)


def assemble_release(args, stock, kernel_manifest, products, kernel_report,
                     dashboard, ui_report, helper, receipt, application_report, supervisor, drivers):
    """Use the same checked packers for compiled products and their apps pair.

    linux_build supplies freshly compiled inputs. Separating final assembly
    also permits bounded integration validation with those exact recorded
    products, without duplicating the kernel, compiler or application SDK.
    """
    board_only = getattr(args, "board_only", False)
    release = kernel_release(kernel_report)
    version = "Diamond alcatel-pixi7 " + ("arm64 " if kernel_report["arch"] == "arm64" else "") + release
    from radio_firmware import profile_for_capture as firmware_profile_for_capture, render_profile as render_firmware_profile
    from storage_profile import profile_for_capture as storage_profile_for_capture, render_profile as render_storage_profile
    firmware_report = firmware_profile_for_capture(board_input(args))
    data_report = storage_profile_for_capture(board_input(args))
    firmware_profile = args.stage / "firmware-profile.conf"
    storage_profile = args.stage / "storage-profile.conf"
    write_atomic(firmware_profile, render_firmware_profile(firmware_report).encode("ascii"))
    write_atomic(storage_profile, render_storage_profile(data_report).encode("ascii"))
    write_atomic(args.stage / "oem-firmware.json", (json.dumps(firmware_report, indent=2) + "\n").encode())
    write_atomic(args.stage / "storage-profile.json", (json.dumps(data_report, indent=2) + "\n").encode())
    runtime_args = []
    if not board_only:
        runtime_report = args.stage / "application-runtime.json"
        write_atomic(runtime_report, (json.dumps(application_report, indent=2) + "\n").encode())
        apps_builder = module("alcatel_apps_builder", "apps.py")
        apps_report, apps_config = apps_builder.bind_apps(
            board_input(args), kernel_report, args.output.parent, args.stage / "apps",
            receipt, application_report)
        runtime_args = ["--apps-config", apps_config, "--application-supervisor", supervisor,
                        "--firmware-profile", firmware_profile]
    run([sys.executable, HERE / "build.py", "--kernel-build-manifest", kernel_manifest,
         "--input-dir", args.input_dir, *input_options(args), "--busybox", args.busybox,
         "--runtime", "diamond", "--dashboard", dashboard, "--target-helper", helper,
         "--board-drivers", drivers, "--storage-profile", storage_profile, *runtime_args,
         "--stage", args.stage / "image", "--output", args.output])

    package = args.output.parent
    exports = {
        "dashboard": dashboard,
        "dashboard.json": dashboard.with_suffix(dashboard.suffix + ".json"),
        "diamond-target": helper,
        "driver-config-report.json": args.stage / "image/driver-config-report.json",
        "kernel-build-manifest.json": kernel_manifest,
        "oem-firmware.json": args.stage / "oem-firmware.json",
        "storage-profile.json": args.stage / "storage-profile.json",
    }
    programmer = HERE / "firehose/prog_firehose.mbn"
    if sha256(programmer) != "9da07dbe925d832a93a9aae02b7a3f1837adce443f8af4833d38d65c606c74c4":
        raise ValueError("The packaged OEM programmer differs from the validated 9006W loader")
    if not board_only:
        exports["apps-runtime.conf"] = apps_config
        exports["application-runtime.json"] = runtime_report
    exports["prog_firehose.mbn"] = programmer
    exports["kernel.config"] = products["config"]
    exports["kernel-config-report.json"] = products["config_report"]
    exports["kernel-dt-report.json"] = products["dt_report"]
    if "emmc_bootlog_report" in products:
        exports["emmc-bootlog.json"] = products["emmc_bootlog_report"]
    version_file = package / "firmware-version.txt"
    check_output_paths([version_file, *(package / name for name in exports)],
                       [p for p in (stock, board_input(args), args.busybox, HERE, REPO / "device/j36-ultra/rust") if p is not None])
    write_atomic(version_file, (version + "\n").encode("ascii"))
    for name, source_file in exports.items():
        destination = package / name
        write_atomic(destination, source_file.read_bytes())
        destination.chmod(0o755 if name in ("dashboard", "diamond-target") else 0o644)
    xml = package / "rawprogram0.xml"
    run([sys.executable, HERE / "generate-gpt-rawprogram.py", *input_options(args),
         "--image", args.output, "--output", xml])
    splash_report = build_microsoft_splash(package, board_input(args))
    report = {"schema": "diamond.alcatel9006w.build.v1", "revision": "r22.3.14",
              "pipeline": "diamond-shared", "kernel_profile": "msm8916-mainline",
              "architecture": 64 if kernel_report["arch"] == "arm64" else 32, "kernel_arch": kernel_report["arch"],
              "kernel_compiled_from_source": True, "kernel_source": kernel_report["source"],
              "kernel_manifest_sha256": sha256(kernel_manifest), "dashboard": ui_report,
              "boot_image": {"filename": args.output.name, "sha256": sha256(args.output),
                             "size_bytes": args.output.stat().st_size},
              "runtime": "diamond", "hardware_boot_tested": False,
              "telephony_userspace_included": not board_only,
              "application_runtime": None if board_only else "arm64+armhf" if kernel_report["arch"] == "arm64" else "verified-native-armhf",
              "radio_audio_hardware_tested": False, "poweroff_hardware_tested": False,
              "splash": splash_report,
              "flashed": False}
    if not board_only:
        report.update(apps_image=apps_report["image"], apps_release_id=apps_report["release_id"])
    write_atomic(package / "diamond-build.json", (json.dumps(report, indent=2) + "\n").encode())
    names = [args.output.name, args.output.name + ".json", "rawprogram0.xml", "rawprogram0.xml.json",
             "diamond-build.json", "splash.img", "splash-image.json", "firmware-version.txt", *exports]
    if not board_only:
        names.extend(["diamond-apps.img", "apps-image.json", "apps-build.json",
                      "rawprogram-apps.xml", "rawprogram-apps.xml.json"])
    sums = "".join(f"{sha256(package/name)}  {name}\n" for name in sorted(set(names)))
    write_atomic(package / "SHA256SUMS", sums.encode())
    kind = "board" if board_only else "boot/apps"
    print(f"Diamond {kind} package: {package}\nNo device was flashed.", flush=True)


def build_microsoft_splash(package, capture_path):
    """Pack the reproducible RGB asset with the inspected OEM raw format.

    Asset regeneration uses Pillow; ordinary board builds use only stdlib zlib.
    The host splash command independently checks live GPT/aboot and saves the
    full original partition before writing this smaller image prefix.
    """
    import zlib
    import splash
    capture = load_layout(capture_path) if is_device(capture_path) else load_capture(capture_path)
    found = [{key: p[key] for key in ("name", "start_sector", "num_sectors")}
             for p in capture["partitions"] if p["name"] == "splash"]
    if found != [{"name": "splash", "start_sector": 4915200, "num_sectors": 16384}]:
        raise ValueError("capture does not match the inspected 9006W splash partition")
    asset = REPO / "device/common/splash/alcatel-native-cw.rgb.zlib"
    encoded = splash.read_regular(asset, 4 * 1024 * 1024)
    assets = json.loads(splash.read_regular(asset.parent / "assets.json", 65536))
    expected = assets["files"][asset.name]
    if (assets.get("schema") != "diamond.microsoft-splash-assets.v1" or
            expected.get("bytes") != len(encoded) or expected.get("sha256") != sha256(asset)):
        raise ValueError("Microsoft splash asset differs from its generated inventory")
    decoder = zlib.decompressobj()
    pixels = decoder.decompress(encoded, splash.PIXEL_BYTES + 1)
    if (len(pixels) != splash.PIXEL_BYTES or not decoder.eof or
            decoder.unused_data or decoder.unconsumed_tail):
        raise ValueError("Microsoft splash asset has invalid decompressed size or trailing data")
    if (expected.get("uncompressed_bytes") != len(pixels) or
            expected.get("uncompressed_sha256") != hashlib.sha256(pixels).hexdigest()):
        raise ValueError("Microsoft splash pixels differ from their generated inventory")
    data = splash.build_splash(pixels)
    report = splash.inspect_splash(data)
    report.update(board="alcatel-pixi7", **binding(capture_path),
                  partition=found[0], artifact="splash.img", rotation="cw",
                  artwork="Microsoft four-square and wordmark; generated artwork, not an OEM signature",
                  artwork_source="device/common/splash/alcatel-native-cw.rgb.zlib",
                  artwork_source_sha256=sha256(asset), hardware_display_tested=False)
    write_atomic(package / "splash.img", data)
    write_atomic(package / "splash-image.json", (json.dumps(report, indent=2) + "\n").encode())
    return report


def export_kernel_products(manifest, package, protected):
    """Export a self-contained, hash-checked set without copying a build tree."""
    products, report = load_products(manifest)
    files = {}
    for name in ("kernel", "dt_image", "config", "config_report", "dt_report", "vmlinux", "emmc_bootlog_report"):
        if name in report:
            files[report[name]["path"]] = products[name]
    for driver in report["compiled_drivers"]:
        name = driver["object"]["path"]
        files[name] = manifest.parent / name
    if report.get("modules"):
        directory = report["modules"]["path"]
        for item in report["modules"]["files"]:
            name = str(PurePosixPath(directory) / item["path"])
            files[name] = manifest.parent / name
    files["kernel-build-manifest.json"] = manifest
    check_output_paths([package / name for name in files] + [package / "SHA256SUMS"], protected)
    for name, source_file in files.items():
        write_atomic(package / name, source_file.read_bytes())
    load_products(package / "kernel-build-manifest.json")
    sums = "".join(f"{sha256(package/name)}  {name}\n" for name in sorted(files))
    write_atomic(package / "SHA256SUMS", sums.encode())


def safe_extract_export(archive, destination):
    with tarfile.open(archive, "r:gz") as source:
        members = source.getmembers()
        if len(members) > 10000 or sum(max(0, m.size) for m in members) > 3 * 1024 * 1024 * 1024:
            raise ValueError("VM export exceeds package bounds")
        names = set()
        for item in members:
            name = PurePosixPath(item.name)
            if name.is_absolute() or ".." in name.parts or not (item.isfile() or item.isdir()):
                raise ValueError("VM export contains an unsupported path or file type")
            if name in names:
                raise ValueError("VM export contains duplicate paths")
            names.add(name)
        source.extractall(destination, members=members)


def validate_export(directory, capture):
    required = PACKAGE_FILES | {"boot.img", "boot.img.json"}
    paths = list(directory.iterdir())
    if any(not path.is_file() or path.is_symlink() for path in paths):
        raise ValueError("VM package must contain only flat regular files")
    actual = {path.name for path in paths}
    if actual != required | {"SHA256SUMS"}:
        raise ValueError("VM package file inventory differs from the required boot package")
    listed = set()
    for line in (directory / "SHA256SUMS").read_text().splitlines():
        if "  " not in line:
            raise ValueError("invalid VM checksum inventory line")
        digest, name = line.split("  ", 1)
        if not re.fullmatch(r"[0-9a-f]{64}", digest) or name not in required or name in listed:
            raise ValueError("invalid, unexpected or duplicate VM checksum inventory entry")
        if sha256(directory / name) != digest:
            raise ValueError("VM export checksum mismatch")
        listed.add(name)
    if listed != required:
        raise ValueError("VM checksum inventory is incomplete")
    metadata = json.loads((directory / "boot.img.json").read_text())
    if metadata["inputs"]["stock_boot_sha256"] != capture["boot"]["sha256"] or sha256(directory / "boot.img") != metadata["sha256"]:
        raise ValueError("VM boot package does not match its metadata and captured stock input")
    if metadata["inputs"]["kernel_origin"] != "source-built" or metadata["runtime"]["kind"] != "diamond":
        raise ValueError("VM package is not the requested source-built Diamond runtime")


def mac_build(args, capture, stock):
    """Keep the old entry point, with all VM work owned by the shared runner."""
    if args.kernel_source:
        raise ValueError("a custom local kernel checkout is Linux-only; use DIAMOND_KERNEL_URL/DIAMOND_KERNEL_BRANCH for the shared VM source selection")
    command = [sys.executable, REPO / "device/common/build.py", "alcatel-pixi7",
               "--architecture", str(getattr(args, "architecture", 32)),
               "--input-dir", args.input_dir, *input_options(args),
               "--stage", args.stage, "--output", args.output, "--jobs", str(args.jobs),
               "--vm", args.vm, "--panel", getattr(args, "panel", "preferred")]
    if not args.kernel_only:
        command += ["--busybox", args.busybox]
        if getattr(args, "board_only", False):
            command.append("--board-only")
    else:
        command += ["--kernel-only"]
    for option, value in (("--cross-compile", args.cross_compile), ("--kernel-work", args.kernel_work),
                          ("--cargo", args.cargo), ("--rustc", args.rustc), ("--go", args.go)):
        if value:
            command += [option, value]
    run(command)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--architecture", type=int, choices=(32, 64),
                   default=os.environ.get("DIAMOND_ARCHITECTURE") or os.environ.get("ARCHITECTURE") or "32",
                   help="Kernel architecture in bits (experimental ARM64, ARMhf compatibility userspace)")
    p.add_argument("--input-dir", type=Path, default=Path(os.environ.get("ALCATEL_INPUT_DIR", REPO / "firmware/alcatel-9006w")))
    p.add_argument("--capture", type=Path)
    p.add_argument("--device", type=Path, help="Portable model; defaults to the bundled device.json")
    p.add_argument("--busybox", type=Path, default=Path(os.environ["ALCATEL_BUSYBOX"]) if os.environ.get("ALCATEL_BUSYBOX") else None)
    p.add_argument("--stage", type=Path)
    p.add_argument("--output", type=Path)
    p.add_argument("--jobs", type=int, default=default_jobs())
    p.add_argument("--panel", choices=("preferred", "hx8279a", "txd-boe"),
                   default=os.environ.get("ALCATEL_PANEL", "preferred"),
                   help="Explicit captured panel variant; default follows the captured preferred phandle")
    p.add_argument("--kernel-source", type=Path)
    p.add_argument("--cross-compile")
    p.add_argument("--kernel-work", type=Path)
    p.add_argument("--kernel-only", action="store_true")
    p.add_argument("--board-only", action="store_true")
    p.add_argument("--cargo")
    p.add_argument("--rustc")
    p.add_argument("--go", default=os.environ.get("GO", "go"))
    p.add_argument("--vm", default=os.environ.get("DIAMOND_VM") or os.environ.get("ALCATEL_VM") or os.environ.get("J36_VM", "diamond"))
    p.add_argument("--host", choices=("auto", "linux", "mac"), default="auto", help="Shared runner worker selection")
    args = p.parse_args(argv)
    args.kernel_arch = "arm64" if args.architecture == 64 else "arm"
    args.stage = args.stage or REPO / "build/stage" / ("alcatel-9006w-diamond" + ("-arm64" if args.architecture == 64 else ""))
    args.output = args.output or REPO / "build/package" / args.kernel_arch / "alcatel-pixi7/boot.img"
    if args.jobs < 1:
        p.error("--jobs must be positive")
    try:
        capture, stock = checked_inputs(args)
        if args.host == "linux" and platform.system() != "Linux":
            raise ValueError("the Linux board hook must run inside the shared Linux builder")
        if platform.system() == "Linux":
            linux_build(args, stock)
        elif platform.system() == "Darwin":
            mac_build(args, capture, stock)
        else:
            raise ValueError("build on Linux or Intel macOS with Multipass")
        return 0
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        p.exit(1, f"Diamond 9006W build failed: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
