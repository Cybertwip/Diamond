#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Build the 9006W ARM32 or experimental ARM64 upstream kernel profile."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile

from captured import generate, parse_fdt, qcdt_image, sha, validate_panel_power_dtb
from hardware import validate_hardware_dtb
from boot_keys import validate_boot_recovery_dtb
from gpu import validate_gpu_dtb, validate_gpu_config
from touch import validate_touch_dtb
from camera_wiring import validate_unbound_camera_dtb
from display_handoff import validate_display_handoff_dtb
from radio_memory import validate_radio_memory_dtb
from splash_asset import header as splash_header

HERE = Path(__file__).resolve().parent
BOARD = HERE.parent
sys.path.insert(0, str(BOARD))
sys.path.insert(0, str(BOARD.parent / "common"))
from hyperram.install import install as install_hyperram
from kernel_ccache import configure as kernel_cache, locate_compiler
from boot_image import kernel_architecture, pixi7_arm64_layout
from kernel_config import extract_kernel_config
from kernel_products import MAINLINE_FBDEV_REQUIRED, validate_mainline_runtime
from emmc_bootlog import profile_for_capture, validate_profile
from gpt import load_capture

PANEL_KCONFIG = """\n# Diamond 9006W mainline panel begin
config DRM_PANEL_DIAMOND_HX8279A
	tristate "Alcatel 9006W HX8279A panel"
	depends on OF && DRM_MIPI_DSI && BACKLIGHT_CLASS_DEVICE
	help
	  Build the 9006W panel port using commands and timings generated from
	  this device's captured stock boot, including its recovered external
	  power/bias GPIO sequence.
# Diamond 9006W mainline panel end
"""

BOOTLOG_KCONFIG = """\n# Diamond 9006W persistent console begin
config DIAMOND_BOOTLOG
	bool "Alcatel 9006W bounded BOOT-tail console"
	depends on (ARM || ARM64) && ARCH_QCOM && OF && BLOCK && PSTORE=y && PSTORE_CONSOLE
	select PSTORE_ZONE
	help
	  Persist console messages in a capture-bound 2 MiB BOOT tail only when
	  a unique bootlog ID also matches the installed Android boot header.
	  Normal process-context eMMC writes only; no panic-write guarantee.
# Diamond 9006W persistent console end
"""

POWER_KCONFIG = """\n# Diamond 9006W captured-cell PM8916 policy begin
config BATTERY_DIAMOND_PM8916_MONITOR
	bool "Alcatel 9006W captured-cell charging and power telemetry"
	depends on OF && IIO && MFD_SPMI_PMIC
	help
	  Report measured voltage, temperature, PMIC status and battery identity.
	  Use only the captured TCP032B2 profile with checked thermistor, battery
	  ID, USB current budget and protection register readback. Invalid inputs
	  disable charging. No capacity is invented from terminal voltage.
# Diamond 9006W captured-cell PM8916 policy end
"""

POWEROFF_KCONFIG = """\n# Diamond 9006W verified PM8916 shutdown begin
config POWER_RESET_DIAMOND_PM8916
	bool "Alcatel 9006W verified PM8916 power-off"
	depends on OF && MFD_SPMI_PMIC && POWER_RESET_MSM
	help
	  Verify the PM8916 PS_HOLD shutdown type and enable before permitting
	  PS_HOLD deassertion. Uses the stock PMIC sequence and settling delay;
	  does not alter charging policy or USB wake sources.
# Diamond 9006W verified PM8916 shutdown end
"""

SPLASH_KCONFIG = """\n# Diamond 9006W initial display frame begin
config DRM_DIAMOND_PIXI7_SPLASH
	bool "Alcatel 9006W Microsoft to Diamond display handoff"
	depends on OF && DRM_MSM=y && DRM_FBDEV_EMULATION && !FRAMEBUFFER_CONSOLE
	depends on BACKLIGHT_CLASS_DEVICE=y
	select ZLIB_INFLATE
	help
	  Prepare the captured-size Microsoft artwork before the first fbdev
	  modeset. Userspace starts the Diamond spinner and takes over that
	  framebuffer. No background kernel painter runs after initialization.
# Diamond 9006W initial display frame end
"""

DRIVERS = [
    ("MSM8916 CPU PLL", "CONFIG_QCOM_A53PLL", "drivers/clk/qcom/a53-pll.o"),
    ("MSM8916 display", "CONFIG_DRM_MSM", "drivers/gpu/drm/msm/msm_drv.o"),
    ("Adreno GPU devfreq", "CONFIG_PM_DEVFREQ", "drivers/devfreq/devfreq.o"),
    ("Adreno GPU ondemand governor", "CONFIG_DEVFREQ_GOV_SIMPLE_ONDEMAND", "drivers/devfreq/governor_simpleondemand.o"),
    ("Adreno GPU thermal cooling", "CONFIG_DEVFREQ_THERMAL", "drivers/thermal/devfreq_cooling.o"),
    ("9006W early MDSS backlight guard", "CONFIG_DRM_DIAMOND_PIXI7_SPLASH", "drivers/gpu/drm/msm/msm_mdss.o"),
    ("9006W Microsoft initial display frame", "CONFIG_DRM_DIAMOND_PIXI7_SPLASH", "drivers/gpu/drm/msm/diamond-pixi7-splash.o"),
    ("Display and GPU IOMMU ownership", "CONFIG_DRM_MSM", "drivers/gpu/drm/msm/msm_iommu.o"),
    ("Framebuffer userspace character driver", "CONFIG_FB_DEVICE", "drivers/video/fbdev/core/fb_chrdev.o"),
    ("Framebuffer device-node registration", "CONFIG_FB_DEVICE", "drivers/video/fbdev/core/fbsysfs.o"),
    ("9006W HX8279A panel", "CONFIG_DRM_PANEL_DIAMOND_HX8279A", "drivers/gpu/drm/panel/panel-diamond-hx8279a.o"),
    ("GT967 touchscreen", "CONFIG_TOUCHSCREEN_GOODIX", "drivers/input/touchscreen/goodix.o"),
    ("9006W physical Volume Up", "CONFIG_KEYBOARD_GPIO", "drivers/input/keyboard/gpio_keys.o"),
    ("PM8916 physical Volume Down and initial held state", "CONFIG_INPUT_PM8941_PWRKEY", "drivers/input/misc/pm8941-pwrkey.o"),
    ("MPU6050 orientation sensor", "CONFIG_INV_MPU6050_I2C", "drivers/iio/imu/inv_mpu6050/inv_mpu_i2c.o"),
    ("Kionix KXTJ2-1009 orientation sensor (live chip ID 0x09)", "CONFIG_KXCJK1013", "drivers/iio/accel/kxcjk-1013.o"),
    ("Qualcomm eMMC/SD", "CONFIG_MMC_SDHCI_MSM", "drivers/mmc/host/sdhci-msm.o"),
    ("MSM USB controller", "CONFIG_USB_CHIPIDEA_MSM", "drivers/usb/chipidea/ci_hdrc_msm.o"),
    ("USB PHY", "CONFIG_PHY_QCOM_USB_HS", "drivers/phy/qualcomm/phy-qcom-usb-hs.o"),
    ("MSM8916 camera control interface (DT remains disabled)", "CONFIG_I2C_QCOM_CCI", "drivers/i2c/busses/i2c-qcom-cci.o"),
    ("USB host core (DT remains peripheral)", "CONFIG_USB_CHIPIDEA_HOST", "drivers/usb/chipidea/host.o"),
    ("USB Video Class capture", "CONFIG_USB_VIDEO_CLASS", "drivers/media/usb/uvc/uvc_driver.o"),
    ("V4L2 video-device registration", "CONFIG_VIDEO_DEV", "drivers/media/v4l2-core/v4l2-dev.o"),
    ("USB ACM console", "CONFIG_USB_F_ACM", "drivers/usb/gadget/function/f_acm.o"),
    ("PM8916 PWM", "CONFIG_LEDS_QCOM_LPG", "drivers/leds/rgb/leds-qcom-lpg.o"),
    ("PM8916 voltage monitor", "CONFIG_BATTERY_PM8916_BMS_VM", "drivers/power/supply/pm8916_bms_vm.o"),
    ("PM8916 charger", "CONFIG_CHARGER_PM8916_LBC", "drivers/power/supply/pm8916_lbc.o"),
    ("PM8916 captured-cell charging and telemetry", "CONFIG_BATTERY_DIAMOND_PM8916_MONITOR", "drivers/power/supply/pm8916-diamond-monitor.o"),
    ("PM8916 verified shutdown", "CONFIG_POWER_RESET_DIAMOND_PM8916", "drivers/power/reset/pm8916-diamond-poweroff.o"),
    ("PM8916 calibrated ADC", "CONFIG_QCOM_SPMI_VADC", "drivers/iio/adc/qcom-spmi-vadc.o"),
    ("Qualcomm WCNSS remoteproc", "CONFIG_QCOM_WCNSS_PIL", "drivers/remoteproc/qcom_wcnss.o"),
    ("Qualcomm WCNSS calibration transport", "CONFIG_QCOM_WCNSS_CTRL", "drivers/soc/qcom/wcnss_ctrl.o"),
    ("Qualcomm WCN36xx Wi-Fi", "CONFIG_WCN36XX", "drivers/net/wireless/ath/wcn36xx/main.o"),
    ("Qualcomm modem remoteproc", "CONFIG_QCOM_Q6V5_MSS", "drivers/remoteproc/qcom_q6v5_mss.o"),
    ("Qualcomm shared-memory transport", "CONFIG_RPMSG_QCOM_SMD", "drivers/rpmsg/qcom_smd.o"),
    ("Qualcomm modem data transport", "CONFIG_QCOM_BAM_DMUX", "drivers/net/wwan/qcom_bam_dmux.o"),
    ("MSM8916 DATA5_CNTL QMI and DATA1/DATA4 AT control", "CONFIG_RPMSG_WWAN_CTRL", "drivers/net/wwan/rpmsg_wwan_ctrl.o"),
    ("Qualcomm audio APR transport", "CONFIG_QCOM_APR", "drivers/soc/qcom/apr.o"),
    ("MSM8916 QDSP6 media card", "CONFIG_SND_SOC_APQ8016_SBC", "sound/soc/qcom/apq8016_sbc.o"),
    ("ALSA diagnostic proc interface", "CONFIG_SND_PROC_FS", "sound/core/info.o"),
    ("QDSP6 media PCM", "CONFIG_SND_SOC_QDSP6_ASM_DAI", "sound/soc/qcom/qdsp6/q6asm-dai.o"),
    ("QDSP6 audio routing", "CONFIG_SND_SOC_QDSP6_ROUTING", "sound/soc/qcom/qdsp6/q6routing.o"),
    ("MSM8916 digital audio codec", "CONFIG_SND_SOC_MSM8916_WCD_DIGITAL", "sound/soc/codecs/msm8916-wcd-digital.o"),
    ("PM8916 analog audio codec", "CONFIG_SND_SOC_MSM8916_WCD_ANALOG", "sound/soc/codecs/msm8916-wcd-analog.o"),
    ("PM8916 RTC", "CONFIG_RTC_DRV_PM8XXX", "drivers/rtc/rtc-pm8xxx.o"),
    ("Qualcomm RNG binding", "CONFIG_CRYPTO_DEV_QCOM_RNG", "drivers/crypto/qcom-rng.o"),
    ("QRTR remote-filesystem/service transport", "CONFIG_QRTR_SMD", "net/qrtr/smd.o"),
    ("Qualcomm SoC identity", "CONFIG_QCOM_SOCINFO", "drivers/soc/qcom/socinfo.o"),
    ("9006W explicit EDL restart", "CONFIG_POWER_RESET_MSM_EDL", "drivers/power/reset/msm-poweroff.o"),
    ("Qualcomm secure-monitor EDL call", "CONFIG_QCOM_SCM", "drivers/firmware/qcom/qcom_scm.o"),
    ("9006W bounded persistent console", "CONFIG_DIAMOND_BOOTLOG", "fs/pstore/diamond-bootlog.o"),
]

