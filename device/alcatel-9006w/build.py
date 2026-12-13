#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Package a 9006W Diamond or diagnostic boot image with validated kernel inputs."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from boot_image import build_image, kernel_architecture, parse_stock, pixi7_arm64_layout
from kernel_config import extract_kernel_config
from kernel_products import mainline_runtime_required, load_products, validate_mainline_runtime
from safe_output import check_output_paths, write_atomic

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
MODEL_DEFCONFIGS = ("lineage_9006w_defconfig", "cyanogenmod_9006W_defconfig")
CONFIG_FRAGMENTS = ("diamond.config", "msm8916-drivers.config", "msm8916-modem.config")
RUNTIME_SYMBOLS = ("CONFIG_DEVTMPFS", "CONFIG_TMPFS", "CONFIG_VT", "CONFIG_TTY",
                   "CONFIG_SERIAL_MSM_HSL", "CONFIG_SERIAL_MSM_HSL_CONSOLE",
                   "CONFIG_USB_GADGET", "CONFIG_USB_G_ANDROID", "CONFIG_USB_F_ACM",
                   "CONFIG_USB_U_SERIAL", "CONFIG_MSM_DLOAD_MODE", "CONFIG_POWER_RESET_MSM")


def env_path(name: str) -> Path | None:
    value = os.environ.get(name)
    return Path(value).expanduser() if value else None


def default_jobs() -> int:
    """Honor the outer make -jN without relying on its inherited jobserver FDs."""
    try:
        flags = shlex.split(os.environ.get("MAKEFLAGS", ""))
    except ValueError:
        flags = []
    jobs = max(1, os.cpu_count() or 1)
    for index, flag in enumerate(flags):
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


def unique_file(candidates: list[Path], description: str, option: str) -> Path | None:
    found = []
    for path in candidates:
        if path.is_file() and not any(os.path.samefile(path, other) for other in found):
            found.append(path)
    if len(found) > 1:
        raise ValueError(f"multiple {description} candidates; select one with {option}:\n  " + "\n  ".join(map(str, found)))
    return found[0] if found else None


def select_defconfig(args) -> None:
    source = args.kernel_source.resolve(strict=True)
    if not (source / "Makefile").is_file():
        raise ValueError(f"kernel source has no Makefile: {source}")
    names = (args.defconfig,) if args.defconfig else MODEL_DEFCONFIGS
    if any(not re.fullmatch(r"[A-Za-z0-9_+-]+", name) for name in names):
        raise ValueError("--defconfig must be a single target name")
    arches = (args.arch,) if args.arch else ("arm", "arm64")
    matches = [(arch, name) for arch in arches for name in names
               if (source / f"arch/{arch}/configs" / name).is_file()]
    if len(matches) != 1:
        detail = ", ".join(f"{arch}/{name}" for arch, name in matches) or "none"
        raise ValueError(f"cannot select one 9006W kernel defconfig in {source} (found: {detail}); "
                         "supply --arch arm|arm64 and --defconfig EXACT_DEVICE_DEFCONFIG")
    args.arch, args.defconfig = matches[0]


