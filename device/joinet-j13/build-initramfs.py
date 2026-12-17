#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Pack the static J13 ARMv7 runtime for a board-matched Actions kernel."""
from __future__ import annotations

import argparse
import gzip
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import stat
import sys

HERE = Path(__file__).resolve().parent
PIXI = HERE.parent / "alcatel-9006w"
sys.path[:0] = [str(HERE), str(PIXI), str(HERE.parent / "common")]
from package import apps_data_blocks
import card_runtime
import graphics
import usb_hid
from safe_output import check_output_paths, write_atomic


def shared(name: str):
    spec = importlib.util.spec_from_file_location(name, PIXI / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cpio = shared("build-initramfs")
ui = shared("build-diamond-ui")
busybox = shared("prepare-busybox")
APPLETS = ("sh", "mount", "mkdir", "mdev", "sleep", "cat", "grep", "insmod", "tar")
BOARD = json.loads((HERE / "device.json").read_text())


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def regular(path: Path, limit: int) -> bytes:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= limit:
        raise ValueError(f"expected a bounded regular file at {path}")
    return path.read_bytes()


def wifi_binary() -> bytes:
    binary = regular(HERE / "wifi/wpa_supplicant.arm", 1024 * 1024)
    if digest(binary) != "ef1390c7636da613bf321db10add5ccc06b659bcbe0310e228ec4f39f87876a1":
        raise ValueError("unexpected J13 Wi-Fi supplicant")
    if cpio.require_static_arm(binary, "J13 Wi-Fi") != "arm":
        raise ValueError("J13 Wi-Fi requires a static ARM32 executable")
    return binary


def read_busybox(stage: Path) -> bytes:
    binary = regular(stage / "busybox", busybox.MAX_BINARY_BYTES)
    expected = busybox.OFFICIAL
    if source := os.environ.get("DIAMOND_CI_BUSYBOX"):
        # The shared apps job builds BusyBox from Debian source. Its manifest
        # covers both the executable and the receipt checked by the board job.
        if binary != regular(Path(source), busybox.MAX_BINARY_BYTES):
            raise ValueError("Staged BusyBox differs from the shared apps artifact")
        expected = json.loads(regular(Path(source + ".provenance.json"), 64 * 1024))
        if (not isinstance(expected, dict) or expected.get("schema") != "diamond-busybox-provenance-v1"
                or not isinstance(expected.get("origin"), dict)
                or expected["origin"].get("kind") != "debian-source-build"
                or not {"size", "version", "sha256"} <= expected.keys()):
            raise ValueError("Expected the Debian BusyBox receipt from the shared apps job")
    busybox.validate_binary(binary, "arm", expected)
    return binary


def apps_pin(path: Path) -> tuple[str, int]:
    """Pin ext4, the shared verity tree and the whole-MiB padding together."""
    info = path.lstat()
    capacity = BOARD["storage"]["observed_sizes_kib"]["actd"] * 1024
    if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size < capacity:
        raise ValueError("expected a regular apps image that fits on J13 userdata")
    sha = hashlib.sha256()
    with path.open("rb") as image:
        apps_data_blocks(image, info.st_size)
        image.seek(0)
        while data := image.read(1024 * 1024):
            sha.update(data)
        if image.tell() != info.st_size or path.stat().st_mtime_ns != info.st_mtime_ns:
            raise ValueError("J13 apps image changed while hashing")
    return sha.hexdigest(), info.st_size


def stock_drivers(stock: Path, with_apps: bool = False) -> dict[str, bytes]:
    """Only use the matched BSP's pinned files, in the stock dependency order."""
    boot = regular(stock / "misc/boot.img", 32 * 1024 * 1024)
    if digest(boot) != BOARD["boot"]["stock_boot_sha256"]:
        raise ValueError("unexpected J13 stock boot image")
    profile = json.loads((HERE / "kernel/stock.json").read_text())
    banner = profile["kernel_version"].encode()
    if banner not in boot:
        raise ValueError("J13 kernel version mismatch")
    result = {"etc/j13-version": banner + b"\n"}
    result.update(module_group(stock, profile, "modules", "misc/modules", "etc/j13-modules"))
    if "usb" in profile:
        result.update(module_group(stock, profile, "usb", "misc/modules", "etc/j13-usb-modules"))
    if with_apps or "apps_storage" in profile:
        result.update(module_group(stock, profile, "apps_storage", "lib/modules", "etc/j13-storage-modules"))
    for path, expected in profile["resources"].items():
        data = regular(stock / path, 1024 * 1024)
        if digest(data) != expected:
            raise ValueError(f"unexpected J13 board or firmware file {path}")
        result[path] = data
    return result


def module_group(stock: Path, profile: dict, group: str, directory: str, listing: str) -> dict[str, bytes]:
    loaded = set()
    order = []
    result = {}
    for record in profile[group]:
        filename = record["file"]
        if not re.fullmatch(r"[A-Za-z0-9_]+\.ko", filename) or filename in loaded:
            raise ValueError(f"invalid J13 module name {filename}")
        path = directory + "/" + filename
        data = regular(stock / path, 4 * 1024 * 1024)
        if digest(data) != record["sha256"]:
            raise ValueError(f"unexpected J13 module hash for {filename}")
        # 32-bit little-endian ET_REL, EM_ARM. Keep this kernel and module ABI paired.
        if (not data.startswith(b"\x7fELF\x01\x01\x01") or data[16:20] != b"\x01\x00\x28\x00"
                or b"\0vermagic=" + profile["vermagic"].encode() + b"\0" not in data):
            raise ValueError(f"invalid J13 ARM module or vermagic for {filename}")
        deps = re.search(rb"\x00depends=([A-Za-z0-9_,]*)\x00", data)
        if not deps or any(dep and dep + ".ko" not in loaded for dep in deps[1].decode().split(",")):
            raise ValueError(f"missing or misordered J13 dependency for {filename}")
        result[path] = data
        loaded.add(filename)
        # Both camera_detect nodes reported camera_gc0309.ko. This is the
        # front + back mask used for a shared sensor by insmod_camera.sh.
        parameter = record.get("parameter", "")
        if parameter and (filename, parameter) != ("camera_gc0309.ko", "camera_front_back=3"):
            raise ValueError(f"unsupported J13 module option for {filename}")
        order.append(("/" + path + " " + parameter).rstrip())
    result[listing] = ("\n".join(order) + "\n").encode()
    return result


def entries(stage: Path, stock: Path | None = None, touch_fallback: bool = False,
            pin: tuple[str, int] | None = None) -> list[tuple[str, bytes, int]]:
    if stock and touch_fallback:
        raise ValueError("the stock J13 already uses the native GSLX680 driver")
    if pin and not stock:
        raise ValueError("the external J13 apps image requires the verified stock kernel and drivers")
    binary = read_busybox(stage)
    helper = regular(stage / "diamond-target", 16 * 1024 * 1024)
    if cpio.require_static_arm(helper, "diamond-target") != "arm" or any(
            token not in helper for token in (b"joinet-j13", b"watch-radio")):
        raise ValueError("diamond-target must be the static J13 ARM32 helper")
    dashboard = regular(stage / "dashboard", ui.MAX_BINARY)
    ui.validate_dashboard_elf(dashboard)
    receipt = json.loads(regular(stage / "dashboard.json", 2 * 1024 * 1024))
    if (not isinstance(receipt, dict) or receipt.get("feature") != "joinet-j13"
            or receipt.get("sha256") != digest(dashboard) or b"Joinet J13" not in dashboard):
        raise ValueError("dashboard and Joinet J13 build receipt do not match")

    files = {name: (b"", stat.S_IFDIR | 0o755) for name in (
        "bin", "dev", "etc", "opt", "opt/diamond", "opt/diamond/bin", "proc", "run",
        "sbin", "storage", "sys", "tmp", "usr", "usr/share", "usr/share/licenses",
        "usr/share/licenses/diamond")}
    files["init"] = (HERE / "runtime/init").read_bytes(), stat.S_IFREG | 0o755
    files["bin/busybox"] = binary, stat.S_IFREG | 0o755
    for applet in APPLETS:
        if b"\0" + applet.encode() + b"\0" not in binary:
            raise ValueError(f"BusyBox lacks the required {applet} applet")
        files["bin/" + applet] = b"busybox", stat.S_IFLNK | 0o777
    files["sbin/diamond-target"] = helper, stat.S_IFREG | 0o755
    files["opt/diamond/bin/dashboard"] = dashboard, stat.S_IFREG | 0o755
    files["etc/mdev.conf"] = (PIXI / "runtime/mdev.conf").read_bytes(), stat.S_IFREG | 0o644
    files["storage/Device"] = b"/run/Device", stat.S_IFLNK | 0o777
    if pin:
        import update_package
        updater = regular(stage / "apps/diamond-update", 2 * 1024 * 1024)
        if cpio.require_static_arm(updater, "diamond-update") != "arm":
            raise ValueError("J13 requires an ARM32 static update helper")
        files["sbin/diamond-update"] = updater, stat.S_IFREG | 0o755
        files["usr/share/licenses/diamond/libsodium"] = regular(stage / "apps/libsodium-copyright", 256 * 1024), stat.S_IFREG | 0o644
        version = str(update_package.build_version()) + "\n"
        files["etc/diamond-ctw-version"] = version.encode(), stat.S_IFREG | 0o444
        files["etc/diamond-ctw-components"] = b"1\n", stat.S_IFREG | 0o444
        files["etc/j13-apps"] = f"{pin[0]}\n{pin[1]}\n".encode(), stat.S_IFREG | 0o600
    if stock:
        # A board-only rebuild must still be able to launch an independently
        # installed ARM32 image. Only paired builds carry a pin and updater.
        if b"mount-apps" not in helper:
            raise ValueError("diamond-target lacks the J13 apps mount helper")
        files["sbin/diamond-app"] = (HERE / "runtime/diamond-app").read_bytes(), stat.S_IFREG | 0o755
        files["storage/Device"] = b"/run/diamond-data/media", stat.S_IFLNK | 0o777
        files["opt/diamond/runtime"] = b"", stat.S_IFDIR | 0o755
        files["opt/diamond/bin/diamond-app-supervisor"] = b"", stat.S_IFREG | 0o600
        for folder in ("mnt", "mnt/actd", "mnt/apps"):
            files[folder] = b"", stat.S_IFDIR | 0o700
        if any(token not in helper for token in (b"watch-audio", b"volume-set", b"audio-test")):
            raise ValueError("diamond-target lacks the J13 playback service")
        for path, data in stock_drivers(stock, with_apps=bool(pin)).items():
            for directory in Path(path).parents:
                if directory != Path("."):
                    files[str(directory)] = b"", stat.S_IFDIR | 0o755
            files[path] = data, stat.S_IFREG | 0o600
        if "etc/j13-storage-modules" in files:
            if b"mount-vault" not in helper:
                raise ValueError("diamond-target lacks private J13 storage support")
            files["mnt/private"] = b"", stat.S_IFDIR | 0o700
        graphics.add_to_boot(files, stage, stock)
        for applet in ("cp", "ln") if "opt/diamond/bin/pvr-render" in files else ():
            if b"\0" + applet.encode() + b"\0" not in binary:
                raise ValueError(f"J13 PowerVR setup needs the BusyBox {applet} applet")
        if "etc/j13-usb-modules" in files:
            # Alternative profiles are loaded only after local selection.
            for name, gamepad in (("j13_fido", False), ("j13_pad", True)):
                hid = usb_hid.build(stock, stage, gamepad=gamepad)
                if hid:
                    files[f"misc/modules/{name}.ko"] = hid, stat.S_IFREG | 0o600
            for applet in ("udhcpc", "ifconfig", "route", "unshare"):
                if b"\0" + applet.encode() + b"\0" not in binary:
                    raise ValueError(f"J13 services need the BusyBox {applet} applet")
            files["etc/resolv.conf"] = b"/run/diamond-services/resolv.conf", stat.S_IFLNK | 0o777
            files["sbin/j13-dhcp"] = (HERE / "runtime/j13-dhcp").read_bytes(), stat.S_IFREG | 0o755
    elif touch_fallback:
        if b"watch-touch" not in helper:
            raise ValueError("diamond-target lacks the optional GSLX680 driver")
        touch = BOARD["drivers"]["touch"]
        limits = touch["evdev_x_range"] + touch["evdev_y_range"]
        files["etc/j13-touch.axes"] = (" ".join(map(str, limits)) + "\n").encode(), stat.S_IFREG | 0o600
    for license_file in cpio.FONT_LICENSES:
        files["usr/share/licenses/diamond/" + license_file.name] = license_file.read_bytes(), stat.S_IFREG | 0o644
    return [(name, data, mode) for name, (data, mode) in sorted(files.items())]


def build(stage: Path, output: Path, stock: Path | None = None, touch_fallback: bool = False,
          apps: Path | None = None, launcher_preview: Path | None = None,
          launcher_scripts_only: bool = False) -> dict:
    if launcher_scripts_only and not launcher_preview:
        raise ValueError("--launcher-scripts-only requires --launcher-preview")
    report = output.with_name(output.name + ".json")
    if stock and output.resolve().is_relative_to(stock.resolve()):
        raise ValueError("keep generated images outside the stock capture")
    inputs = [stage, HERE.parent, *cpio.FONT_LICENSES] + [p for p in (stock, apps) if p]
    check_output_paths([output, report], inputs)
    pin = apps_pin(apps) if apps else None
    content = entries(stage, stock, touch_fallback, pin)
    if stock:
        # The stock loader needs raw newc. Expand executables and large drivers
        # in RAM to leave space beside the current boot image on actb.
        dashboard = next(data for name, data, _ in content if name == "opt/diamond/bin/dashboard")
        content = [entry for entry in content if entry[0] != "opt/diamond/bin/dashboard"]
        programs = graphics.pack_boot_files({"dashboard": dashboard}, 0o755)
        content.append(("etc/j13-programs.tar.gz", programs, stat.S_IFREG | 0o600))
        if any(name == "etc/j13-usb-modules" for name, _, _ in content):
            executables = {name: data for name, data, _ in content if name == "sbin/diamond-target"}
            modules = {name: data for name, data, _ in content if name.endswith(".ko")}
            content = [entry for entry in content if entry[0] not in modules and entry[0] not in executables]
            content.append(("sbin/diamond-target", b"/opt/diamond/bin/diamond-target", stat.S_IFLNK | 0o777))
            services = {"diamond-target": executables["sbin/diamond-target"]}
            # Keep diagnostics available with older, independently built apps.
            # The transfer worker uses the same verified tablet app store and
            # protocol as the supervisor and never contains pairing material.
            bridge = (launcher_preview or stage / "apps") / "diamond-debug-transfer"
            if bridge.is_file():
                worker = regular(bridge, 2 * 1024 * 1024)
                if cpio.require_static_arm(worker, bridge.name) != "arm":
                    raise ValueError("Expected a static ARM32 debug transfer worker")
                services[bridge.name] = worker
                if not pin:
                    notice = regular(bridge.parent / "libsodium-copyright", 256 * 1024)
                    content.append(("usr/share/licenses/diamond/libsodium", notice, stat.S_IFREG | 0o644))
            services["wpa_supplicant"] = wifi_binary()
            for path, binary in card_runtime.files(stage).items():
                if path.endswith(".copyright"):
                    content.append(("usr/share/licenses/diamond/" + Path(path).name, binary, stat.S_IFREG | 0o644))
                else:
                    services[path] = binary
            content.append(("usr/share/licenses/diamond/wpa_supplicant", (HERE / "wifi/LICENSE").read_bytes(), stat.S_IFREG | 0o644))
            content.append(("etc/j13-services.tar.gz", graphics.pack_boot_files(services, 0o755), stat.S_IFREG | 0o600))
            content.append(("etc/j13-drivers.tar.gz", graphics.pack_boot_files(modules, 0o600), stat.S_IFREG | 0o600))
    if launcher_preview:
        if not stock or not any(name=="sbin/diamond-app" for name, _, _ in content):
            raise ValueError("The launcher preview requires the stock J13 apps service")
        # Development boot only. The normal apps image already contains these
        # files. Never shadow a different installed release or change actd.
        # A board-only build can leave an older apps receipt in stage.
        # Require the receipt for the target tablet alongside the preview.
        base = json.loads(regular(launcher_preview / "apps-image.json", 65536))
        if base.get("board") != "diamond-tablet" or base.get("architecture") != "arm":
            raise ValueError("Expected a tablet ARM32 preview base receipt")
        release = base["release_id"]
        if not re.fullmatch("[0-9a-f]{64}", release):
            raise ValueError("Invalid preview base release")
        preview = {"release": (release + "\n").encode()}
        if launcher_scripts_only:
            preview["scripts-only"] = b"1\n"
        else:
            for name in ("supervisor", "diamond-windows"):
                data = regular(launcher_preview / name, 2 * 1024 * 1024)
                if cpio.require_static_arm(data, name) != "arm":
                    raise ValueError("Preview executable is not ARM32")
                preview[name] = data
            # Unlike the static supervisor, the X11 bridge runs inside the
            # matching apps image and uses that image's Xlib and XTest.
            helper = launcher_preview / "diamond-app-input"
            if helper.exists():
                data = regular(helper, 2 * 1024 * 1024)
                if (len(data) < 52 or data[:7] != b"\x7fELF\x01\x01\x01"
                        or data[16:20] not in (b"\x02\0\x28\0", b"\x03\0\x28\0")):
                    raise ValueError("Expected an ARM32 X11 input bridge")
                preview[helper.name] = data
            gles = launcher_preview / "gles"
            if gles.exists():
                for name in ("check", "libGL.so.1", "android.so", "libhybris-common.so", "jb.so", "NOTICE"):
                    data = regular(gles / name, 2 * 1024 * 1024)
                    if name != "NOTICE" and (len(data) < 52 or data[:7] != b"\x7fELF\x01\x01\x01"
                                              or data[16:20] not in (b"\x02\0\x28\0", b"\x03\0\x28\0")
                                              or not int.from_bytes(data[36:40], "little") & 0x400):
                        raise ValueError(f"Expected ARMhf Windows graphics component {name}")
                    preview["apk_starter/gles/" + name] = data
        preview["diamond-box86"] = (HERE.parent / "common/box86-launcher.py").read_bytes()
        preview["diamond-virtua"] = (HERE.parent / "common/virtua-launcher.py").read_bytes()
        for module in (HERE.parents[1] / "apps/apk-starter/src/apk_starter").glob("*.py"):
            preview["apk_starter/" + module.name] = module.read_bytes()
        content.append(("etc/j13-launchers.tar.gz", graphics.pack_boot_files(preview, 0o755), stat.S_IFREG | 0o600))
    data = cpio.pack_initramfs(content)
    expanded_size = len(gzip.decompress(data))
    if expanded_size > BOARD["boot"]["stock_ramdisk_limit_bytes"]:
        raise ValueError("expanded newc exceeds the J13 ramdisk limit")
    metadata = {
        "schema": "diamond.j13-initramfs.v1", "board": "joinet-j13", "architecture": "arm",
        "format": "newc+gzip", "size_bytes": len(data), "sha256": digest(data),
        "expanded_size_bytes": expanded_size, "touch_fallback": touch_fallback,
        "stock_boot_sha256": BOARD["boot"]["stock_boot_sha256"] if stock else None,
        "storage": "ram", "preferences": "private actd" if stock else "unavailable",
        "kernel_included": False, "hardware_tested": False, "flash_enabled": False,
        "files": {name: digest(blob) for name, blob, mode in content if stat.S_ISREG(mode)},
    }
    if pin:
        version = next(data for name, data, _ in content if name == "etc/diamond-ctw-version")
        write_atomic(output.parent / "ctw-version.txt", version)
        metadata.update(apps_sha256=pin[0], apps_size_bytes=pin[1], apps_storage="read-only loop on actd",
                        apps_path="/data/diamond/diamond-apps.img")
    write_atomic(output, data)
    write_atomic(report, (json.dumps(metadata, sort_keys=True, indent=2) + "\n").encode())
    return metadata


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--apps", type=Path, help="pin a read-only J13 ext4 apps image on actd")
    parser.add_argument("--launcher-preview", type=Path, help="directory with supervisor, diamond-windows and the installed ARM32 apps-image.json")
    parser.add_argument("--launcher-scripts-only", action="store_true",
                        help="preview Python scripts with the installed release's native programs")
    driver = parser.add_mutually_exclusive_group()
    driver.add_argument("--stock", type=Path, help="read-only root of the matching J13 stock capture")
    driver.add_argument("--touch-fallback", action="store_true", help="already initialized, unclaimed GSLX680 on a custom BSP only")
    args = parser.parse_args()
    try:
        metadata = build(args.stage, args.output, args.stock, args.touch_fallback, args.apps,
                         args.launcher_preview, args.launcher_scripts_only)
    except (OSError, ValueError) as error:
        parser.exit(1, f"J13 ramdisk build failed: {error}\n")
    print(f"Built {args.output} ({metadata['size_bytes']} bytes, SHA256 {metadata['sha256']})")


if __name__ == "__main__":
    main()