FBDEV_LINK_PROOFS = {
    "drivers/video/fbdev/core/fb_chrdev.o": "fb_register_chrdev",
    "drivers/video/fbdev/core/fbsysfs.o": "fb_device_create",
}

CAMERA_LINK_PROOFS = {
    "drivers/i2c/busses/i2c-qcom-cci.o": "cci_probe",
    "drivers/usb/chipidea/host.o": "ci_hdrc_host_init",
    "drivers/media/usb/uvc/uvc_driver.o": "uvc_probe",
    "drivers/media/v4l2-core/v4l2-dev.o": "__video_register_device",
}

FEATURES = {
    "camera_control_groundwork": {"symbols": ["CONFIG_I2C_QCOM_CCI"],
                                  "note": "MSM8916 CCI compiled. Production CCI and CAMSS remain disabled with no sensor endpoints."},
    "usb_camera": {"symbols": ["CONFIG_USB_CHIPIDEA_HOST", "CONFIG_VIDEO_DEV", "CONFIG_USB_VIDEO_CLASS"],
                   "note": "ARM V4L2/UVC and host support built in. The production DT remains fixed peripheral; physical USB capture needs verified board-level OTG ID/VBUS/role wiring. No onboard sensor is enabled or tested."},
    "persistent_console": {"symbols": ["CONFIG_PSTORE", "CONFIG_PSTORE_CONSOLE", "CONFIG_PSTORE_ZONE", "CONFIG_DIAMOND_BOOTLOG"],
                           "note": "Capture-bound BOOT-tail console via upstream pstore/zone; kernel-owned mount and deferred normal-context eMMC writes. Requires a valid matching boot ID, eMMC and worker progress; no panic or earliest-boot guarantee."},
    "kernel_logging": {"symbols": ["CONFIG_PRINTK", "CONFIG_VT", "CONFIG_VT_CONSOLE"],
                       "note": "Kernel ring buffer, persistent logger and virtual-console ABI retained. Framebuffer text console and unverified UART polling are disabled; the configfs USB shell is independent."},
    "initial_display": {"symbols": ["CONFIG_DRM_DIAMOND_PIXI7_SPLASH", "CONFIG_ZLIB_INFLATE"],
                        "note": "The backlight supplier binds before MDSS probe; illumination is guarded before MDSS reset/child DMA setup, and native Microsoft artwork is prepared before initial DRM scanout. No repaint worker; userspace owns the later Diamond spinner. Physical handoff timing needs a device test."},
    "cpu_clock_provider": {"symbols": ["CONFIG_QCOM_A53PLL", "CONFIG_QCOM_CLK_APCS_MSM8916", "CONFIG_QCOM_APCS_IPC"],
                           "note": "The enabled A53 PLL supplies the APCS clock. Its omission can defer APCS mailbox/RPM supplier probing; compiling it does not establish hardware boot success."},
    "userspace_abi": {"symbols": ["CONFIG_ARM_THUMB", "CONFIG_KUSER_HELPERS", "CONFIG_COMPAT_32BIT_TIME"],
                      "note": "Thumb-2 dashboard and standard ARM helper ABI; legacy ARM time/futex syscalls required by BusyBox and the Go helper. Linked time32 handlers must not resolve to ENOSYS."},
    "display": {"symbols": ["CONFIG_DRM_MSM", "CONFIG_DRM_MSM_MDP5", "CONFIG_DRM_MSM_DSI", "CONFIG_DRM_PANEL_DIAMOND_HX8279A", "CONFIG_DRM_FBDEV_EMULATION"],
                "note": "DRM/KMS with fbdev emulation; captured panel commands and recovered stock power/bias sequence; hardware not tested."},
    "gpu_devfreq": {"symbols": ["CONFIG_PM_DEVFREQ", "CONFIG_DEVFREQ_GOV_SIMPLE_ONDEMAND", "CONFIG_DEVFREQ_THERMAL"],
                    "note": "Upstream Adreno devfreq and thermal cooling, using the existing MSM8916 OPPs and OXILI GDSC. Configuration and linked objects are checked; physical acceleration and sustained thermal behavior need device validation."},
    "framebuffer_device": {"symbols": list(MAINLINE_FBDEV_REQUIRED),
                           "note": "Built-in /dev/fb0 character-driver and device-node registration for the Diamond dashboard. The framebuffer console alone does not provide this userspace interface."},
    "touch": {"symbols": ["CONFIG_I2C_QUP", "CONFIG_TOUCHSCREEN_GOODIX", "CONFIG_INPUT_EVDEV"],
              "note": "Upstream GT967 driver and captured GPIO117/12/I2C5 wiring; calibration and hardware input untested."},
    "orientation": {"symbols": ["CONFIG_INV_MPU6050_I2C", "CONFIG_KXCJK1013"],
                    "note": "Live Kionix WHO_AM_I 0x09 identifies KXTJ2-1009 at 0x0e; the captured MPU6050 alternative at 0x68 remains supported. The Kionix path verifies the vendor-supported chip IDs before writes and uses the stock GPIO115 polarity, L17/L6 supplies and axis mapping. Only a successfully bound sensor can drive the two landscape orientations; physical axes require a live check."},
    "storage": {"symbols": ["CONFIG_MMC_SDHCI_MSM", "CONFIG_MMC_BLOCK", "CONFIG_EXT4_FS"],
                "note": "Upstream SDHCI with captured/reference-design PM8916 supplies; does not alter partition layout."},
    "media_audio": {"symbols": ["CONFIG_SND_SOC_APQ8016_SBC", "CONFIG_SND_SOC_QDSP6", "CONFIG_QCOM_APR", "CONFIG_SND_SOC_MSM8916_WCD_ANALOG", "CONFIG_SND_SOC_MSM8916_WCD_DIGITAL"],
                    "note": "Captured internal codec / primary MI2S wiring with upstream QDSP6 media PCM transport, card Diamond-Pixi7. Requires matching modem firmware/APR to start. Voice-call routing is not established by media ALSA support; physical playback/capture remain unverified."},
    "rtc": {"symbols": ["CONFIG_RTC_DRV_PM8XXX", "CONFIG_RTC_HCTOSYS", "CONFIG_RTC_INTF_SYSFS", "CONFIG_RTC_INTF_DEV"],
            "note": "Expose existing PM8916 RTC and initialize system time from rtc0 when valid. No guessed date or RTC register writes; NTP is needed if the hardware clock is unset."},
    "rng": {"symbols": ["CONFIG_HW_RANDOM", "CONFIG_CRYPTO_DEV_QCOM_RNG"],
            "note": "Bind the actual qcom,prng node using upstream semantics. Linux 6.12.121 deliberately does not credit this older PRNG as entropy; no TRNG relabeling, quality override or predictable random fallback."},
    "usb_console": {"symbols": ["CONFIG_USB_CHIPIDEA_MSM", "CONFIG_PHY_QCOM_USB_HS", "CONFIG_USB_CONFIGFS_ACM"],
                    "note": "Upstream ChipIdea UDC and configfs ACM; legacy android_usb sysfs is not used."},
    "power": {"symbols": ["CONFIG_REGULATOR_QCOM_SMD_RPM", "CONFIG_BATTERY_DIAMOND_PM8916_MONITOR", "CONFIG_QCOM_SPMI_VADC"],
              "note": "TCP032B2 charging requires live battery ID, VBAT, temperature, protection readback and a controller current budget. The powered USB gadget starts at 100 mA. Host configuration and suspend events replace that budget. Physical charging still requires a device check."},
    "wifi": {"symbols": ["CONFIG_WCN36XX", "CONFIG_QCOM_WCNSS_CTRL", "CONFIG_QCOM_WCNSS_PIL", "CONFIG_CFG80211", "CONFIG_MAC80211", "CONFIG_RFKILL"],
             "note": "Built-in WCNSS remoteproc and Wi-Fi with captured fixed carveout and supplies. Requires matching OEM firmware, board calibration and successful existing SCM/PAS authorization; hardware association remains unverified."},
    "poweroff": {"symbols": ["CONFIG_POWER_RESET_DIAMOND_PM8916", "CONFIG_POWER_RESET_MSM", "CONFIG_INPUT_PM8941_PWRKEY"],
                 "note": "Board-only PM8916 shutdown preparation runs before driver teardown, uses the OEM 500us settle, and verifies type=4/enable before standard PS_HOLD. Independent of SCM/EDL; failed preparation stops the power-off chain. USB charging wake policy is unchanged."},
    "modem": {"symbols": ["CONFIG_QCOM_Q6V5_MSS", "CONFIG_RPMSG_QCOM_SMD", "CONFIG_RPMSG_WWAN_CTRL", "CONFIG_QCOM_BAM_DMUX", "CONFIG_QRTR_SMD", "CONFIG_QCOM_RMTFS_MEM"],
              "note": "Kernel transport only. Requires matching firmware and remote filesystem/control/telephony userspace; no verified calls, SMS or data."},
    "edl_restart": {"symbols": ["CONFIG_POWER_RESET_MSM_EDL", "CONFIG_QCOM_SCM", "CONFIG_INPUT_PM8941_PWRKEY"],
                    "note": "Explicit edl request preserves supported BOOT0x10(1,0) and adds the captured OEM SCM IO-write fallback at TCSR0x0193d100 after shutdown, plus PM8916 warm reset. Readiness v2 identifies the supported method; hardware roundtrip remains unverified."},
    "boot_volume_keys": {"symbols": ["CONFIG_KEYBOARD_GPIO", "CONFIG_INPUT_PM8941_PWRKEY", "CONFIG_INPUT_EVDEV"],
                         "note": "Captured Volume Up TLMM107 and Volume Down PM8916 RESIN; both report physical state when opened. Early initramfs recovery still requires a bootable kernel and initramfs."},
}