def prepare_inputs(args) -> tuple[bytes | None, dict | None, dict | None]:
    """Resolve only board-specific locations; never reuse the J36 kernel/output."""
    args.input_dir = args.input_dir.expanduser().resolve()
    args.stage = args.stage.expanduser().resolve()
    args.device = getattr(args, "device", None)
    args.device_model = None
    if args.kernel_build_manifest:
        if args.kernel_source or args.kernel_image or args.dt_image:
            raise ValueError("--kernel-build-manifest supplies kernel and DT; do not combine it with separate kernel/DT inputs")
        products, args.kernel_build_report = load_products(args.kernel_build_manifest)
        args.kernel_image = products["kernel"]
        args.dt_image = products["dt_image"]
        args.source_config = products["config"]
        args.modules_directory = products["modules"]
        args.mainline_config_report = (products["config_report"]
                                      if args.kernel_build_report.get("profile") == "msm8916-mainline" else None)
        if args.arch not in (None, args.kernel_build_report["arch"]):
            raise ValueError("Requested architecture differs from kernel manifest")
        args.arch = args.kernel_build_report["arch"]
    if args.kernel_source and args.kernel_image:
        raise ValueError("select one of --kernel-source/ALCATEL_KERNEL_SOURCE or --kernel-image/ALCATEL_KERNEL_IMAGE")
    if args.ramdisk and args.busybox:
        raise ValueError("select --ramdisk/ALCATEL_RAMDISK or --busybox/ALCATEL_BUSYBOX, not both")
    if args.device is None and args.kernel_build_manifest and args.kernel_build_report.get("input_kind") == "device-model":
        from device_profile import DEFAULT
        args.device = DEFAULT
    if args.device is not None and (args.capture is not None or args.stock_boot is not None):
        raise ValueError("choose portable --device or legacy --capture/--stock-boot inputs")
    stock, meta, capture = None, None, None
    if args.device is not None:
        from device_profile import load_device, boot_metadata, binding
        args.device = args.device.expanduser().resolve(strict=True)
        args.device_model = load_device(args.device)
        meta = boot_metadata(args.device_model)
        boot_part = next(p for p in args.device_model["storage"]["partitions"] if p["name"] == "boot")
        capacity = boot_part["num_sectors"] * args.device_model["storage"]["sector_size"]
        if args.partition_size is not None and args.partition_size != capacity:
            raise ValueError("--partition-size differs from the reviewed model boot capacity")
        args.partition_size = capacity
        if args.kernel_build_manifest and any(args.kernel_build_report.get(key) != value
                                               for key, value in binding(args.device).items()):
            raise ValueError("compiled kernel products were prepared for a different device.json")
    else:
        if args.capture is None and (args.input_dir / "capture.json").is_file():
            args.capture = args.input_dir / "capture.json"
        capture = None
        if args.capture is not None:
            # The capture validator rechecks both GPT CRCs/hashes and the complete
            # stock boot partition before its measured capacity is trusted.
            from gpt import load_capture
            args.capture = args.capture.expanduser().resolve(strict=True)
            capture = load_capture(args.capture)
            captured_boot = args.capture.parent / capture["boot"]["filename"]
            if args.stock_boot is None:
                args.stock_boot = captured_boot
            if args.partition_size is not None and args.partition_size != capture["boot"]["partition_size_bytes"]:
                raise ValueError("--partition-size differs from the verified capture's boot partition capacity")
            args.partition_size = capture["boot"]["partition_size_bytes"]
        if args.stock_boot is None:
            args.stock_boot = unique_file([args.input_dir / "stock-boot.img", args.input_dir / "boot.img"],
                                          "stock boot image", "--stock-boot")
        if args.stock_boot is not None:
            stock = args.stock_boot.read_bytes()
            meta = parse_stock(stock)
            if capture is not None and (hashlib.sha256(stock).hexdigest() != capture["boot"]["sha256"] or
                                        len(stock) != capture["boot"]["partition_size_bytes"]):
                raise ValueError("selected stock boot image does not match the verified capture")
            if (args.kernel_build_manifest and
                    args.kernel_build_report.get("stock_boot_sha256") != hashlib.sha256(stock).hexdigest()):
                raise ValueError("source-built kernel products were prepared from a different stock boot; rebuild for this capture")
    if meta is not None:
        if getattr(args, "mainline_config_report", None):
            memory = args.kernel_build_report.get("kernel_memory")
            if args.arch == "arm64":
                meta, expected = pixi7_arm64_layout(meta, args.kernel_image.read_bytes())
                if memory != expected:
                    raise ValueError("ARM64 kernel memory span differs from Image header")
            fields = ("memory_size_bytes", "physical_start", "physical_end", "ramdisk_address")
            if (not isinstance(memory, dict) or (args.arch == "arm" and memory.get("source") != "vmlinux-symbols") or
                    any(type(memory.get(key)) is not int for key in fields) or
                    memory["memory_size_bytes"] <= 0 or
                    memory["physical_start"] != meta["kernel_address"] or
                    memory["physical_end"] != meta["kernel_address"] + memory["memory_size_bytes"] or
                    memory["ramdisk_address"] != meta["ramdisk_address"]):
                raise ValueError("mainline kernel memory-span evidence does not match the captured boot layout")
            args.kernel_memory_size = memory["memory_size_bytes"]
        if args.arch and args.arch != meta["kernel_arch"]:
            raise ValueError(f"--arch {args.arch} differs from stock kernel architecture {meta['kernel_arch']}")
        args.arch = meta["kernel_arch"]
    args.reuse_stock_kernel = not args.kernel_source and not args.kernel_image and stock is not None
    if not args.kernel_source and not args.kernel_image and stock is None:
        names = ("zImage-dtb", "zImage", "Image-dtb", "Image")
        args.kernel_image = unique_file([directory / name for directory in (args.input_dir, args.stage / "stock")
                                        for name in names], "prebuilt kernel", "--kernel-image")
        candidate = REPO / "kernel/alcatel/msm8916"
        if args.kernel_image is None and (candidate / "Makefile").is_file():
            args.kernel_source = candidate
    if args.kernel_source:
        select_defconfig(args)
    if args.kernel_image:
        actual_arch = kernel_architecture(args.kernel_image.read_bytes())
        if args.arch and args.arch != actual_arch:
            raise ValueError(f"selected kernel architecture {actual_arch} differs from requested/stock {args.arch}")
        args.arch = actual_arch
    if args.ramdisk is None and args.busybox is None and (args.input_dir / "busybox").is_file():
        # Rebuild on every invocation, including after stock architecture or
        # runtime/init changes. A stale staged ramdisk has no architecture or
        # source identity binding; it is accepted only via explicit --ramdisk.
        args.busybox = args.input_dir / "busybox"
    if args.dt_image is None and not args.reuse_stock_kernel and (args.input_dir / "dt.img").is_file():
        args.dt_image = args.input_dir / "dt.img"
    missing = []
    if not (args.kernel_source or args.kernel_image or args.reuse_stock_kernel):
        missing.append("A stock boot backup, a prebuilt device kernel, or the exact device kernel source.")
    if not args.kernel_only:
        if meta is None:
            missing.append("A portable --device device.json or the legacy stock boot header is required.")
        if args.ramdisk is None and args.busybox is None:
            missing.append("A static ARM/ARM64 BusyBox as INPUT_DIR/busybox (matching the stock kernel), or explicit --ramdisk PATH. Staged ramdisks are not auto-reused.")
        if args.runtime == "diamond":
            if args.ramdisk is not None:
                missing.append("Diamond runtime is assembled from BusyBox and --dashboard; do not pass an unrelated --ramdisk.")
            if args.dashboard is None:
                missing.append("A compiled --dashboard PATH; make alcatel-pixi7 builds the source kernel, drivers and Diamond UI.")
            if args.target_helper is None and not args.with_target_tools:
                missing.append("Diamond requires --with-target-tools or a matching --target-helper for status and EDL.")
        elif args.dashboard is not None:
            missing.append("Select --runtime diamond to package --dashboard.")
        if args.partition_size is None:
            missing.append("capture.json with measured boot capacity, or --partition-size VERIFIED_BYTES.")
        if meta and meta["dt_layout"] == "separate-qcdt" and not args.reuse_stock_kernel and not args.dt_image:
            missing.append("A matching --dt-image PATH for the selected replacement kernel's separate QCDT layout.")
    if missing:
        raise ValueError("9006W build inputs are incomplete:\n  - " + "\n  - ".join(missing) +
                         f"\n\nInput directory: {args.input_dir}\n"
                         "Capture the connected EDL device with `make alcatel-prepare ALCATEL_DEVICE=usb:BUS:ADDR:IFACE`.\n"
                         "After capture, run `make alcatel-busybox` to prepare the matching static runtime, then `make alcatel-pixi7`.\n"
                         "Use --input-dir PATH (or ALCATEL_INPUT_DIR) for another capture directory.\n"
                         "The Android device-tree snapshot alone contains no usable boot kernel. "
                         "See README.md in the source root for build inputs.")
    if args.partition_size is not None and args.partition_size <= 0:
        raise ValueError("--partition-size must be a positive measured byte capacity")
    return stock, meta, capture


