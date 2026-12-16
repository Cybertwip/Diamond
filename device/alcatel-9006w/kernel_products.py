# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Validate source-built kernel products before using them in a boot image."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re

SCHEMA = "diamond.alcatel9006w.kernel-build.v1"

# DRM's framebuffer console can work without the character-device interface.
# Diamond opens and maps /dev/fb0; neither fbcon nor a manually created node can
# replace the fbdev character driver omitted when CONFIG_FB_DEVICE is unset.
MAINLINE_FBDEV_REQUIRED = (
    "CONFIG_FB_CORE", "CONFIG_FB_DEVICE", "CONFIG_DRM_FBDEV_EMULATION",
)

# These requirements belong to the packaged runtime, not to an optional build
# receipt. The ARM32 BusyBox and Go helper use the legacy time32/futex ABI, and
# the dashboard contains Thumb code. Keep the ARM helper-page ABI available for
# compatible ARM libraries too. APCS also needs its declared A53 PLL supplier;
# omitting it delays the RPM mailbox dependency chain and prevents the APCS
# clock from binding. Importing an older product must recheck these requirements.
ARM32_REQUIRED = ("CONFIG_ARM", "CONFIG_ARM_THUMB")
ARM64_REQUIRED = ("CONFIG_ARM64", "CONFIG_64BIT", "CONFIG_ARM64_4K_PAGES",
                  "CONFIG_ARM64_VA_BITS_48", "CONFIG_COMPAT", "CONFIG_ARM_PSCI_FW",
                  "CONFIG_BLK_DEV_LOOP", "CONFIG_SQUASHFS", "CONFIG_SQUASHFS_ZSTD")
COMMON_REQUIRED = (
    "CONFIG_KUSER_HELPERS",
    "CONFIG_COMPAT_32BIT_TIME", "CONFIG_BLK_DEV_INITRD", "CONFIG_RD_GZIP",
    "CONFIG_DEVTMPFS", "CONFIG_TMPFS", "CONFIG_BINFMT_ELF",
    "CONFIG_USB_GADGET", "CONFIG_USB_CONFIGFS", "CONFIG_USB_CONFIGFS_ACM",
    "CONFIG_USB_CHIPIDEA", "CONFIG_USB_CHIPIDEA_UDC",
    "CONFIG_QCOM_A53PLL",
    "CONFIG_SOUND", "CONFIG_SND", "CONFIG_SND_PROC_FS",
    "CONFIG_IIO", "CONFIG_INV_MPU6050_I2C", "CONFIG_KXCJK1013",
    "CONFIG_PRINTK", "CONFIG_VT", "CONFIG_VT_CONSOLE",
    "CONFIG_DRM_DIAMOND_PIXI7_SPLASH", "CONFIG_ZLIB_INFLATE",
    "CONFIG_PM_DEVFREQ", "CONFIG_DEVFREQ_GOV_SIMPLE_ONDEMAND", "CONFIG_DEVFREQ_THERMAL",
    *MAINLINE_FBDEV_REQUIRED,
)

MAINLINE_RUNTIME_REQUIRED = ARM32_REQUIRED + COMMON_REQUIRED

# An old receipt must not silently restore the unverified UART polling console.
# Disabled bools may be omitted from the parsed list of enabled .config values.
MAINLINE_RUNTIME_DISABLED = ("CONFIG_SERIAL_MSM_CONSOLE", "CONFIG_FRAMEBUFFER_CONSOLE")

BOOTLOG_REQUIRED = ("CONFIG_DIAMOND_BOOTLOG", "CONFIG_PSTORE",
                    "CONFIG_PSTORE_ZONE", "CONFIG_PSTORE_CONSOLE")


def kernel_release(report: dict) -> str:
    release = report.get("kernel_release") or report.get("release")
    if not isinstance(release, str) or not re.fullmatch(r"[A-Za-z0-9._+-]{1,128}", release):
        raise ValueError("Compiled kernel report has no usable release string")
    return release


def mainline_runtime_required(config: dict[str, str]):
    return (ARM64_REQUIRED if config.get("CONFIG_ARM64") == "y" else ARM32_REQUIRED) + COMMON_REQUIRED