def atomic(path: Path, data: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".diamond-tmp")
    temporary.write_bytes(data)
    temporary.replace(path)


def write_json(path: Path, value):
    atomic(path, (json.dumps(value, indent=2, sort_keys=True) + "\n").encode())


def file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def settings(value: str) -> dict:
    result = {}
    for line in value.splitlines():
        if line.startswith("CONFIG_") and "=" in line:
            key, setting = line.split("=", 1)
            result[key] = setting
        elif re.fullmatch(r"# CONFIG_[A-Za-z0-9_]+ is not set", line):
            result[line.split()[1]] = "n"
    return result


def validate_userspace_abi(config: dict, final_symbols: dict | None = None) -> dict:
    """Reject kernels that compile drivers but cannot support the bundled ABI."""
    arm64 = config.get("CONFIG_ARM64") == "y"
    required = (["CONFIG_COMPAT", "CONFIG_KUSER_HELPERS", "CONFIG_COMPAT_32BIT_TIME"]
                if arm64 else FEATURES["userspace_abi"]["symbols"])
    missing = [symbol for symbol in required if config.get(symbol) != "y"]
    if missing:
        raise ValueError("required ARM userspace ABI options are not built in: " + ", ".join(missing))
    result = {"required_options": {symbol: "y" for symbol in required}}
    if final_symbols is not None:
        prefix = "__arm64_" if arm64 else ""
        unavailable = final_symbols.get(prefix + "sys_ni_syscall")
        if not isinstance(unavailable, int) or unavailable <= 0:
            raise ValueError("cannot validate ARM syscall handlers without sys_ni_syscall")
        handlers = {}
        for name in ("sys_futex_time32", "sys_nanosleep_time32", "sys_clock_gettime32"):
            name = prefix + name
            address = final_symbols.get(name)
            if not isinstance(address, int) or address <= 0 or address == unavailable:
                raise ValueError("required ARM userspace syscall is missing or resolves to ENOSYS: " + name)
            handlers[name] = address
        result["linked_time32_handlers"] = handlers
    return result


def validate_framebuffer_device(config: dict, final_symbols: dict | None = None) -> dict:
    """Reject console-only kernels that cannot expose the dashboard's fb0 ABI."""
    missing = [symbol for symbol in MAINLINE_FBDEV_REQUIRED if config.get(symbol) != "y"]
    if missing:
        raise ValueError("required framebuffer userspace options are not built in: " + ", ".join(missing))
    result = {"required_options": {symbol: "y" for symbol in MAINLINE_FBDEV_REQUIRED}}
    if final_symbols is not None:
        functions = {}
        for name in FBDEV_LINK_PROOFS.values():
            address = final_symbols.get(name)
            if type(address) is not int or address <= 0:
                raise ValueError("required framebuffer device function did not survive the final link: " + name)
            functions[name] = address
        result["linked_device_functions"] = functions
    return result