def stage_stock_kernel(stock: bytes, meta: dict, stage: Path, inputs: list[Path]) -> tuple[Path, Path | None]:
    digest = hashlib.sha256(stock).hexdigest()
    destination = stage / "stock" / digest
    name = "Image" if meta["kernel_arch"] == "arm64" else "zImage"
    if meta["appended_dtb"]:
        name += "-dtb"
    kernel = destination / name
    outputs = {kernel: stock[meta["page_size"]:meta["page_size"] + meta["kernel_size"]]}
    dt = None
    if meta["dt_size"]:
        dt = destination / "dt.img"
        outputs[dt] = stock[meta["dt_offset"]:meta["dt_offset"] + meta["dt_size"]]
    check_output_paths(list(outputs), inputs)
    for path, content in outputs.items():
        write_atomic(path, content)
    return kernel, dt


def config_values(text: str) -> dict[str, str]:
    values = {}
    for line in text.splitlines():
        match = re.fullmatch(r"(CONFIG_\w+)=(.*)", line)
        disabled = re.fullmatch(r"# (CONFIG_\w+) is not set", line)
        if match:
            values[match[1]] = match[2]
        elif disabled:
            values[disabled[1]] = "n"
    return values


def mainline_command_line(stock_command_line: str) -> str:
    """Adapt captured console and CPU-idle policy for this mainline board.

    The working stock kernel compiled neither the MSM nor HSL console driver.
    Translating its otherwise inert ttyHSL0 token into an active ttyMSM0 console
    makes early printk depend on that UART. Select the virtual console instead;
    the printk ring and separately configured USB shell do not require a UART.
    Double-quoted argument values are kept together and retain their contents.
    Explicit --cmdline inputs bypass this stock-to-mainline adaptation.

    The captured vendor kernel's lpm_levels.sleep_disabled=1 selects WFI.
    Mainline has no such parameter; cpuidle.off=1 preserves that shallow-idle
    policy. Match the vendor bool parser (bare flag, or first byte y/Y/1 and
    n/N/0), using the last value. Reject invalid values instead of guessing.
    An effective true takes precedence over every captured cpuidle.off token;
    false or absence leaves any existing upstream idle policy untouched.
    This does not bypass SPM probe or SCM warm-boot initialization.
    """
    def parameter(argument: str) -> tuple[str, str | None]:
        # Interpret only for matching; keep the original spelling/quotes in
        # the output. Linux supports quotes around a whole argument or value.
        if argument.startswith('"') and argument.endswith('"'):
            argument = argument[1:-1]
        name, separator, value = argument.partition("=")
        if separator and value.startswith('"') and value.endswith('"'):
            value = value[1:-1]
        return name, value if separator else None

    arguments = re.findall(r'(?:[^\s"]|"[^"]*"|")+', stock_command_line)
    separator = next((i for i, argument in enumerate(arguments)
                      if parameter(argument) == ("--", None)), len(arguments))
    init_arguments = arguments[separator:]
    arguments = arguments[:separator]
    arguments = [argument for argument in arguments
                 if not re.fullmatch(r"console=tty(?:HSL|MSM)[0-9]+(?:,[^\s]*)?", argument)
                 and not re.fullmatch(r"early(?:printk|con)(?:=.*)?", argument)]
    if not any(argument.startswith("console=") for argument in arguments):
        arguments.append("console=tty0")

    sleep_disabled = False
    for argument in arguments:
        name, value = parameter(argument)
        if name.replace("-", "_") != "lpm_levels.sleep_disabled":
            continue
        if value is None:
            sleep_disabled = True
        elif value[:1] in ("y", "Y", "1"):
            sleep_disabled = True
        elif value[:1] in ("n", "N", "0"):
            sleep_disabled = False
        else:
            raise ValueError("invalid captured lpm_levels.sleep_disabled value: "
                             f"{value!r}; the stock kernel accepts a bare flag or "
                             "values starting with y/Y/1 or n/N/0")
    if sleep_disabled:
        arguments = [argument for argument in arguments
                     if parameter(argument)[0] != "cpuidle.off"]
        arguments.append("cpuidle.off=1")
    return " ".join(arguments + init_arguments)


def merge_config(config: Path, fragment: Path) -> dict[str, str]:
    desired = config_values(fragment.read_text())
    old = config.read_text().splitlines()
    new = []
    for line in old:
        key = line.split("=", 1)[0] if line.startswith("CONFIG_") else line[2:].split(" ", 1)[0] if line.startswith("# CONFIG_") else ""
        if key not in desired:
            new.append(line)
    new.extend(f"{key}={value}" if value != "n" else f"# {key} is not set" for key, value in desired.items())
    config.write_text("\n".join(new) + "\n")
    return desired


def merge_device_config(config: Path) -> dict[str, str]:
    desired = {}
    for name in CONFIG_FRAGMENTS:
        desired.update(merge_config(config, HERE / "linux" / name))
    return desired


