#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Compile the pinned ARM32 Pixi kernel, drivers and matching measured QCDT."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import struct
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
BOARD = HERE.parent
sys.path.insert(0, str(BOARD))
from boot_image import kernel_architecture
from kernel_config import extract_kernel_config, _gunzip
from device_tree import BATTERY_FILES, battery_includes, build_qcdt, digest, stock_tree

PINS = json.loads((HERE / "manifest.json").read_text())
FRAGMENTS = [BOARD / "linux/diamond.config", BOARD / "linux/msm8916-drivers.config",
             BOARD / "linux/msm8916-modem.config", HERE / "config/9006w.config"]
DRIVERS = [
    ("MSM8916 SDHCI", "CONFIG_MMC_SDHCI_MSM", "drivers/mmc/host/sdhci-msm.o"),
    ("Qualcomm MDSS framebuffer", "CONFIG_FB_MSM_MDSS", "drivers/video/msm/mdss/mdss_fb.o"),
    ("HX8279A DSI panel transport", "CONFIG_FB_MSM_MDSS", "drivers/video/msm/mdss/mdss_dsi_panel.o"),
    ("Goodix GT9xx touchscreen", "CONFIG_GT9XX_TOUCHPANEL_DRIVER", "drivers/input/touchscreen/gt9xx/gt9xx.o"),
    ("Legacy Android USB gadget", "CONFIG_USB_G_ANDROID", "drivers/usb/gadget/android.o"),
    ("USB ACM function", "CONFIG_USB_F_ACM", "drivers/usb/gadget/f_acm.o"),
    ("USB serial tty", "CONFIG_USB_U_SERIAL", "drivers/usb/gadget/u_serial.o"),
    ("MSM USB controller", "CONFIG_USB_CI13XXX_MSM", "drivers/usb/gadget/ci13xxx_msm.o"),
    ("MSM power/EDL restart", "CONFIG_POWER_RESET_MSM", "drivers/power/reset/msm-poweroff.o"),
    ("PM8916 charger", "CONFIG_QPNP_LINEAR_CHARGER", "drivers/power/qpnp-linear-charger.o"),
    ("PM8916 battery gauge", "CONFIG_QPNP_VM_BMS", "drivers/power/qpnp-vm-bms.o"),
    ("Qualcomm KGSL GPU", "CONFIG_MSM_KGSL", "drivers/gpu/msm/kgsl.o"),
    ("MSM8916 audio board", "CONFIG_SND_SOC_MSM8X16", "sound/soc/msm/msm8x16.o"),
    ("MSM8x16 WCD codec", "CONFIG_SND_SOC_MSM8X16_WCD", "sound/soc/codecs/msm8x16-wcd.o"),
    ("Internal modem image loader", "CONFIG_MSM_PIL_MSS_QDSP6V5", "drivers/soc/qcom/pil-q6v5-mss.o"),
    ("Shared-memory modem packets", "CONFIG_MSM_SMD_PKT", "drivers/char/msm_smd_pkt.o"),
    ("IPC Router modem transport", "CONFIG_MSM_IPC_ROUTER_SMD_XPRT", "drivers/soc/qcom/ipc_router_smd_xprt.o"),
    ("RMNET BAM data transport", "CONFIG_MSM_RMNET_BAM", "drivers/net/ethernet/msm/msm_rmnet_bam.o"),
    ("WCNSS controller", "CONFIG_WCNSS_CORE", "drivers/net/wireless/wcnss/wcnss_wlan.o"),
    ("Pronto WLAN", "CONFIG_PRONTO_WLAN", "drivers/staging/prima/wlan.o"),
    ("Peel infrared", "CONFIG_COM_INFRARED", "drivers/spi/spi_ice40_infrared_com_new.o"),
]
LINK_SYMBOLS = [
    "sdhci_msm_probe", "mdss_fb_probe", "mdss_dsi_panel_init", "goodix_ts_probe",
    "android_bind", "acm_bind", "userial_init", "ci13xxx_msm_probe",
    "do_msm_restart", "qpnp_lbc_probe", "qpnp_vm_bms_probe", "kgsl_core_init",
    "msm8x16_asoc_machine_probe", "msm8x16_wcd_codec_probe", "pil_mss_driver_probe",
    "msm_smd_pkt_probe", "msm_ipc_router_smd_xprt_probe", "bam_rmnet_probe",
    "wcnss_wlan_probe", "hdd_module_init", "peelir_probe",
]