def validate_usb_phy_dtb(dtb: bytes) -> dict:
    """Check the compiled byte encoding of this supported capture's PHY data."""
    expected = bytes((0x00, 0x44, 0x01, 0x62, 0x02, 0x24, 0x03, 0x13))
    matches = [(name, properties) for name, properties in parse_fdt(dtb).items()
               if b"qcom,usb-hs-phy-msm8916" in properties.get("compatible", b"").split(b"\0")]
    if len(matches) != 1:
        raise ValueError("compiled DT must contain exactly one MSM8916 USB HS PHY")
    name, properties = matches[0]
    encoded = properties.get("qcom,init-seq")
    if encoded != expected:
        actual = encoded.hex() if encoded is not None else "missing"
        raise ValueError("compiled USB PHY initialization differs from the captured eight-byte sequence: " + actual)
    return {"node": name, "property": "qcom,init-seq", "encoded_hex": encoded.hex(),
            "bytes": len(encoded), "driver_sequence": "counted; offset zero is valid",
            "writes": [{"register": 0x80 + address, "value": value}
                       for address, value in zip(encoded[::2], encoded[1::2])],
            "power_on_order": "existing placement before POR reset retained",
            "hardware_verified": False}


def validate_usb_vbus_dtb(dtb: bytes) -> dict:
    """Bind this board's controller and PHY to the observed PM8916 VBUS input."""
    nodes = parse_fdt(dtb)

    def unique(compatible):
        matches = [(path, props) for path, props in nodes.items()
                   if compatible in props.get("compatible", b"").split(b"\0")]
        if len(matches) != 1:
            raise ValueError("compiled USB VBUS DT must contain exactly one " + compatible.decode())
        return matches[0]

    def enabled(path):
        while path:
            if nodes.get(path, {}).get("status", b"okay\0") not in (b"okay\0", b"ok\0"):
                raise ValueError("compiled USB VBUS path is disabled: " + path)
            path = (path.rsplit("/", 1)[0] or "/") if path != "/" else ""

    def handle(props, name):
        raw = props.get(name, b"")
        if len(raw) != 4 or struct.unpack(">I", raw)[0] in (0, 0xffffffff):
            raise ValueError("compiled USB VBUS property must contain one valid phandle: " + name)
        return struct.unpack(">I", raw)[0]

    controller_path, controller = unique(b"qcom,ci-hdrc")
    phy_path, phy = unique(b"qcom,usb-hs-phy-msm8916")
    provider_path, provider = unique(b"qcom,pm8941-misc")
    for path in (controller_path, phy_path, provider_path):
        enabled(path)
    if controller.get("dr_mode") != b"peripheral\0":
        raise ValueError("compiled 9006W USB controller must retain peripheral mode")
    if (not phy_path.startswith(controller_path + "/")
            or handle(controller, "phys") != handle(phy, "phandle")):
        raise ValueError("compiled USB controller must reference its MSM8916 ULPI PHY")
    pmic = nodes.get(provider_path.rsplit("/", 1)[0], {})
    if (provider.get("reg") != struct.pack(">I", 0x1300)
            or provider.get("interrupt-names") != b"usb_vbus\0"
            or b"qcom,pm8916" not in pmic.get("compatible", b"").split(b"\0")
            or pmic.get("reg") != struct.pack(">II", 0, 0)):
        raise ValueError("compiled USB VBUS extcon must be the observed PM8916 USB input at 0x1300")
    expected = handle(provider, "phandle")
    # Do not accept a different or unresolved supplier merely because both
    # consumers contain the same integer. The provider above is independently
    # matched to the enabled PM8916 USB input observed in the captured logs.
    for path, props in ((controller_path, controller), (phy_path, phy)):
        if handle(props, "extcon") != expected:
            raise ValueError("compiled USB controller and PHY must use the same PM8916 VBUS extcon: " + path)
    return {"controller_node": controller_path, "phy_node": phy_path,
            "provider_node": provider_path, "provider_compatible": "qcom,pm8941-misc",
            "provider_reg": 0x1300, "extcon_phandle": expected,
            "controller_and_phy_share_vbus": True, "provider_enabled": True,
            "controller_mode": "peripheral", "hardware_enumeration_verified": False}


def validate_console_dtb(dtb: bytes) -> dict:
    """Reject an inherited UART stdout selection before publishing this board."""
    nodes = parse_fdt(dtb)
    chosen = nodes.get("/chosen")
    if chosen is None:
        raise ValueError("compiled DT must retain /chosen for bootloader fixups")
    if any(name in chosen for name in ("stdout-path", "linux,stdout-path")):
        raise ValueError("compiled DT must not select an unverified UART stdout console")
    if "serial0" in nodes.get("/aliases", {}):
        raise ValueError("compiled DT must not restore the serial0 debug-console alias")
    path = "/soc@0/serial@78b0000"
    uart = nodes.get(path, {})
    if (b"qcom,msm-uartdm" not in uart.get("compatible", b"").split(b"\0")
            or uart.get("status") != b"disabled\0"):
        raise ValueError("compiled DT must leave the unverified MSM8916 UART2 disabled")
    return {"chosen_retained": True, "stdout_path": None, "serial0_alias": None,
            "uart2_node": path, "uart2_status": "disabled",
            "kernel_console": "tty0", "printk_ring_retained": True,
            "framebuffer_console": False, "initial_frame": "Microsoft",
            "usb_shell_independent": True, "physical_boot_verified": False}


def bootlog_header(profile: dict, page_size: int) -> str:
    profile = validate_profile(profile)
    if page_size not in (2048, 4096, 8192, 16384):
        raise ValueError("unsupported captured BOOT page size for persistent console")
    values = {
        "PARTNO": profile["partition_number"],
        "START_SECTOR": profile["partition_start_sector"],
        "PART_SECTORS": profile["partition_num_sectors"],
        "DISK_SECTORS": profile["disk_num_sectors"],
        "TAIL_OFFSET": profile["tail_offset_bytes"],
        "TAIL_SIZE": profile["tail_size_bytes"],
        "ZONE_SIGNATURE": profile["zone_signature"],
        "BOOT_PAGE_SIZE": page_size,
    }
    lines = ["/* SPDX-License-Identifier: GPL-2.0-only */",
             "/* Generated from the validated original capture; no runtime address/path parameters. */",
             "#ifndef DIAMOND_BOOTLOG_PROFILE_H", "#define DIAMOND_BOOTLOG_PROFILE_H",
             '#define DIAMOND_BOOTLOG_PARTUUID "' + profile["partition_uuid"] + '"']
    lines.extend(f"#define DIAMOND_BOOTLOG_{name} {value}ULL" for name, value in values.items())
    return "\n".join(lines + ["#endif", ""])