def validate_config(actual: dict[str, str], desired: dict[str, str]) -> None:
    rejected = [f"{key}={value} (got {actual.get(key, 'unset')})" for key, value in desired.items() if actual.get(key) != value]
    if rejected:
        raise ValueError("kernel cannot satisfy runtime/board/modem configuration:\n  " + "\n  ".join(rejected))


def write_driver_report(stage: Path, kernel: Path, origin: str, config: Path | None = None,
                        modules: Path | None = None, *, observed_config: Path | None = None,
                        mainline_config_report: Path | None = None) -> dict:
    if mainline_config_report is not None:
        if config is None or observed_config is not None or origin != "source-built":
            raise ValueError("mainline driver reports require verified source-built kernel products")
        return write_mainline_driver_report(stage, kernel, config, modules, mainline_config_report)
    if config is not None and observed_config is not None:
        raise ValueError("select resolved source configuration or observed embedded configuration")
    evidence = config or observed_config
    check_output_paths([stage / "driver-config-report.json"], [kernel] + ([evidence] if evidence else []))
    mapping = json.loads((HERE / "linux/driver-map.json").read_text())
    actual = config_values(evidence.read_text()) if evidence else None
    fragments = []
    required = {}
    for name in CONFIG_FRAGMENTS:
        path = HERE / "linux" / name
        values = config_values(path.read_text())
        required.update(values)
        fragments.append({"filename": name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "requested": values})
    if config is not None:
        validate_config(actual, required)
    features = {}
    for name, feature in mapping["features"].items():
        features[name] = {"kconfig": feature["kconfig"],
                          "symbols": {symbol: actual.get(symbol, "unset") if actual is not None else None
                                      for symbol in feature["symbols"]}}
        if "note" in feature:
            features[name]["note"] = feature["note"]
    if config is not None:
        note = "Resolved source configuration checked; hardware operation remains untested."
    elif observed_config is not None:
        note = ("Symbols were extracted from this compiled kernel's embedded IKCONFIG. "
                "The stock/prebuilt kernel and built-in drivers are preserved; no configuration "
                "fragments or new drivers were injected. Symbol presence does not prove hardware operation.")
    else:
        note = ("Existing compiled kernel and built-in drivers are preserved. No embedded configuration "
                "was found; driver selections are unknown. No fragments or new modem drivers were injected.")
    report = {"schema": "diamond.kernel-driver-report.v3", "kernel_origin": origin,
              "kernel_sha256": hashlib.sha256(kernel.read_bytes()).hexdigest(),
              "configuration_available": actual is not None,
              "configuration_source": "resolved-source" if config else "embedded-ikconfig" if observed_config else None,
              "configuration_validated": config is not None,
              "config_sha256": hashlib.sha256(evidence.read_bytes()).hexdigest() if evidence else None,
              "profile_source": mapping["source"], "fragments_applied": fragments if config else [],
              "features": features, "modules_directory": str(modules) if modules else None,
              "diagnostic_runtime": {symbol: actual.get(symbol, "unset") if actual is not None else None
                                     for symbol in RUNTIME_SYMBOLS},
              "telephony": {**mapping["telephony"], "kernel_configuration_available": actual is not None,
                            "kernel_configuration_validated": config is not None},
              "note": note}
    write_atomic(stage / "driver-config-report.json", (json.dumps(report, indent=2) + "\n").encode())
    return report


def write_mainline_driver_report(stage: Path, kernel: Path, config: Path,
                                modules: Path | None, config_report: Path) -> dict:
    """Use the current kernel's symbols; vendor 3.10 symbols are incompatible."""
    check_output_paths([stage / "driver-config-report.json"], [kernel, config, config_report])
    evidence = json.loads(config_report.read_text())
    required = evidence.get("required")
    if (not isinstance(required, dict) or not required or
            any(not re.fullmatch(r"CONFIG_[A-Za-z0-9_]+", str(key)) or
                not isinstance(value, str) for key, value in required.items())):
        raise ValueError("mainline config report has no complete requested symbol inventory")
    actual = config_values(config.read_text())
    validate_config(actual, required)
    # These are essential to the packaged ARM32 RAM runtime and USB shell,
    # independently of optional feature declarations in a build receipt.
    critical = mainline_runtime_required(actual)
    validate_mainline_runtime(actual)
    feature_records = evidence.get("features")
    if not isinstance(feature_records, dict) or not feature_records:
        raise ValueError("mainline config report has no driver feature inventory")
    features = {}
    for name, feature in feature_records.items():
        if not isinstance(feature, dict) or not isinstance(feature.get("symbols"), (dict, list)):
            raise ValueError("invalid mainline driver feature inventory")
        symbols = feature["symbols"]
        if any(not re.fullmatch(r"CONFIG_[A-Za-z0-9_]+", str(key)) for key in symbols):
            raise ValueError("invalid mainline feature configuration symbol")
        features[name] = {**feature, "symbols": {key: actual.get(key, "unset") for key in symbols}}
    telephony = evidence.get("telephony", {})
    if not isinstance(telephony, dict):
        raise ValueError("invalid mainline telephony feature report")
    report = {"schema": "diamond.kernel-driver-report.v3", "kernel_origin": "source-built",
              "profile": "msm8916-mainline", "kernel_sha256": hashlib.sha256(kernel.read_bytes()).hexdigest(),
              "configuration_available": True, "configuration_source": "resolved-source",
              "configuration_validated": True, "config_sha256": hashlib.sha256(config.read_bytes()).hexdigest(),
              "profile_source": "device/alcatel-9006w/mainline",
              "config_report_sha256": hashlib.sha256(config_report.read_bytes()).hexdigest(),
              "fragments_applied": [{"profile": "msm8916-mainline", "requested": required}],
              "features": features, "modules_directory": str(modules) if modules else None,
              "diagnostic_runtime": {key: actual.get(key, "unset") for key in critical},
              "telephony": {**telephony, "kernel_configuration_available": True,
                            "kernel_configuration_validated": True, "userspace_stack_included": False},
              "note": "Compiled upstream-kernel board profile checked. Hardware operation remains untested."}
    write_atomic(stage / "driver-config-report.json", (json.dumps(report, indent=2) + "\n").encode())
    return report