def file_hash(path: Path) -> str:
    result = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            result.update(chunk)
    return result.hexdigest()


def atomic_write(path: Path, data: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=path.name + ".", delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def write_json(path: Path, data):
    atomic_write(path, (json.dumps(data, indent=2, sort_keys=True) + "\n").encode())


def settings(text: str) -> dict[str, str]:
    result = {}
    for line in text.splitlines():
        if re.fullmatch(r"CONFIG_[A-Za-z0-9_]+=.+", line):
            key, value = line.split("=", 1)
            result[key] = value
        elif re.fullmatch(r"# CONFIG_[A-Za-z0-9_]+ is not set", line):
            result[line[2:-11]] = "n"
    return result


def merge_config(base: str) -> tuple[str, dict[str, str]]:
    requested = {}
    for fragment in FRAGMENTS:
        requested.update(settings(fragment.read_text()))
    pending = dict(requested)
    output = []
    for line in base.splitlines():
        parsed = settings(line)
        key = next(iter(parsed), None)
        if key in pending:
            value = pending.pop(key)
            line = f"# {key} is not set" if value == "n" else f"{key}={value}"
        output.append(line)
    for key, value in pending.items():
        output.append(f"# {key} is not set" if value == "n" else f"{key}={value}")
    return "\n".join(output) + "\n", requested


def protect_paths(output: Path, source: Path, inputs: list[Path]):
    if output == source or output.is_relative_to(source) or source.is_relative_to(output):
        raise ValueError("kernel output and source directories must be separate")
    for item in inputs:
        if item.resolve().is_relative_to(output):
            raise ValueError(f"kernel output would contain a protected input: {item}")
    targets = [output / name for name in (".config", "kernel.config", "zImage", "dt.img",
               "manifest.json", "build.log", "config-report.json", "dt-report.json")]
    for target in targets:
        for item in inputs:
            if target.resolve() == item.resolve() or (target.exists() and item.exists() and os.path.samefile(target, item)):
                raise ValueError(f"kernel output aliases an input: {target}")


def ensure_patches(source: Path) -> list[dict]:
    allowed = set()
    applied = []
    for patch in PINS["patches"]:
        path = HERE / patch["path"]
        if file_hash(path) != patch["sha256"]:
            raise ValueError(f"kernel patch differs from its recorded hash: {path}")
        before = after = True
        for record in patch["files"]:
            target = source / record["path"]
            if target.is_symlink():
                raise ValueError("patched source file must not be a symbolic link")
            value = file_hash(target) if target.exists() else None
            before &= value == record["before_sha256"]
            after &= value == record["after_sha256"]
            allowed.add(record["path"])
        if before:
            subprocess.run(["git", "-C", str(source), "apply", "--check", str(path)], check=True)
            subprocess.run(["git", "-C", str(source), "apply", str(path)], check=True)
        elif not after:
            raise ValueError(f"source modifications conflict with the recorded patch: {path.name}")
        for record in patch["files"]:
            if file_hash(source / record["path"]) != record["after_sha256"]:
                raise ValueError("kernel patch postimage verification failed")
        applied.append({"path": patch["path"], "sha256": patch["sha256"]})
    changed = subprocess.check_output(["git", "-C", str(source), "diff", "HEAD", "--name-only", "-z"]).decode().split("\0")
    if set(filter(None, changed)) - allowed:
        raise ValueError("kernel source contains tracked modifications outside the recorded patches")
    return applied


def elf_arm32(path: Path):
    with path.open("rb") as stream:
        header = stream.read(52)
    if len(header) != 52 or header[:7] != b"\x7fELF\x01\x01\x01" or struct.unpack_from("<H", header, 18)[0] != 40:
        raise ValueError(f"compiled artifact is not ARM32 little-endian ELF: {path}")


def stock_image_size(kernel: bytes) -> int | None:
    """Bounded comparison metric; this excludes unknown stock BSS/relocation."""
    cursor = 0
    largest = None
    budget = 128 * 1024 * 1024
    for _ in range(64):
        cursor = kernel.find(b"\x1f\x8b\x08", cursor)
        if cursor < 0 or budget <= 0:
            break
        try:
            payload, _ = _gunzip(kernel, cursor, budget)
            budget -= len(payload)
            largest = max(largest or 0, len(payload))
        except ValueError as error:
            budget -= getattr(error, "expanded_bytes", 0)
        cursor += 3
    return largest


def package_modules(output: Path, release: str) -> list[dict]:
    """Publish exactly the compiled modules, without modules_install links."""
    if not re.fullmatch(r"[A-Za-z0-9._+-]+", release):
        raise ValueError("invalid kernel release")
    destination = output / "modules"
    if destination.is_symlink() or (destination.exists() and not destination.is_dir()):
        raise ValueError("module output must be a regular directory")
    staging = Path(tempfile.mkdtemp(prefix="modules-stage-", dir=output))
    previous = None
    files = []
    seen = set()
    try:
        for relative in (output / "modules.order").read_text().splitlines():
            if relative.startswith("kernel/"):
                relative = relative[len("kernel/"):]
            path = output / relative
            if (not relative.endswith(".ko") or Path(relative).is_absolute()
                    or ".." in Path(relative).parts or relative in seen
                    or path.is_symlink() or not path.resolve().is_relative_to(output)):
                raise ValueError("invalid compiled module path")
            seen.add(relative)
            elf_arm32(path)
            target = staging / release / "kernel" / relative
            atomic_write(target, path.read_bytes())
            files.append({"path": str(target.relative_to(staging)), "sha256": file_hash(target)})
        if destination.exists():
            previous = Path(tempfile.mkdtemp(prefix="modules-previous-", dir=output))
            previous.rmdir()
            os.rename(destination, previous)
        try:
            os.rename(staging, destination)
        except OSError:
            if previous is not None:
                os.rename(previous, destination)
                previous = None
            raise
    finally:
        if staging.exists():
            shutil.rmtree(staging)
        if previous is not None and previous.exists():
            shutil.rmtree(previous)
    return sorted(files, key=lambda entry: entry["path"])


def compile_kernel(args) -> dict:
    source = args.source.resolve()
    output = args.output_dir.resolve()
    stock_path = args.stock_boot.resolve()
    compiler = Path(args.cross_compile + "gcc")
    if not compiler.is_absolute():
        located = shutil.which(str(compiler))
        if not located:
            raise ValueError("cross compiler was not found")
        compiler = Path(located).resolve()
    prefix = str(compiler)[:-3]
    if sys.platform != "linux":
        raise ValueError("this vendor kernel build requires a Linux host; the pinned compiler targets Linux x86_64")
    compiler_sha = file_hash(compiler)
    if compiler_sha == PINS["toolchain"]["gcc_sha256"] and platform.machine() not in ("x86_64", "amd64"):
        raise ValueError("the pinned GCC4.8 executable requires x86_64 Linux; ARM64 Linux needs an explicit compatible compiler/emulation environment")
    for command in ("make", "gcc", "bc", "perl", "git"):
        if not shutil.which(command):
            raise ValueError(f"missing kernel build prerequisite: {command}")
    if not 1 <= args.jobs <= 128:
        raise ValueError("jobs must be between1 and128")
    protect_paths(output, source, [stock_path, compiler, *FRAGMENTS, HERE / "manifest.json"])
    revision = subprocess.check_output(["git", "-C", str(source), "rev-parse", "HEAD"], text=True).strip()
    if revision != PINS["source"]["commit"]:
        raise ValueError("kernel source revision differs from the pinned reviewed board source")
    if stock_path.stat().st_size > 64 * 1024 * 1024:
        raise ValueError("stock boot input exceeds inspection bound")
    stock = stock_path.read_bytes()
    meta, captured_dt, captured_entries = stock_tree(stock)
    stock_kernel = stock[meta["page_size"]:meta["page_size"] + meta["kernel_size"]]
    config_text = extract_kernel_config(stock_kernel)
    if config_text is None or settings(config_text).get("CONFIG_TCT_8X16_PIXI2_7_TMO") != "y":
        raise ValueError("captured kernel does not identify the expected Pixi2_7_TMO configuration")
    output.mkdir(parents=True, exist_ok=True)
    applied = ensure_patches(source)
    reconstructed = []
    for name, (text, property_hash) in battery_includes(captured_entries, digest(stock)).items():
        relative = Path("arch/arm/boot/dts/pixi2_7_tmo") / name
        target = source / relative
        if target.exists() and (target.is_symlink() or target.read_text() != text):
            raise ValueError(f"refusing to replace conflicting battery source: {target}")
        if not target.exists():
            atomic_write(target, text.encode())
        atomic_write(output / "generated-batterydata" / name, text.encode())
        reconstructed.append({"path": str(relative), "sha256": digest(text.encode()),
                              "captured_property_sha256": property_hash})
    unknown = subprocess.check_output(["git", "-C", str(source), "ls-files", "--others", "--exclude-standard", "-z"]).decode().split("\0")
    allowed_untracked = {record["path"] for record in reconstructed} | {
        record["path"] for patch in PINS["patches"] for record in patch["files"]
        if record["before_sha256"] is None}
    if set(filter(None, unknown)) - allowed_untracked:
        raise ValueError("source tree contains untracked files outside reconstructed battery includes")
    merged, requested = merge_config(config_text)
    config_path = output / ".config"
    # Avoid unnecessary olddefconfig timestamp changes on repeat builds with
    # the exact same source, fragments and captured configuration.
    fingerprint = digest((config_text + merged + json.dumps(applied, sort_keys=True)).encode())
    fingerprint_path = output / "configuration-input.sha256"
    if not config_path.exists() or not fingerprint_path.exists() or fingerprint_path.read_text().strip() != fingerprint:
        atomic_write(config_path, merged.encode())
    version = subprocess.check_output([str(compiler), "--version"], text=True).splitlines()[0]
    machine = subprocess.check_output([str(compiler), "-dumpmachine"], text=True).strip()
    if not machine.startswith("arm") or machine.startswith("aarch64"):
        raise ValueError("cross compiler does not target ARM32")
    environment = dict(os.environ, LC_ALL="C", KBUILD_BUILD_USER="diamond", KBUILD_BUILD_HOST="builder",
                       KBUILD_BUILD_VERSION="1", KBUILD_BUILD_TIMESTAMP="Fri May 4 08:22:34 UTC 2018")
    make = ["make", "-C", str(source), f"O={output}", "ARCH=arm", "TARGET_PRODUCT=pixi2_7_tmo",
            f"CROSS_COMPILE={prefix}", "HOSTCFLAGS=-O2 -fcommon"]
    log_path = output / "build.log"
    with log_path.open("wb") as log:
        def stage(name: str, targets: list[str]):
            print(f"[kernel-build] {name}; log: {log_path}", file=sys.stderr, flush=True)
            result = subprocess.run(make + targets, env=environment, stdout=log, stderr=subprocess.STDOUT)
            log.flush()
            if result.returncode:
                with log_path.open("rb") as errors:
                    errors.seek(max(0, log_path.stat().st_size - 12000))
                    print(errors.read().decode(errors="replace"), file=sys.stderr)
                raise ValueError(f"{name} failed with exit status{result.returncode}; see {log_path}")
        stage("resolve board configuration", ["olddefconfig"])
        actual_config_text = config_path.read_text()
        actual = settings(actual_config_text)
        mismatch = {key: {"requested": value, "actual": actual.get(key, "n")}
                    for key, value in requested.items() if actual.get(key, "n") != value}
        if mismatch:
            raise ValueError("required kernel options did not resolve: " + json.dumps(mismatch, sort_keys=True))
        atomic_write(fingerprint_path, (fingerprint + "\n").encode())
        stage("compile kernel, board DT and modules", [f"-j{args.jobs}", "zImage", "dtbs", "modules"])
    image_path = output / "arch/arm/boot/zImage"
    if kernel_architecture(image_path.read_bytes()) != "arm":
        raise ValueError("compiled kernel is not an ARM32 zImage")
    if extract_kernel_config(image_path.read_bytes()) != config_path.read_text():
        raise ValueError("compiled kernel IKCONFIG differs from the resolved configuration")
    dtb_path = output / "arch/arm/boot/dts/msm8916-mtp.dtb"
    qcdt, comparison = build_qcdt(dtb_path.read_bytes(), meta["page_size"], captured_entries)
    comparison["complete_qcdt_matches_captured_stock"] = qcdt == captured_dt
    comparison["compiled_qcdt_sha256"] = digest(qcdt)
    comparison["captured_qcdt_sha256"] = digest(captured_dt)
    atomic_write(output / "zImage", image_path.read_bytes())
    atomic_write(output / "dt.img", qcdt)
    atomic_write(output / "kernel.config", config_path.read_bytes())
    atomic_write(output / "stock.config", config_text.encode())
    elf_arm32(output / "vmlinux")
    symbols_text = subprocess.check_output([prefix + "nm", "--defined-only", str(output / "vmlinux")], text=True)
    symbols = {}
    for line in symbols_text.splitlines():
        parts = line.split()
        if len(parts) == 3:
            symbols[parts[2]] = int(parts[0], 16)
    for forbidden in ("gup_init_update_proc", "gup_update_proc", "init_wr_node"):
        if forbidden in symbols:
            raise ValueError(f"Goodix firmware/debug operation unexpectedly linked: {forbidden}")
    start, end = symbols.get("_text"), symbols.get("_end")
    if start is None or end is None or end <= start:
        raise ValueError("could not establish kernel text/data/BSS memory span")
    span = end - start
    stock_file_size = stock_image_size(stock_kernel)
    memory = {"text_virtual_address": start, "end_virtual_address": end, "span_bytes_including_bss": span,
              "uncompressed_image_bytes": (output / "arch/arm/boot/Image").stat().st_size,
              "stock_uncompressed_image_bytes": stock_file_size,
              "header_kernel_address": meta["kernel_address"], "header_ramdisk_address": meta["ramdisk_address"],
              "header_range_would_overlap_ramdisk": meta["kernel_address"] + span > meta["ramdisk_address"],
              "placement_status": "Header addresses preserved; actual LK relocation is not established. Known-working stock Image itself exceeds the header gap; no header-only safety claim is made."}
    compiled_drivers = []
    for (name, symbol, relative), linked_symbol in zip(DRIVERS, LINK_SYMBOLS, strict=True):
        path = output / relative
        if actual.get(symbol) != "y" or not path.is_file():
            raise ValueError(f"required driver was not compiled: {name} ({relative})")
        elf_arm32(path)
        object_symbols = subprocess.check_output([prefix + "nm", "--defined-only", str(path)], text=True)
        if (linked_symbol not in symbols or not any(line.split()[-1:] == [linked_symbol]
                                                   for line in object_symbols.splitlines())):
            raise ValueError(f"required driver entry point did not survive the final link: {linked_symbol}")
        compiled_drivers.append({"name": name, "config_symbol": symbol, "config_value": actual[symbol],
                                 "status": "compiled", "object": {"path": relative, "sha256": file_hash(path)},
                                 "linked_symbol": linked_symbol, "linked_address": symbols[linked_symbol]})
    release = (output / "include/config/kernel.release").read_text().strip()
    module_files = package_modules(output, release)
    base = settings(config_text)
    changes = {key: {"stock": base.get(key, "n"), "built": actual.get(key, "n")}
               for key in sorted(base.keys() | actual.keys()) if base.get(key, "n") != actual.get(key, "n")}
    config_report = {"requested_options": requested, "all_requested_options_resolved": True,
                     "changes_from_captured_stock": changes, "goodix_auto_update_and_debug_disabled": True,
                     "firmware_update_symbols_absent": True}
    write_json(output / "config-report.json", config_report)
    write_json(output / "dt-report.json", comparison)

    def product(path: str):
        return {"path": path, "sha256": file_hash(output / path), "bytes": (output / path).stat().st_size}

    report = {"schema": "diamond.alcatel9006w.kernel-build.v1", "arch": "arm", "kernel_release": release,
              "kernel": product("zImage"), "dt_image": product("dt.img"), "config": product("kernel.config"),
              "modules": {"path": "modules", "files": module_files} if module_files else None,
              "source": {**PINS["source"], "patches": applied, "generated_battery_includes": reconstructed,
                         "external_source_files": PINS.get("external_source_files", [])},
              "toolchain": {**(PINS["toolchain"] if compiler_sha == PINS["toolchain"]["gcc_sha256"] else {"commit": None}),
                            "gcc_sha256": compiler_sha, "compiler_version": version, "target": machine},
              "stock_boot_sha256": digest(stock), "stock_qcdt_sha256": digest(captured_dt),
              "compiled_drivers": compiled_drivers, "memory": memory,
              "vmlinux": product("vmlinux"),
              "config_report": product("config-report.json"), "dt_report": product("dt-report.json"),
              "config_fragments": [{"path": str(path.relative_to(BOARD)), "sha256": file_hash(path)} for path in FRAGMENTS],
              "hardware_validation": "Not boot-tested; compile and captured-DT comparisons only. Modem drivers do not supply firmware, RIL, calls, SMS or data services."}
    write_json(output / "manifest.json", report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--cross-compile", required=True, help="Prefix ending in arm-eabi- or equivalent")
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--stock-boot", type=Path, required=True, help="Captured ARM32 boot; supplies measured configuration and battery DT data")
    parser.add_argument("--jobs", type=int, default=min(os.cpu_count() or 1, 8))
    args = parser.parse_args()
    try:
        report = compile_kernel(args)
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"kernel build failed: {error}\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