def install_source(source: Path, header: str, captured_dtsi: str, bootlog: str, *, preflight_only=False, arch="arm") -> list[dict]:
    """Update only absent, identical, or previously managed overlay content.

    All destinations are checked before any write. Managed Kconfig/Makefile
    additions preserve surrounding content; differing unowned board sources
    are never replaced. The receipt is written last.
    """
    receipt_path = source / ".diamond-pixi7-managed.json"
    previous = {}
    if receipt_path.exists() or receipt_path.is_symlink():
        if receipt_path.is_symlink() or not receipt_path.is_file() or receipt_path.stat().st_size > 2 * 1024 * 1024:
            raise ValueError("invalid managed overlay receipt")
        receipt = json.loads(receipt_path.read_text())
        if not isinstance(receipt, dict) or receipt.get("schema") != "diamond.pixi7-source-overlay.v1" or not isinstance(receipt.get("files"), dict):
            raise ValueError("invalid managed overlay receipt schema")
        previous = receipt["files"]

    def read_existing(relative):
        path = source / relative
        for parent in path.parents:
            if parent == source:
                break
            if parent.is_symlink():
                raise ValueError(f"overlay destination traverses a symlink: {relative}")
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise ValueError(f"overlay destination is not a regular file: {relative}")
        if path.exists() and path.stat().st_size > 8 * 1024 * 1024:
            raise ValueError(f"overlay destination exceeds its size bound: {relative}")
        return path.read_bytes() if path.exists() else None

    files = {
        "arch/arm/boot/dts/qcom/qcom-msm8916-alcatel-pixi7.dts": (HERE / "qcom-msm8916-alcatel-pixi7.dts").read_bytes(),
        "arch/arm64/boot/dts/qcom/msm8916-alcatel-pixi7.dts": (HERE / "msm8916-alcatel-pixi7.dts").read_bytes(),
        "arch/arm64/boot/dts/qcom/msm8916-alcatel-pixi7-captured.dtsi": captured_dtsi.encode(),
        "drivers/gpu/drm/panel/panel-diamond-hx8279a.c": (HERE / "panel-diamond-hx8279a.c").read_bytes(),
        "drivers/gpu/drm/panel/panel-diamond-hx8279a-data.h": header.encode(),
        "fs/pstore/diamond-bootlog.c": (HERE / "diamond-bootlog.c").read_bytes(),
        "fs/pstore/diamond-bootlog-validate.h": (HERE / "diamond-bootlog-validate.h").read_bytes(),
        "fs/pstore/diamond-bootlog-profile.h": bootlog.encode(),
        "drivers/power/supply/pm8916-diamond-monitor.c": (HERE / "pm8916-diamond-monitor.c").read_bytes(),
        "drivers/power/supply/pm8916-charge-policy.h": (HERE / "pm8916-charge-policy.h").read_bytes(),
        "include/linux/power/diamond-pixi7-charger.h": (HERE / "diamond-pixi7-charger.h").read_bytes(),
        "drivers/power/reset/pm8916-diamond-poweroff.c": (HERE / "pm8916-diamond-poweroff.c").read_bytes(),
        "drivers/power/reset/pm8916-poweroff-sequence.h": (HERE / "pm8916-poweroff-sequence.h").read_bytes(),
        "drivers/firmware/qcom/msm8916-edl-policy.h": (HERE / "msm8916-edl-policy.h").read_bytes(),
        "drivers/gpu/drm/msm/diamond-pixi7-splash.c": (HERE / "diamond-pixi7-splash.c").read_bytes(),
        "drivers/gpu/drm/msm/diamond-pixi7-splash.h": (HERE / "diamond-pixi7-splash.h").read_bytes(),
        "drivers/gpu/drm/msm/diamond-pixi7-splash-pixels.h": (HERE / "diamond-pixi7-splash-pixels.h").read_bytes(),
        "drivers/gpu/drm/msm/diamond-pixi7-splash-data.h": splash_header().encode(),
    }
    before = {}
    new_receipt = {}
    for relative, payload in files.items():
        old = read_existing(relative)
        before[relative] = old
        record = previous.get(relative, {})
        if not isinstance(record, dict):
            raise ValueError(f"invalid managed overlay record: {relative}")
        if old is not None and old != payload and record.get("sha256") != sha(old):
            raise ValueError(f"kernel overlay differs from its last managed content; preserved user file: {relative}")
        new_receipt[relative] = {"sha256": sha(payload), "kind": "overlay"}
    additions = {
        "drivers/gpu/drm/panel/Kconfig": PANEL_KCONFIG,
        "drivers/gpu/drm/msm/Kconfig": SPLASH_KCONFIG,
        "drivers/gpu/drm/msm/Makefile": "\n# Diamond 9006W initial display frame\nmsm-$(CONFIG_DRM_DIAMOND_PIXI7_SPLASH) += diamond-pixi7-splash.o\n",
        "drivers/gpu/drm/panel/Makefile": "\n# Diamond 9006W panel\nobj-$(CONFIG_DRM_PANEL_DIAMOND_HX8279A) += panel-diamond-hx8279a.o\n",
        "arch/arm/boot/dts/qcom/Makefile": "\n# Diamond 9006W ARM32 board\ndtb-$(CONFIG_ARCH_QCOM) += qcom-msm8916-alcatel-pixi7.dtb\n",
        "fs/pstore/Kconfig": BOOTLOG_KCONFIG,
        "fs/pstore/Makefile": "\n# Diamond 9006W persistent console\nobj-$(CONFIG_DIAMOND_BOOTLOG) += diamond-bootlog.o\n",
        "drivers/power/supply/Kconfig": POWER_KCONFIG,
        "drivers/power/supply/Makefile": "\n# Diamond 9006W captured-cell charging and telemetry\nobj-$(CONFIG_BATTERY_DIAMOND_PM8916_MONITOR) += pm8916-diamond-monitor.o\n",
        "drivers/power/reset/Kconfig": POWEROFF_KCONFIG,
        "drivers/power/reset/Makefile": "\n# Diamond 9006W verified PM8916 shutdown\nobj-$(CONFIG_POWER_RESET_DIAMOND_PM8916) += pm8916-diamond-poweroff.o\n",
    }
    if arch == "arm64":
        additions["arch/arm64/boot/dts/qcom/Makefile"] = (
            "\n# Diamond 9006W ARM64 board\ndtb-$(CONFIG_ARCH_QCOM) += msm8916-alcatel-pixi7.dtb\n")
    for relative, addition in additions.items():
        old_bytes = read_existing(relative)
        if old_bytes is None:
            raise ValueError(f"kernel source is missing {relative}")
        before[relative] = old_bytes
        old = old_bytes.decode()
        if old.count(addition) > 1:
            raise ValueError(f"duplicate Diamond integration in {relative}")
        if addition in old:
            updated = old
        else:
            conflicting = ("CONFIG_DRM_PANEL_DIAMOND_HX8279A" in old or "qcom-msm8916-alcatel-pixi7.dtb" in old
                           or "config DRM_PANEL_DIAMOND_HX8279A" in old
                           or "config DRM_DIAMOND_PIXI7_SPLASH" in old
                           or "CONFIG_DIAMOND_BOOTLOG" in old or "config DIAMOND_BOOTLOG" in old
                           or "BATTERY_DIAMOND_PM8916_MONITOR" in old
                           or "POWER_RESET_DIAMOND_PM8916" in old)
            record = previous.get(relative, {})
            if not isinstance(record, dict):
                raise ValueError(f"invalid managed integration record: {relative}")
            old_addition = record.get("addition")
            if conflicting:
                if (not isinstance(old_addition, str) or not old_addition or not old.endswith(old_addition)
                        or record.get("sha256") != sha(old_bytes)):
                    raise ValueError(f"conflicting Diamond integration was preserved in {relative}")
                updated = old[:-len(old_addition)] + addition
            else:
                updated = old + addition
        files[relative] = updated.encode()
        new_receipt[relative] = {"sha256": sha(files[relative]), "kind": "addition", "addition": addition}
    records = [{"path": name, "sha256": sha(data)} for name, data in sorted(files.items())]
    if preflight_only:
        return records
    # Catch an external edit between our preflight and publication as well.
    for relative, old in before.items():
        if read_existing(relative) != old:
            raise ValueError(f"kernel source changed during overlay preparation: {relative}")
    for relative, payload in files.items():
        if before[relative] != payload:
            atomic(source / relative, payload)
    receipt = {"schema": "diamond.pixi7-source-overlay.v1", "files": new_receipt}
    payload = (json.dumps(receipt, indent=2, sort_keys=True) + "\n").encode()
    if not receipt_path.exists() or receipt_path.read_bytes() != payload:
        atomic(receipt_path, payload)
    return records