def preflight_build_outputs(stage: Path, inputs: list[Path], source_build: bool,
                            package_outputs: list[Path]) -> None:
    outputs = [stage / "driver-config-report.json", stage / "observed-kernel.config"] + package_outputs
    if source_build:
        build_directory = (stage / "kernel").resolve()
        outputs += [build_directory, build_directory / ".config", stage / "kernel.config"]
        # Make can replace arbitrary files under O=. A file-level alias check
        # alone cannot protect an input backup or source checkout inside it.
        for source in inputs:
            resolved = source.resolve()
            if resolved == build_directory or build_directory in resolved.parents:
                raise ValueError(f"kernel build output directory contains or aliases an input backup: {source}")
            if source.is_dir() and resolved in build_directory.parents:
                raise ValueError(f"kernel build output directory is inside an input directory: {source}")
    check_output_paths(outputs, inputs)


def run(command: list[str], **kwargs) -> None:
    print("+ " + " ".join(command), flush=True)
    subprocess.run(command, check=True, **kwargs)


def build_target_helper(args, inputs: list[Path]) -> Path:
    """Cross-compile only this small stdlib module; never run an ARM executable."""
    source = HERE / "target-tools"
    destination = args.stage / "diamond-target"
    check_output_paths([destination], inputs + [source])
    executable = shutil.which(args.go)
    if executable is None:
        raise ValueError(f"Go compiler not found: {args.go}; install Go 1.23+ or pass --target-helper PATH "
                         "for a previously built static helper matching the kernel architecture")
    executable = str(Path(executable).resolve())
    env = dict(os.environ)
    target_arch = "arm" if getattr(args, "mainline_config_report", None) else args.arch
    env.update({"CGO_ENABLED": "0", "GOOS": "linux", "GOARCH": target_arch,
                "GOWORK": "off", "GOTOOLCHAIN": "local", "GOPROXY": "off", "GOSUMDB": "off",
                "GOFLAGS": ""})
    if target_arch == "arm":
        env["GOARM"] = "7"
    # Go's -o writes only into a fresh staging directory. Atomic publication
    # below does not truncate a file behind a destination symlink/hardlink.
    with tempfile.TemporaryDirectory(prefix="target-tools-", dir=args.stage) as temporary:
        built = Path(temporary) / "diamond-target"
        run([executable, "build", "-trimpath", "-buildvcs=false", "-ldflags=-s -w",
             "-o", str(built), "."], cwd=source, env=env)
        check_output_paths([destination], inputs + [source])
        write_atomic(destination, built.read_bytes())
        destination.chmod(0o755)
    return destination