def validate_mainline_runtime(config: dict[str, str]) -> None:
    required = mainline_runtime_required(config)
    missing = [f"{name}=y (resolved {config.get(name, 'unset')})"
               for name in required if config.get(name) != "y"]
    if missing:
        raise ValueError("mainline kernel lacks required runtime support: " + "; ".join(missing)
                         + "; rebuild with the current board profile")
    enabled = [f"{name}={config[name]}" for name in MAINLINE_RUNTIME_DISABLED
               if config.get(name, "n") != "n"]
    if enabled:
        raise ValueError("mainline kernel enables an incompatible display or hardware UART console: "
                         + "; ".join(enabled) + "; rebuild with the current board profile")


def load_products(manifest: Path) -> tuple[dict, dict]:
    manifest = manifest.resolve(strict=True)
    if not manifest.is_file() or manifest.stat().st_size > 2 * 1024 * 1024:
        raise ValueError("kernel build manifest is not a bounded regular file")
    report = json.loads(manifest.read_text())
    if not isinstance(report, dict) or report.get("schema") != SCHEMA or report.get("arch") not in ("arm", "arm64"):
        raise ValueError("kernel build manifest must describe a source-built ARM 9006W kernel")
    if report["arch"] == "arm64" and report.get("profile") != "msm8916-mainline":
        raise ValueError("ARM64 requires the mainline Pixi 7 profile")
    if report.get("profile") not in (None, "msm8916-mainline"):
        raise ValueError("kernel build manifest has an unsupported board profile")
    if report.get("profile") == "msm8916-mainline" and "config_report" not in report:
        raise ValueError("mainline kernel products require their resolved configuration report")
    source = report.get("source")
    if not isinstance(source, dict) or not re.fullmatch(r"[0-9a-f]{40}", str(source.get("commit", ""))):
        raise ValueError("kernel build manifest has no resolved source revision")
    base = manifest.parent

    def resolve(relative: str) -> Path:
        if not isinstance(relative, str) or not relative or Path(relative).is_absolute() or ".." in Path(relative).parts:
            raise ValueError("kernel product paths must be relative to their build manifest")
        path = (base / relative).resolve(strict=True)
        if not path.is_relative_to(base):
            raise ValueError("kernel product resolves outside its build directory")
        return path

    def file_record(record: dict, label: str) -> Path:
        if not isinstance(record, dict) or not re.fullmatch(r"[0-9a-f]{64}", str(record.get("sha256", ""))):
            raise ValueError(f"kernel product {label} has no SHA-256")
        path = resolve(record.get("path"))
        if not path.is_file() or path.stat().st_size > 256 * 1024 * 1024:
            raise ValueError(f"kernel product {label} is not a bounded regular file")
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        if digest.hexdigest() != record["sha256"]:
            raise ValueError(f"kernel product {label} SHA-256 mismatch")
        return path

    products = {name: file_record(report.get(name), name) for name in ("kernel", "dt_image", "config")}
    for name in ("config_report", "dt_report", "vmlinux", "emmc_bootlog_report"):
        if name in report:
            products[name] = file_record(report[name], name)
    products["modules"] = None
    module_record = report.get("modules")
    if module_record is not None:
        if not isinstance(module_record, dict) or not isinstance(module_record.get("files"), list):
            raise ValueError("kernel modules require a complete hashed inventory")
        directory = resolve(module_record.get("path"))
        if not directory.is_dir() or len(module_record["files"]) > 4096:
            raise ValueError("invalid kernel modules directory or inventory")
        expected = set()
        for item in module_record["files"]:
            if not isinstance(item, dict) or not isinstance(item.get("path"), str):
                raise ValueError("invalid kernel module inventory entry")
            name = item["path"]
            if Path(name).is_absolute() or ".." in Path(name).parts or name in expected:
                raise ValueError("invalid or duplicate kernel module inventory path")
            record = {"path": str(directory.relative_to(base) / name), "sha256": item.get("sha256")}
            file_record(record, "module " + name)
            expected.add(name)
        actual = set()
        for path in directory.rglob("*"):
            if path.is_symlink():
                raise ValueError("staged kernel modules must not contain symlinks")
            if path.is_file():
                actual.add(path.relative_to(directory).as_posix())
            elif not path.is_dir():
                raise ValueError("staged kernel modules must contain only regular files and directories")
        if actual != expected:
            raise ValueError("kernel module files differ from the build inventory")
        products["modules"] = directory
    drivers = report.get("compiled_drivers")
    if not isinstance(drivers, list) or not 1 <= len(drivers) <= 1024:
        raise ValueError("kernel build manifest lacks compiled driver evidence")
    config = dict(re.findall(r"^(CONFIG_[A-Za-z0-9_]+)=(.+)$", products["config"].read_text(), re.MULTILINE))
    if report.get("profile") == "msm8916-mainline":
        validate_mainline_runtime(config)
        if (config.get("CONFIG_ARM64") == "y") != (report["arch"] == "arm64"):
            raise ValueError("Kernel architecture does not match the resolved configuration")
        if report["arch"] == "arm64":
            from boot_image import kernel_architecture
            if kernel_architecture(products["kernel"].read_bytes()) != "arm64" or config.get("CONFIG_ARM") == "y":
                raise ValueError("ARM64 kernel manifest requires a native Image and configuration")
    objects = set()
    for driver in drivers:
        if (not isinstance(driver, dict) or not isinstance(driver.get("name"), str)
                or not driver["name"] or driver.get("status") != "compiled"
                or not re.fullmatch(r"CONFIG_[A-Za-z0-9_]+", str(driver.get("config_symbol", "")))
                or driver.get("config_value") not in ("y", "m")
                or config.get(driver["config_symbol"]) != driver["config_value"]):
            raise ValueError("compiled driver evidence does not match the resolved kernel configuration")
        path = file_record(driver.get("object"), "driver " + driver["name"])
        if path in objects:
            raise ValueError("compiled driver evidence repeats an object")
        objects.add(path)
    if ("emmc_bootlog" in report or "emmc_bootlog_report" in report
            or config.get("CONFIG_DIAMOND_BOOTLOG", "n") != "n"
            or any(driver["config_symbol"] == "CONFIG_DIAMOND_BOOTLOG" for driver in drivers)):
        log = report.get("emmc_bootlog")
        portable_disabled = (report.get("profile") == "msm8916-mainline" and report.get("input_kind") == "device-model" and isinstance(log, dict)
                             and log.get("enabled") is False and log.get("compiled") is False
                             and log.get("reason") == "portable-model-without-unit-binding")
        if portable_disabled:
            if (config.get("CONFIG_DIAMOND_BOOTLOG", "n") != "n"
                    or any(driver["config_symbol"] == "CONFIG_DIAMOND_BOOTLOG" for driver in drivers)
                    or "emmc_bootlog_report" not in products):
                raise ValueError("portable model must not contain an unbound eMMC boot writer")
            if json.loads(products["emmc_bootlog_report"].read_text()) != log:
                raise ValueError("disabled model bootlog report differs from its kernel manifest")
            return products, report
        if (report.get("profile") != "msm8916-mainline" or not isinstance(log, dict)
                or log.get("enabled") is not True or log.get("compiled") is not True
                or log.get("backend") != "diamond_bootlog"
                or "emmc_bootlog_report" not in products):
            raise ValueError("persistent bootlog requires its compiled mainline profile and hashed report")
        missing = [name for name in BOOTLOG_REQUIRED if config.get(name) != "y"]
        if missing:
            raise ValueError("persistent bootlog lacks built-in support: " + ", ".join(missing))
        if not any(driver["config_symbol"] == "CONFIG_DIAMOND_BOOTLOG"
                   and driver["config_value"] == "y" for driver in drivers):
            raise ValueError("persistent bootlog has no compiled driver object evidence")
        log_path = products["emmc_bootlog_report"]
        if log_path.stat().st_size > 64 * 1024 or json.loads(log_path.read_text()) != log:
            raise ValueError("persistent bootlog report differs from its kernel manifest")
    return products, report