def install_kernel_patch(source: Path, filename: str, description: str, *, preflight_only=False) -> dict | None:
    patch = HERE / filename
    command = ["git", "-C", str(source), "apply"]
    reversed_check = subprocess.run(command + ["--reverse", "--check", str(patch)],
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if reversed_check.returncode:
        check = subprocess.run(command + ["--check", str(patch)], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if check.returncode:
            # Upgrade only explicitly recognized previous implementations.
            # A migration must produce the complete canonical patch in an
            # isolated copy before any existing checkout is modified.
            migration_name = {
                "edl.patch": "edl-v1-to-v2.patch",
                "drm-arm32-dma-domain.patch": "drm-arm32-dma-domain-r22.3-to-r22.3.1.patch",
                "kxtj9-iio.patch": "kxtj9-iio-v1-to-v2.patch",
                "drm-takeover-backlight.patch": "drm-takeover-backlight-r22.3.1-to-r22.3.2.patch",
            }.get(filename)
            if migration_name is not None:
                migration = HERE / migration_name
                migrated = subprocess.run(command + ["--check", str(migration)],
                                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                if not migrated.returncode:
                    paths = re.findall(r"^\+\+\+ b/(.+)$", patch.read_text(), re.M)
                    before = {path: (source / path).read_bytes() for path in paths}
                    # Check the complete canonical result in an isolated copy
                    # before touching an existing source checkout.
                    with tempfile.TemporaryDirectory(prefix="diamond-patch-migration-") as tmp:
                        preview = Path(tmp)
                        for path, data in before.items():
                            destination = preview / path
                            destination.parent.mkdir(parents=True, exist_ok=True)
                            destination.write_bytes(data)
                        preview_cmd = ["git", "-C", str(preview), "apply"]
                        staged = subprocess.run(preview_cmd + [str(migration)],
                                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                        verified = subprocess.run(preview_cmd + ["--reverse", "--check", str(patch)],
                                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                        if staged.returncode or verified.returncode:
                            raise ValueError(description + " migration cannot produce the canonical patch; existing source preserved")
                    if preflight_only:
                        return None
                    if any((source / path).read_bytes() != data for path, data in before.items()):
                        raise ValueError(description + " source changed during migration preflight; preserved")
                    subprocess.run(command + [str(migration)], check=True)
                    verified = subprocess.run(command + ["--reverse", "--check", str(patch)],
                                              stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                    if verified.returncode:
                        raise ValueError(description + " migration did not produce the canonical patch")
                    return {"path": "mainline/" + filename, "sha256": file_hash(patch),
                            "files": [{"path": path, "sha256": file_hash(source / path)} for path in paths]}
            raise ValueError(description + " source patch does not match this moving kernel revision; existing source preserved: " + check.stderr.decode(errors="replace"))
        if preflight_only:
            return None
        subprocess.run(command + [str(patch)], check=True)
    if preflight_only:
        return None
    paths = re.findall(r"^\+\+\+ b/(.+)$", patch.read_text(), re.M)
    return {"path": "mainline/" + filename, "sha256": file_hash(patch),
            "files": [{"path": path, "sha256": file_hash(source / path)} for path in paths]}


def install_edl_patch(source: Path) -> dict:
    return install_kernel_patch(source, "edl.patch", "EDL")


def elf_arm(path: Path, arch="arm"):
    with path.open("rb") as stream:
        header = stream.read(20)
    bits, machine = (2, 183) if arch == "arm64" else (1, 40)
    if len(header) < 20 or header[:6] != b"\x7fELF" + bytes((bits, 1)) or struct.unpack_from("<H", header, 18)[0] != machine:
        raise ValueError(f"not a little-endian {arch} ELF: {path}")


def symbols(prefix: str, path: Path, *, include_nontext=False) -> dict[str, int]:
    output = subprocess.check_output([prefix + "nm", "--defined-only", str(path)], text=True)
    result = {}
    for line in output.splitlines():
        fields = line.split()
        if len(fields) == 3 and (include_nontext or fields[1] in ("T", "t")):
            result[fields[2]] = int(fields[0], 16)
    return result


def kernel_memory_span(defined_symbols: dict, metadata: dict) -> dict:
    """Bound the linked Image+BSS against the captured ARM32 load addresses.

    This deliberately does not certify the bootloader's relocation behavior
    or the zImage decompressor's additional workspace. The final packager
    must also check the actual new ramdisk's complete physical interval.
    """
    text_address = defined_symbols.get("_text")
    end_address = defined_symbols.get("_end")
    physical_start = metadata.get("kernel_address")
    ramdisk_address = metadata.get("ramdisk_address")
    for name, value in (("_text", text_address), ("_end", end_address),
                        ("kernel_address", physical_start), ("ramdisk_address", ramdisk_address)):
        if type(value) is not int or not 0 < value <= 0xffffffff:
            raise ValueError(f"missing or invalid bounded ARM32 address: {name}")
    memory_size = end_address - text_address
    if not 0 < memory_size <= 256 * 1024 * 1024:
        raise ValueError("linked ARM32 kernel Image+BSS span is empty, reversed or exceeds 256 MiB")
    physical_end = physical_start + memory_size
    if physical_end > 0x100000000:
        raise ValueError("linked kernel Image+BSS wraps the ARM32 physical address space")
    if physical_start <= ramdisk_address < physical_end:
        raise ValueError("linked kernel Image+BSS overlaps the captured ramdisk start")
    return {"text_symbol": text_address, "end_symbol": end_address,
            "memory_size_bytes": memory_size, "physical_start": physical_start,
            "physical_end": physical_end, "ramdisk_address": ramdisk_address,
            "source": "vmlinux-symbols"}


def board_config(arch):
    text = (HERE / "pixi7.config").read_text()
    if arch == "arm":
        return text
    # Reuse the reviewed peripheral set. AArch64 uses the native MSM8916 DTS
    # and PSCI instead of the downstream ARMv7 CPU bring-up mechanism.
    arm_only = {"KERNEL_GZIP", "ARCH_MULTIPLATFORM", "ARCH_MULTI_V7", "USE_OF",
                "AEABI", "ARM_THUMB", "HIGHMEM", "VFP", "NEON", "ARM_QCOM_SPM_CPUIDLE",
                "RTC_HCTOSYS_TIME32_LIMIT"}
    common = [line for line in text.splitlines() if line.split("=")[0].removeprefix("CONFIG_") not in arm_only]
    return "\n".join(common).replace("upstream ARM32 profile", "upstream ARM64 profile") + "\n" + (
        HERE / "pixi7-arm64.config").read_text()


def compile_kernel(args):
    arm64 = getattr(args, "architecture", 32) == 64
    arch = "arm64" if arm64 else "arm"
    image_name = "Image" if arm64 else "zImage"
    dt_target = "qcom/msm8916-alcatel-pixi7.dtb" if arm64 else "qcom/qcom-msm8916-alcatel-pixi7.dtb"
    source = args.source.resolve(strict=True)
    output = args.output_dir.resolve()
    from device_profile import DEFAULT, binding, load_device
    device_path = getattr(args, "device", None)
    capture_path = getattr(args, "capture", None)
    if device_path is not None and capture_path is not None:
        raise ValueError("choose --device for portable model facts or --capture for a strict per-unit build")
    if device_path is None and capture_path is None:
        device_path = DEFAULT
    stock_path = args.stock_boot.resolve(strict=True) if getattr(args, "stock_boot", None) else None
    if device_path is not None and stock_path is not None:
        raise ValueError("--device builds use declarative boot facts; do not combine them with --stock-boot")
    if output == source or output.is_relative_to(source) or source.is_relative_to(output):
        raise ValueError("kernel products and kernel checkout must be separate directories")
    if stock_path is not None and (stock_path.is_relative_to(output) or stock_path.stat().st_size > 64 * 1024 * 1024):
        raise ValueError("stock boot must be a bounded input outside the kernel output directory")
    if args.jobs < 1 or args.jobs > 128:
        raise ValueError("--jobs must be between 1 and 128")
    commit = subprocess.check_output(["git", "-C", str(source), "rev-parse", "HEAD"], text=True).strip()
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("could not record the resolved kernel source revision")
    makefile = (source / "Makefile").read_text()
    major = int(re.search(r"^VERSION = (\d+)$", makefile, re.M).group(1))
    minor = int(re.search(r"^PATCHLEVEL = (\d+)$", makefile, re.M).group(1))
    if (major, minor) < (6, 12):
        raise ValueError("mainline profile requires Linux 6.12 or later; legacy kernels are not accepted")
    compiler = locate_compiler(args.cross_compile + "gcc", os.environ)
    if not compiler:
        raise ValueError(f"{arch} cross compiler not found: " + args.cross_compile + "gcc")
    located_compiler = Path(compiler).absolute()
    prefix = str(located_compiler)[:-3]
    compiler = located_compiler.resolve()
    target = subprocess.check_output([str(compiler), "-dumpmachine"], text=True).strip()
    if not target.startswith("aarch64-" if arm64 else "arm"):
        raise ValueError(f"cross compiler must target {arch}")
    if device_path is not None:
        from captured import generate_from_profile
        device_path = Path(device_path).resolve(strict=True)
        if device_path.is_relative_to(output):
            raise ValueError("device.json must be outside the kernel output directory")
        model = load_device(device_path)
        header, captured_dtsi, capture_report, metadata, entries = generate_from_profile(device_path, args.panel)
        input_binding = binding(device_path)
        stock_sha = model["provenance"]["stock_boot_sha256"]
        bootlog_profile = None
        generated_bootlog = ('/* No unit GPT identity is present in a portable model build. */\n'
                             '#error "DIAMOND_BOOTLOG requires an explicit validated per-unit capture"\n')
    else:
        capture = load_capture(capture_path)
        stock_path = stock_path or Path(capture_path).resolve().parent / capture["boot"]["filename"]
        if stock_path.is_relative_to(output) or stock_path.stat().st_size > 64 * 1024 * 1024:
            raise ValueError("stock boot must be a bounded input outside the kernel output directory")
        stock = stock_path.read_bytes()
        stock_sha = sha(stock)
        if stock_sha != capture["boot"]["sha256"]:
            raise ValueError("persistent console capture does not match the selected stock boot")
        input_binding = binding(capture_path)
        bootlog_profile = profile_for_capture(capture_path)
        header, captured_dtsi, capture_report, metadata, entries = generate(stock, args.panel)
        generated_bootlog = bootlog_header(bootlog_profile, metadata["page_size"])
    output.mkdir(parents=True, exist_ok=True)
    # An old successful manifest must not survive a failed rebuild.
    (output / "manifest.json").unlink(missing_ok=True)
    # Preflight every overlay before applying even a separate source patch.
    install_source(source, header, captured_dtsi, generated_bootlog, preflight_only=True, arch=arch)
    patch_inputs = (("edl.patch", "EDL"), ("pm8941-initial-key-state.patch", "already-held 9006W Volume Down"),
                    ("pixi7-deferred-smp.patch", "9006W SCM-ready secondary CPU startup"),
                    ("usb-phy-init-seq.patch", "USB PHY initialization"),
                    ("vadc-vbat-processed.patch", "calibrated PM8916 battery voltage"),
                    ("vadc-batt-therm-processed.patch", "captured PM8916 thermistor voltage"),
                    ("usb-pixi7-current-budget.patch", "9006W gadget current budget notifications"),
                    ("usb-pixi7-powered-budget.patch", "9006W powered USB gadget and unbind budgets"),
                    ("wcnss-regulator-selection.patch", "WCNSS Pronto power-domain regulator selection"),
                    ("wcnss-nv-trace.patch", "WCNSS control and WLAN NV metadata diagnostics"),
                    ("wcnss-legacy-nv-header.patch", "optional 9006W legacy WCNSS control NV framing"),
                    ("wcnss-oem-calibration.patch", "9006W OEM calibration exchange"),
                    ("wcnss-boot-votes.patch", "bounded 9006W WCNSS startup vote experiment"),
                    ("wcnss-iris-autodetect.patch", "9006W IRIS identity and oscillator setup"),
                    ("kxtj9-iio.patch", "captured Kionix alternative accelerometer"),
                    ("pstore-init-early.patch", "board-gated early pstore filesystem"),
                    ("drm-arm32-dma-domain.patch", "ARM32 display and GPU IOMMU ownership"),
                    ("drm-initial-splash.patch", "Microsoft initial scanout without framebuffer text console"),
                    ("drm-takeover-backlight.patch", "9006W backlight guard before MDSS reset and child DMA setup"))
    if arm64:
        patch_inputs = [item for item in patch_inputs if item[0] != "pixi7-deferred-smp.patch"]
    for filename, description in patch_inputs:
        install_kernel_patch(source, filename, description, preflight_only=True)
    patches = [install_kernel_patch(source, filename, description) for filename, description in patch_inputs]
    installed = install_source(source, header, captured_dtsi, generated_bootlog, arch=arch)
    installed.extend(install_hyperram(source))
    # Multiple independent board patches can touch different hunks of one
    # upstream file (for example the VBAT and thermistor VADC channels). Record
    # the final source compiled below, never an intermediate patch state.
    for record in patches:
        for item in record["files"]:
            item["sha256"] = file_hash(source / item["path"])
    atomic(output / "generated" / "panel-diamond-hx8279a-data.h", header.encode())
    atomic(output / "generated" / "msm8916-alcatel-pixi7-captured.dtsi", captured_dtsi.encode())
    atomic(output / "generated" / "diamond-bootlog-profile.h", generated_bootlog.encode())
    config_text = board_config(arch)
    if bootlog_profile is None:
        # PSTORE_ZONE is a hidden Kconfig symbol selected by the per-unit backend.
        # The portable profile has no such backend; retain the generic pstore frontend.
        for symbol in ("DIAMOND_BOOTLOG", "PSTORE_ZONE"):
            config_text = re.sub(rf"^CONFIG_{symbol}=y$", f"# CONFIG_{symbol} is not set", config_text, flags=re.M)
    effective_config = output / "generated/pixi7-build.config"
    atomic(effective_config, config_text.encode())
    requested = settings(config_text)
    environment = dict(os.environ, LC_ALL="C", KBUILD_BUILD_USER="diamond", KBUILD_BUILD_HOST="builder",
                       KBUILD_BUILD_VERSION="1", KCONFIG_ALLCONFIG=str(effective_config))
    environment.pop("KCONFIG_CONFIG", None)
    compiler_options, environment, cache_note = kernel_cache(arch, str(located_compiler), environment)
    print(f"[diamond-kernel-cache] {cache_note}", file=sys.stderr, flush=True)
    make = ["make", "-C", str(source), f"O={output}", f"ARCH={arch}", f"CROSS_COMPILE={prefix}", *compiler_options]
    log_path = output / "build.log"
    with log_path.open("wb") as log:
        def stage(name, targets):
            print(f"[mainline-kernel] {name}; log: {log_path}", file=sys.stderr, flush=True)
            result = subprocess.run(make + targets, env=environment, stdout=log, stderr=subprocess.STDOUT)
            log.flush()
            if result.returncode:
                with log_path.open("rb") as errors:
                    errors.seek(max(0, log_path.stat().st_size - 12000))
                    print(errors.read().decode(errors="replace"), file=sys.stderr)
                raise ValueError(f"{name} failed with status {result.returncode}; see {log_path}")
        fingerprint = sha((json.dumps([installed, patches], sort_keys=True) + commit + config_text).encode())
        fingerprint_path = output / "configuration-input.sha256"
        if (not (output / ".config").exists() or not fingerprint_path.exists()
                or fingerprint_path.read_text().strip() != fingerprint):
            stage(f"resolve explicit upstream {arch} profile", ["allnoconfig"])
        else:
            stage("refresh upstream configuration", ["olddefconfig"])
        actual = settings((output / ".config").read_text())
        mismatch = {key: {"requested": value, "actual": actual.get(key, "n")}
                    for key, value in requested.items() if actual.get(key, "n") != value}
        if mismatch:
            write_json(output / "config-mismatch.json", mismatch)
            raise ValueError("required upstream options did not resolve: " + json.dumps(mismatch, sort_keys=True))
        (output / "config-mismatch.json").unlink(missing_ok=True)
        validate_userspace_abi(actual)
        validate_framebuffer_device(actual)
        validate_mainline_runtime(actual)
        gpu_configuration = validate_gpu_config(actual)
        atomic(fingerprint_path, (fingerprint + "\n").encode())
        stage("compile upstream kernel, 9006W DT and modules", [f"-j{args.jobs}", image_name, dt_target, "modules"])
    image = output / "arch" / arch / "boot" / image_name
    if kernel_architecture(image.read_bytes()) != arch:
        raise ValueError(f"compiled kernel is not a {arch} {image_name}")
    if extract_kernel_config(image.read_bytes()) != (output / ".config").read_text():
        raise ValueError("compiled IKCONFIG differs from the resolved upstream configuration")
    dtb_path = image.parent / "dts" / dt_target
    dtb = dtb_path.read_bytes()
    usb_phy = validate_usb_phy_dtb(dtb)
    usb_vbus = validate_usb_vbus_dtb(dtb)
    console_policy = validate_console_dtb(dtb)
    panel_power = validate_panel_power_dtb(dtb)
    hardware_wiring = validate_hardware_dtb(dtb, parse_fdt)
    hardware_wiring["camera_control"] = validate_unbound_camera_dtb(dtb, parse_fdt)
    hardware_wiring["gpu"] = validate_gpu_dtb(dtb, parse_fdt)
    hardware_wiring["touch"] = validate_touch_dtb(dtb, parse_fdt)
    hardware_wiring["display_handoff"] = validate_display_handoff_dtb(dtb, parse_fdt)
    hardware_wiring["radio_memory"] = validate_radio_memory_dtb(dtb, parse_fdt)
    boot_recovery = validate_boot_recovery_dtb(dtb, parse_fdt)
    dt_image = qcdt_image(dtb, metadata["page_size"], entries)
    atomic(output / image_name, image.read_bytes())
    atomic(output / "dt.img", dt_image)
    atomic(output / "kernel.config", (output / ".config").read_bytes())
    atomic(output / "board.dtb", dtb)
    elf_arm(output / "vmlinux", arch)
    final_symbols = symbols(prefix, output / "vmlinux", include_nontext=True)
    userspace_abi = validate_userspace_abi(actual, final_symbols)
    framebuffer_device = validate_framebuffer_device(actual, final_symbols)
    kernel_memory = (pixi7_arm64_layout(metadata, image.read_bytes())[1] if arm64
                     else kernel_memory_span(final_symbols, metadata))
    for name in ("qcom_scm_msm8916_edl", "qcom_scm_msm8916_edl_available", "qcom_scm_msm8916_edl_method",
                 "msm_edl_prepare", "pm8941_pwrkey_open"):
        if name not in final_symbols:
            raise ValueError("explicit EDL implementation did not survive the final link: " + name)

    def product(relative):
        path = output / relative
        return {"path": relative, "sha256": file_hash(path), "bytes": path.stat().st_size}

    compiled = []
    for name, config, relative in DRIVERS:
        if config == "CONFIG_DIAMOND_BOOTLOG" and bootlog_profile is None:
            if actual.get(config, "n") != "n":
                raise ValueError("portable model build unexpectedly enabled an unbound eMMC writer")
            continue
        path = output / relative
        if actual.get(config) != "y" or not path.is_file():
            raise ValueError(f"required driver was not built in: {name}: {config}, {relative}")
        elf_arm(path, arch)
        object_symbols = symbols(prefix, path)
        all_linked = set(object_symbols) & set(final_symbols)
        linked = sorted(value for value in all_linked if not value.startswith(("__", "$")))
        if not linked:
            raise ValueError(f"driver object has no function surviving the final link: {name}")
        proof = FBDEV_LINK_PROOFS.get(relative) or CAMERA_LINK_PROOFS.get(relative)
        if proof is not None and proof not in all_linked:
            kind = "framebuffer" if relative in FBDEV_LINK_PROOFS else "camera/host"
            raise ValueError(f"{kind} object lacks its required final-link function: {relative}: {proof}")
        if proof is None:
            proof = next((value for value in linked if value.endswith(("_probe", "_init"))), linked[0])
        compiled.append({"name": name, "config_symbol": config, "config_value": "y", "status": "compiled",
                         "object": product(relative), "linked_symbol": proof,
                         "linked_address": final_symbols[proof]})
    release = (output / "include/config/kernel.release").read_text().strip()
    modules = output / "modules"
    if modules.exists():
        shutil.rmtree(modules)
    module_files = []
    order = output / "modules.order"
    if order.exists():
        for name in order.read_text().splitlines():
            path = output / name
            if not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(output):
                raise ValueError("unexpected built module path")
            relative = Path("lib/modules") / release / "kernel" / name
            atomic(modules / relative, path.read_bytes())
            module_files.append({"path": relative.as_posix(), "sha256": file_hash(modules / relative)})
    config_report = {
        "profile": "msm8916-mainline", "required": {key: value for key, value in requested.items() if value in ("y", "m")},
        "requested_options": requested, "all_requested_options_resolved": True,
        "features": {**FEATURES,
                     "userspace_abi": {**FEATURES["userspace_abi"], "symbols": list(userspace_abi["required_options"])},
                     "persistent_console": FEATURES["persistent_console"] if bootlog_profile is not None else {
            "symbols": [], "enabled": False, "reason": "portable model has no per-unit GPT/partition identity"}},
        "userspace_abi": userspace_abi,
        "framebuffer_device": framebuffer_device,
        "gpu_configuration": gpu_configuration,
        "console_policy": console_policy,
        "telephony": {"kernel_transport_compiled": True, "firmware_included_by_kernel_build": False,
                      "userspace_included_by_kernel_build": False, "calls_sms_data_verified": False},
        "legacy_vendor_config_used": False,
    }
    capture_report.update({"compiled_dtb_sha256": sha(dtb), "compiled_dtb_bytes": len(dtb),
                           "compiled_qcdt_sha256": sha(dt_image), "selection_ids_match_stock": True,
                           "old_vendor_dt_reused": False, "usb_phy": usb_phy,
                           "usb_vbus": usb_vbus,
                           "console_policy": console_policy, "panel_power_gpio_validation": panel_power,
                           "hardware_wiring_validation": hardware_wiring,
                           "boot_recovery_validation": boot_recovery})
    write_json(output / "config-report.json", config_report)
    write_json(output / "dt-report.json", capture_report)
    bootlog_report = {
        **bootlog_profile, "enabled": True, "compiled": True,
        "backend": "diamond_bootlog", "activation_requires": "diamond.bootlog_id",
        "hardware_verified": False, "panic_safe": False,
        "initcall": "fs_initcall_sync worker; pstore filesystem at fs_initcall when CONFIG_DIAMOND_BOOTLOG=y",
        "attach_attempts": 120, "retry_seconds": 1,
        "early_log_limit": "Only after eMMC and worker scheduling are available; printk console replay cannot recover messages already overwritten in RAM.",
    } if bootlog_profile is not None else {
        "enabled": False, "compiled": False, "reason": "portable-model-without-unit-binding",
        "policy": "No persistent BOOT-tail writes; RAM/USB diagnostics remain available. Use explicit --capture only when per-unit logging is required.",
    }
    write_json(output / "emmc-bootlog.json", bootlog_report)
    source_url = subprocess.check_output(["git", "-C", str(source), "config", "--get", "remote.origin.url"], text=True).strip()
    tracked_diff = subprocess.check_output(["git", "-C", str(source), "diff", "--binary", "HEAD"])
    report = {
        "schema": "diamond.alcatel9006w.kernel-build.v1", "profile": "msm8916-mainline", "arch": arch,
        "kernel_release": release, "source": {"commit": commit, "url": source_url,
                                              "policy": "moving upstream branch resolved by the shared J36 pipeline",
                                              "board_source_files": installed, "patches": patches,
                                              "tracked_diff_sha256": sha(tracked_diff)},
        "kernel": product(image_name), "dt_image": product("dt.img"), "config": product("kernel.config"),
        "vmlinux": product("vmlinux"), "config_report": product("config-report.json"), "dt_report": product("dt-report.json"),
        "modules": {"path": "modules", "files": module_files} if module_files else None,
        **input_binding, "stock_boot_sha256": stock_sha, "compiled_drivers": compiled,
        "kernel_memory": kernel_memory,
        "emmc_bootlog": bootlog_report,
        "emmc_bootlog_report": product("emmc-bootlog.json"),
        "toolchain": {"compiler_version": subprocess.check_output([str(compiler), "--version"], text=True).splitlines()[0],
                      "target": target, "gcc_sha256": file_hash(compiler)},
        "hardware_validation": ("Experimental ARM64 profile. Firmware AArch64 entry and PSCI are unverified. "
                                if arm64 else "") + "Hardware boot, display, input, modem and charging are unverified.",
    }
    write_json(output / "manifest.json", report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--architecture", type=int, choices=(32, 64), default=32)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--cross-compile", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--stock-boot", type=Path, help="Legacy capture input only")
    parser.add_argument("--capture", type=Path, help="Strict legacy per-unit capture (optional)")
    parser.add_argument("--device", type=Path, help="Portable model database; defaults to the bundled device.json")
    parser.add_argument("--jobs", type=int, default=int(os.environ.get("DIAMOND_JOBS") or min(128, os.cpu_count() or 1)))
    parser.add_argument("--panel", choices=("preferred", "hx8279a", "txd-boe"), default="preferred")
    args = parser.parse_args()
    try:
        report = compile_kernel(args)
    except (OSError, ValueError, KeyError, AttributeError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"mainline kernel build failed: {error}\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