def build_kernel(args, stage: Path) -> Path:
    source = args.kernel_source.resolve(strict=True)
    if not (source / "Makefile").is_file() or not (source / f"arch/{args.arch}/configs" / args.defconfig).is_file():
        raise ValueError(f"exact kernel source/defconfig not found: {source}/arch/{args.arch}/configs/{args.defconfig}")
    if "/" in args.defconfig or ".." in args.defconfig:
        raise ValueError("--defconfig must be a single target name")
    compiler = args.cc or args.cross_compile + "gcc"
    if not shutil.which(compiler):
        raise ValueError(f"kernel compiler not found: {compiler}; supply --cross-compile /path/to/supported/toolchain/bin/PREFIX- "
                         "or --cc PATH. Reusing a captured stock kernel does not need a cross compiler.")
    if not shutil.which(args.make):
        raise ValueError(f"kernel make executable not found: {args.make}; use --make PATH")
    out = stage / "kernel"
    out.mkdir(parents=True, exist_ok=True)
    command = [args.make, "-C", str(source), f"O={out}", f"ARCH={args.arch}", f"CROSS_COMPILE={args.cross_compile}"]
    if args.cc:
        command.append(f"CC={args.cc}")
    run(command + [args.defconfig])
    desired = merge_device_config(out / ".config")
    run(command + ["olddefconfig"])
    actual = config_values((out / ".config").read_text())
    validate_config(actual, desired)
    expected_arch = "CONFIG_ARM64" if args.arch == "arm64" else "CONFIG_ARM"
    if actual.get(expected_arch) != "y":
        raise ValueError(f"vendor defconfig did not select {expected_arch}")
    image_target = args.kernel_target or ("Image" if args.arch == "arm64" else "zImage")
    targets = [image_target, "modules"] + args.dtb_target
    for target in targets:
        if not re.fullmatch(r"[A-Za-z0-9_./+-]+", target) or target.startswith(("-", "/")) or ".." in target:
            raise ValueError(f"invalid kernel target: {target}")
    run(command + [f"-j{args.jobs}"] + targets)
    image = out / f"arch/{args.arch}/boot" / image_target
    if not image.is_file():
        raise ValueError(f"kernel build did not produce {image}")
    # Each successful build stages modules into a fresh directory. Reusing a
    # previous lib/modules can silently package modules from a different build.
    module_stage = Path(tempfile.mkdtemp(prefix="modules-", dir=stage))
    run(command + ["modules_install", f"INSTALL_MOD_PATH={module_stage}", "INSTALL_MOD_STRIP=1"])
    args.modules_directory = module_stage / "lib/modules"
    if not args.modules_directory.is_dir():
        args.modules_directory = None  # A kernel with no loadable modules.
    (stage / "kernel.config").write_bytes((out / ".config").read_bytes())
    return image


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    group = p.add_mutually_exclusive_group()
    group.add_argument("--kernel-source", type=Path, default=env_path("ALCATEL_KERNEL_SOURCE"), help="Exact device vendor kernel checkout; default reuses captured stock kernel")
    group.add_argument("--kernel-image", type=Path, default=env_path("ALCATEL_KERNEL_IMAGE"), help="Previously built ARM zImage or uncompressed ARM64 Image, optionally with appended DTB")
    group.add_argument("--kernel-build-manifest", type=Path, default=env_path("ALCATEL_KERNEL_BUILD_MANIFEST"), help="Hashed source-built kernel/DT/config/modules products from kernel/build.py")
    p.add_argument("--kernel-only", action="store_true")
    p.add_argument("--input-dir", type=Path, default=env_path("ALCATEL_INPUT_DIR") or REPO / "firmware/alcatel-9006w",
                   help="Capture/stock/BusyBox directory (default: firmware/alcatel-9006w)")
    p.add_argument("--capture", type=Path, default=env_path("ALCATEL_CAPTURE"), help="Strict optional legacy per-unit capture")
    p.add_argument("--device", type=Path, help="Portable model facts; no stock boot or GPT dump is needed")
    p.add_argument("--arch", choices=("arm", "arm64"), help="Defaults to inspected stock kernel or the unambiguous selected source defconfig")
    p.add_argument("--kernel-target", choices=("Image", "Image-dtb", "zImage", "zImage-dtb"), help="Exact vendor kernel image target")
    p.add_argument("--defconfig", help="Exact source defconfig; discovers lineage_9006w_defconfig or cyanogenmod_9006W_defconfig")
    p.add_argument("--cross-compile", default=os.environ.get("CROSS_COMPILE"))
    p.add_argument("--cc", help="Explicit compiler executable, e.g. clang for a compatible kernel")
    p.add_argument("--make", default="make")
    p.add_argument("--jobs", type=int, default=default_jobs())
    p.add_argument("--dtb-target", action="append", default=[], help="Exact kernel make target for the board DTB; repeatable")
    p.add_argument("--stock-boot", type=Path, default=env_path("ALCATEL_STOCK_BOOT"), help="Exact stock backup; discovered from capture.json or INPUT_DIR/stock-boot.img")
    p.add_argument("--ramdisk", type=Path, default=env_path("ALCATEL_RAMDISK"), help="Explicit prepared diagnostic ramdisk; stale staged images are never auto-reused")
    p.add_argument("--busybox", type=Path, default=env_path("ALCATEL_BUSYBOX"), help="Build the diagnostic ramdisk from a matching static BusyBox (default INPUT_DIR/busybox)")
    p.add_argument("--runtime", choices=("diagnostic", "diamond"), default="diagnostic", help="Select the packaged userspace; make alcatel-pixi7 selects diamond")
    p.add_argument("--dashboard", type=Path, default=env_path("ALCATEL_DASHBOARD"), help="Static ARM32 Diamond dashboard compiled with the alcatel-9006w feature")
    p.add_argument("--apps-config", type=Path, help="Read-only Alcatel apps mount contract generated with the matching apps image")
    p.add_argument("--application-supervisor", type=Path, help="Compiled static full application/service supervisor")
    p.add_argument("--board-drivers", type=Path, help="Pixi firmware and hardware helpers for the boot ramdisk")
    p.add_argument("--firmware-profile", type=Path, help="Capture-bound OEM firmware profile")
    p.add_argument("--storage-profile", type=Path, help="Capture-bound existing userdata profile")
    p.add_argument("--with-target-tools", action="store_true", help="Cross-build the static status/explicit EDL helper when generating a BusyBox ramdisk (enabled by make alcatel-pixi7)")
    p.add_argument("--target-helper", type=Path, default=env_path("ALCATEL_TARGET_HELPER"), help="Use this prebuilt static diamond-target instead of cross-building; must match the kernel architecture")
    p.add_argument("--bootlog-config", type=Path, help="Validated read-only recovery profile for the reserved BOOT log tail")
    p.add_argument("--go", default=os.environ.get("GO", "go"), help="Go compiler for --with-target-tools; no module downloads are needed")
    p.add_argument("--dt-image", type=Path, default=env_path("ALCATEL_DT_IMAGE"), help="Matching QCDT or raw .dtb; captured stock QCDT is reused with its stock kernel")
    p.add_argument("--partition-size", type=lambda x: int(x, 0), default=os.environ.get("ALCATEL_PARTITION_SIZE"), help="Verified boot partition byte capacity; defaults to validated capture.json")
    p.add_argument("--cmdline", help="Complete cmdline override; default preserves stock command line")
    p.add_argument("--output", type=Path,
                   help="Default: build/package/<validated kernel arch>/alcatel-pixi7/boot.img")
    p.add_argument("--stage", type=Path, default=REPO / "build/stage/alcatel-9006w")
    args = p.parse_args()
    if args.jobs < 1:
        p.error("--jobs must be positive")
    try:
        if args.apps_config is not None:
            if args.runtime != "diamond":
                raise ValueError("--apps-config requires the Diamond runtime")
            from apps import validate_config
            validate_config(args.apps_config.read_bytes())
        stock, stock_meta, capture = prepare_inputs(args)
        if args.output is None:
            args.output = REPO / "build/package" / args.arch / "alcatel-pixi7/boot.img"
        if not args.cross_compile:
            args.cross_compile = "aarch64-linux-gnu-" if args.arch == "arm64" else "arm-linux-gnueabi-"
        stage = args.stage
        metadata_path = args.output.with_suffix(args.output.suffix + ".json")
        inputs = [path for path in (args.stock_boot, args.ramdisk, args.busybox, args.dt_image, args.kernel_image,
                                    args.kernel_source, args.kernel_build_manifest, getattr(args, "source_config", None),
                                    args.target_helper, args.dashboard, args.apps_config, args.bootlog_config,
                                    args.application_supervisor, args.board_drivers, args.firmware_profile, args.storage_profile, HERE, HERE / "runtime/init",
                                    HERE / "runtime/usb-console.sh", HERE / "target-tools", args.capture, args.device,
                                    args.capture.parent if args.capture else None) if path is not None]
        package_outputs = [] if args.kernel_only else [args.output, metadata_path]
        if not args.kernel_only and args.busybox:
            package_outputs.append(stage / "initramfs.cpio.gz")
            if args.with_target_tools and args.target_helper is None:
                package_outputs.append(stage / "diamond-target")
        preflight_build_outputs(stage, inputs, bool(args.kernel_source),
                                package_outputs)
        for path in (args.ramdisk, args.busybox, args.dt_image, args.target_helper, args.dashboard, args.apps_config, args.bootlog_config,
                     args.application_supervisor, args.firmware_profile, args.storage_profile):
            if not args.kernel_only and path is not None and not path.is_file():
                raise ValueError(f"input is not a regular file: {path}")
        stage.mkdir(parents=True, exist_ok=True)
        if args.reuse_stock_kernel:
            kernel, stock_dt = stage_stock_kernel(stock, stock_meta, stage, inputs)
            if args.dt_image is None:
                args.dt_image = stock_dt
            print(f"Reusing actual stock {stock_meta['kernel_arch']} kernel and {stock_meta['dt_layout']} device-tree layout.")
        else:
            kernel = build_kernel(args, stage) if args.kernel_source else args.kernel_image.resolve(strict=True)
        origin = "source-built" if args.kernel_build_manifest else "captured-stock" if args.reuse_stock_kernel else "vendor-source" if args.kernel_source else "prebuilt"
        modules = getattr(args, "modules_directory", None)
        report_outputs = [stage / "driver-config-report.json"]
        if not args.kernel_only:
            report_outputs += [args.output, metadata_path]
        check_output_paths(report_outputs, inputs + [kernel])
        observed_config = None
        if not args.kernel_source and not args.kernel_build_manifest:
            extracted = extract_kernel_config(kernel.read_bytes())
            if extracted is not None:
                observed_config = stage / "observed-kernel.config"
                check_output_paths([observed_config], inputs + [kernel])
                write_atomic(observed_config, extracted.encode("utf-8"))
        driver_report = write_driver_report(stage, kernel, origin,
                                            args.source_config if args.kernel_build_manifest else stage / "kernel.config" if args.kernel_source else None, modules,
                                            observed_config=observed_config,
                                            mainline_config_report=getattr(args, "mainline_config_report", None))
        if args.application_supervisor:
            driver_report.setdefault("telephony", {}).update({
                "userspace_stack_included": True,
                "userspace_components": ["qrtr-ns", "rmtfs", "ModemManager", "Diamond Phone"],
                "voice_audio_configured": False,
                "hardware_radio_audio_tested": False,
            })
            write_atomic(stage / "driver-config-report.json", (json.dumps(driver_report, indent=2) + "\n").encode())
        if args.kernel_build_manifest:
            driver_report["source_build"] = args.kernel_build_report
            driver_report["source_build_manifest_sha256"] = hashlib.sha256(args.kernel_build_manifest.read_bytes()).hexdigest()
            write_atomic(stage / "driver-config-report.json", (json.dumps(driver_report, indent=2) + "\n").encode())
        print(f"Driver report: {stage / 'driver-config-report.json'} ({origin}; application runtime {'included' if args.application_supervisor else 'minimal'}).")
        if args.kernel_only:
            print(f"Kernel ready: {kernel}")
            return 0
        from bootlog_build import prepare_config, command_line as bootlog_command_line, image_report as bootlog_image_report
        bootlog_binding = prepare_config(args, stage, inputs + [kernel])
        if bootlog_binding is not None and not args.busybox:
            raise ValueError("bootlog recovery configuration requires the assembled BusyBox runtime")
        if args.busybox:
            compat = bool(getattr(args, "mainline_config_report", None) and args.arch == "arm64")
            if args.apps_config:
                from apps import validate_config
                if validate_config(args.apps_config.read_bytes())["architecture"] != args.arch:
                    raise ValueError("Apps configuration and kernel architecture differ")
            if args.with_target_tools and args.target_helper is None:
                args.target_helper = build_target_helper(args, inputs + [kernel])
            args.ramdisk = stage / "initramfs.cpio.gz"
            check_output_paths([args.output, metadata_path, args.ramdisk], inputs + [kernel] +
                               ([args.target_helper] if args.target_helper else []) + ([args.dashboard] if args.dashboard else []))
            runtime_command = [sys.executable, str(HERE / "build-initramfs.py"), "--busybox", str(args.busybox),
                               "--arch", "arm" if compat else args.arch, "--output", str(args.ramdisk)]
            if getattr(args, "mainline_config_report", None):
                runtime_command += ["--usb-stack", "configfs"]
            if modules:
                runtime_command += ["--modules", str(modules)]
            if args.target_helper:
                runtime_command += ["--target-helper", str(args.target_helper)]
            if args.dashboard:
                runtime_command += ["--dashboard", str(args.dashboard)]
            if args.apps_config:
                runtime_command += ["--apps-config", str(args.apps_config)]
            if args.device is not None:
                runtime_command += ["--device", str(args.device)]
            if args.bootlog_config:
                runtime_command += ["--bootlog-config", str(args.bootlog_config)]
            for option, value in (("--application-supervisor", args.application_supervisor),
                                  ("--board-drivers", args.board_drivers),
                                  ("--firmware-profile", args.firmware_profile), ("--storage-profile", args.storage_profile)):
                if value:
                    runtime_command += [option, str(value)]
            run(runtime_command)
        check_output_paths([args.output, metadata_path], inputs + [kernel, args.ramdisk] + ([args.dt_image] if args.dt_image else []))
        command_line = args.cmdline
        if command_line is None and getattr(args, "mainline_config_report", None):
            command_line = mainline_command_line(stock_meta["cmdline"])
        bootlog_id = None
        if bootlog_binding is not None and bootlog_binding["compiled_logger"]:
            command_line, bootlog_id = bootlog_command_line(
                stock_meta["cmdline"] if command_line is None else command_line,
                automatic=args.cmdline is None,
                compiled_logger=bootlog_binding["compiled_logger"])
        display_handoff_command_line = None
        if getattr(args, "mainline_config_report", None):
            from mainline.display_handoff import validate_display_handoff_cmdline
            display_handoff_command_line = validate_display_handoff_cmdline(
                stock_meta["cmdline"] if command_line is None else command_line)
        if getattr(args, "mainline_config_report", None) and args.arch == "arm64":
            # prepare_inputs has bound this layout to both the stock input and
            # the hashed Image. Keep generic stock repacking architecture-strict.
            from boot_image import _build_image
            image_builder, image_input = _build_image, stock_meta
        elif args.device_model is not None:
            from boot_image import build_image_from_model
            image_builder, image_input = build_image_from_model, args.device_model
        else:
            image_builder, image_input = build_image, stock
        image, meta = image_builder(image_input, kernel.read_bytes(), args.ramdisk.read_bytes(),
                                   args.dt_image.read_bytes() if args.dt_image else b"", args.partition_size, command_line,
                                   kernel_memory_size=getattr(args, "kernel_memory_size", None))
        bootlog_report = bootlog_image_report(bootlog_binding, len(image), bootlog_id)
        if bootlog_report is not None:
            meta["emmc_bootlog"] = bootlog_report
        if display_handoff_command_line is not None:
            meta["display_handoff_command_line"] = display_handoff_command_line
        meta["inputs"] = {"kernel": str(kernel), "ramdisk": str(args.ramdisk), "dt_image": str(args.dt_image),
                          "stock_boot": str(args.stock_boot) if args.stock_boot else None,
                          "stock_boot_sha256": hashlib.sha256(stock).hexdigest() if stock is not None else args.device_model["provenance"]["stock_boot_sha256"],
                          "kernel_origin": origin,
                          "kernel_build_manifest_sha256": hashlib.sha256(args.kernel_build_manifest.read_bytes()).hexdigest()
                              if args.kernel_build_manifest else None,
                          "kernel_memory": args.kernel_build_report.get("kernel_memory") if args.kernel_build_manifest else None,
                          "capture": str(args.capture) if capture else None,
                          "partition_capacity_source": "model-layout-with-live-validation" if args.device_model is not None else "validated-gpt-capture" if capture else "explicit-partition-size"}
        if args.device_model is not None:
            from device_profile import binding
            meta["inputs"].update(binding(args.device), device_profile=str(args.device), stock_boot_source="provenance-only; no stock firmware input")
            meta["persistent_boot_tail"] = {"enabled": False, "reason": "portable-model-without-unit-binding"}
        meta["drivers"] = {"report": str(stage / "driver-config-report.json"),
                           "configuration_available": driver_report["configuration_available"],
                           "configuration_source": driver_report["configuration_source"],
                           "configuration_validated": driver_report["configuration_validated"],
                           "modules_packaged": bool(modules and args.busybox),
                           "telephony_userspace_included": bool(args.application_supervisor)}
        meta["runtime"] = {"kind": "diamond" if args.dashboard else "usb-diagnostic" if args.busybox else "explicit-ramdisk",
                           "usb_stack": "configfs" if getattr(args, "mainline_config_report", None) else "android",
                           "usb_console_included": True if args.busybox else None,
                           "target_helper_included": bool(args.target_helper) if args.busybox else None,
                           "target_helper_sha256": hashlib.sha256(args.target_helper.read_bytes()).hexdigest()
                               if args.busybox and args.target_helper else None,
                           "diamond_ui_included": bool(args.dashboard) if args.busybox else None,
                           "dashboard_sha256": hashlib.sha256(args.dashboard.read_bytes()).hexdigest() if args.dashboard else None,
                           "dashboard_path": "/opt/diamond/bin/dashboard" if args.dashboard else None,
                           "apps_mount_config_sha256": hashlib.sha256(args.apps_config.read_bytes()).hexdigest() if args.apps_config else None,
                           "apps_mount_mode": "ro,noload,nodev,nosuid" if args.apps_config else None,
                           "settings_storage": "existing-userdata-with-ram-fallback" if args.application_supervisor else "ram" if args.dashboard else None,
                           "full_application_runtime": bool(args.application_supervisor),
                           "board_drivers": {p.relative_to(args.board_drivers).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                                             for p in sorted(args.board_drivers.rglob("*")) if p.is_file()} if args.board_drivers else {},
                           "application_supervisor_sha256": hashlib.sha256(args.application_supervisor.read_bytes()).hexdigest() if args.application_supervisor else None,
                           "firmware_profile_sha256": hashlib.sha256(args.firmware_profile.read_bytes()).hexdigest() if args.firmware_profile else None,
                           "storage_profile_sha256": hashlib.sha256(args.storage_profile.read_bytes()).hexdigest() if args.storage_profile else None,
                           "hardware_boot_tested": False,
                           "usb_console_hardware_tested": False, "edl_restart_hardware_tested": False}
        write_atomic(args.output, image)
        write_atomic(metadata_path, (json.dumps(meta, indent=2) + "\n").encode())
        print(f"Created {args.output} ({len(image)} bytes). Hardware boot acceptance has not been tested.")
        return 0
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        p.exit(1, f"9006W build failed: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
