#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Inspect the GSV1201S adapter without opening USB endpoints or display buses."""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import stat
import subprocess
import sys

BOARD = "32#_GSV1201S_3in1_PD_V1.6"
SOCKET = "QFN48(6x6)-AG145"
REFERENCE = "https://www.acroview.cc/rjgx/5189.html"
BLOCKER = ("Diamond has no verified in-circuit programming protocol or MCU image for this adapter. "
           "The ARM receiver and J36 images are incompatible.")
NEXT = (f"Acroview lists a separate chip programmer socket {SOCKET} for GSV1201S. "
        f"Leave the board intact until the vendor confirms the programming procedure, "
        f"stock image and recovery method for {BOARD}.")


def usb_row(vid, pid, name, device_class, interfaces):
    """USB-IF class codes and DFU 1.1 tables 4.2 and 4.4. No VID/PID is trusted."""
    kinds = []
    label = " ".join(str(name or "").split())[:120]
    label = "".join(ch for ch in label if ch.isprintable())
    if re.search(r"gsv[-_ ]?1201s|gscoolink", label, re.I):
        kinds.append("matching name")
    if device_class == 0x11 or "billboard" in label.lower():
        kinds.append("Billboard")
    if (0xfe, 1, 1) in interfaces:
        kinds.append("DFU runtime")
    if (0xfe, 1, 2) in interfaces:
        kinds.append("DFU mode")
    return (f"{vid:04x}:{pid:04x}", label, tuple(kinds))


def mac_rows(tree):
    # The depth-limited IOService query supplies each host device and its
    # immediate interfaces. The IOUSB plane omits the interface descriptors.
    for node in [tree] if isinstance(tree, dict) else tree:
        children = node.get("IORegistryEntryChildren", [])
        if "idVendor" in node and "idProduct" in node and "bInterfaceClass" not in node:
            interfaces = {(c.get("bInterfaceClass"), c.get("bInterfaceSubClass"),
                           c.get("bInterfaceProtocol")) for c in children}
            yield usb_row(node["idVendor"], node["idProduct"],
                          node.get("USB Product Name") or node.get("IORegistryEntryName"),
                          node.get("bDeviceClass"), interfaces)


def linux_rows(root=Path("/sys/bus/usb/devices")):
    def number(folder, key):
        return int((folder / key).read_text().strip(), 16)
    for entry in root.iterdir():
        if ":" in entry.name or not (entry / "idVendor").exists():
            continue
        try:
            product = entry / "product"
            interfaces = {(number(i, "bInterfaceClass"), number(i, "bInterfaceSubClass"),
                           number(i, "bInterfaceProtocol")) for i in entry.glob(entry.name + ":*")}
            yield usb_row(number(entry, "idVendor"), number(entry, "idProduct"),
                          product.read_text(errors="replace") if product.exists() else "",
                          number(entry, "bDeviceClass"), interfaces)
        except FileNotFoundError:
            continue  # unplugged during enumeration


def windows_rows(rows):
    for row in rows:
        match = re.match(r"USB\\VID_([0-9A-F]{4})&PID_([0-9A-F]{4})", row["PNPDeviceID"], re.I)
        if not match:
            continue
        classes = " ".join(row.get("CompatibleID") or [])
        interfaces = {tuple(int(v, 16) for v in values) for values in re.findall(
            r"Class_([0-9A-F]{2})&SubClass_([0-9A-F]{2})&Prot_([0-9A-F]{2})", classes, re.I)}
        yield usb_row(int(match[1], 16), int(match[2], 16), row.get("Name"),
                      0x11 if "class_11" in classes.lower() else 0, interfaces)


def inventory():
    if sys.platform == "darwin":
        data = subprocess.check_output(["/usr/sbin/ioreg", "-a", "-l", "-r", "-c",
                                        "IOUSBHostDevice", "-d", "2"], timeout=15)
        return list(mac_rows(plistlib.loads(data))) if data.strip() else []
    if sys.platform.startswith("linux"):
        return list(linux_rows())
    if os.name == "nt":
        script = (r"$ErrorActionPreference='Stop'; [Console]::OutputEncoding=[Text.Encoding]::UTF8; "
                  r"$usb=@(Get-CimInstance Win32_PnPEntity -Filter 'Present=True' | "
                  r"Where-Object PNPDeviceID -like 'USB\VID_*' | Select-Object PNPDeviceID,Name,CompatibleID); "
                  r"ConvertTo-Json -InputObject $usb -Compress")
        data = subprocess.check_output(["powershell.exe", "-NoProfile", "-NonInteractive",
                                        "-Command", script], timeout=30)
        return list(windows_rows(json.loads(data.decode("utf-8-sig"))))
    raise ValueError("USB inspection requires macOS, Linux or Windows")


def connected_displays():
    """Only compare display names or connector paths. Never access monitor EEPROM."""
    if sys.platform == "darwin":
        data = subprocess.check_output(["/usr/sbin/system_profiler", "SPDisplaysDataType", "-json"],
                                       timeout=20)
        return [display.get("_name", "Display") for gpu in json.loads(data)["SPDisplaysDataType"]
                for display in gpu.get("spdisplays_ndrvs", [])
                if display.get("spdisplays_connection_type") != "spdisplays_internal"
                and display.get("spdisplays_online") != "spdisplays_no"]
    if sys.platform.startswith("linux"):
        return [p.parent.name for p in Path("/sys/class/drm").glob("card*-*/status")
                if p.read_text().strip() == "connected"]
    if os.name == "nt":
        script = (r"$ErrorActionPreference='Stop'; [Console]::OutputEncoding=[Text.Encoding]::UTF8; "
                  r"$names=@(Get-CimInstance -Namespace root\wmi -ClassName WmiMonitorID | "
                  r"Where-Object Active | ForEach-Object {(-join [char[]]$_.UserFriendlyName).Trim([char]0)}); "
                  r"ConvertTo-Json -InputObject $names -Compress")
        data = subprocess.check_output(["powershell.exe", "-NoProfile", "-NonInteractive",
                                        "-Command", script], timeout=30)
        return json.loads(data.decode("utf-8-sig"))
    return []


def snapshot(compare, result):
    def outputs():
        try:
            return Counter("".join(c for c in " ".join(name.split())[:120] if c.isprintable())
                           or "Display" for name in connected_displays())
        except (OSError, ValueError, KeyError, subprocess.SubprocessError):
            result["display_error"] = "Display inventory unavailable. Only USB was checked."
            return Counter()

    if not compare:
        displays = outputs()
        if "display_error" not in result:
            result["displays_now"] = sorted(displays.elements())
        return inventory()

    def pause(message):
        print(message, end=" ", file=sys.stderr, flush=True)
        if not sys.stdin.readline():
            raise ValueError("Comparison cancelled. Run --compare from an interactive terminal.")
    pause("Eject any drives on the adapter, disconnect it from the host, then press Enter.")
    before = Counter(inventory())
    previous = outputs()
    pause("Connect the adapter and HDMI monitor only. Wait for detection, then press Enter.")
    added = Counter(inventory()) - before
    current = outputs()
    if "display_error" not in result:
        result["displays_before"] = sorted(previous.elements())
        result["displays_now"] = sorted(current.elements())
        result["displays_added"] = sorted((current - previous).elements())
        result["displays_removed"] = sorted((previous - current).elements())
    return list(added.elements())


def inspect_image(path):
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError("Use a regular local file for --image")
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        head = stream.read(16)
        if not head:
            raise ValueError("Empty image")
        if head.startswith((b"\x7fELF", b"ANDROID!", b"DMCTW", b"DMBLK", b"DVF1", b"\x00\xff\xff\xff\xff\xff\xff\x00",
                            b"\xcf\xfa\xed\xfe", b"\x1f\x8b", b"PK\x03\x04")):
            raise ValueError("This is an executable, boot image, video, EDID or archive. "
                             "It cannot be used as a GSV1201S MCU image.")
        digest.update(head)
        size = len(head)
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
            size += len(chunk)
    return {"size": size, "sha256": digest.hexdigest(), "compatible": None}


def main(argv=None):
    parser = argparse.ArgumentParser(prog="flash gsv1201s", allow_abbrev=False,
        description="GSV1201S USB-C to HDMI adapter. Read-only detection and local inspection.",
        epilog="A USB Billboard or DFU interface alone cannot identify a GSV1201S programmer. "
               "Programming, backup, device verification and reboot are unavailable.")
    parser.add_argument("action", nargs="?", choices=("probe", "check", "flash", "backup", "verify"))
    parser.add_argument("--compare", action="store_true", help="compare USB entries and displays before and after plug-in")
    parser.add_argument("--device", metavar="VID:PID", help="filter the probe by USB ID")
    parser.add_argument("--json", action="store_true", help="machine-readable report")
    parser.add_argument("--dry-run", action="store_true", help="offline preflight, without USB access")
    parser.add_argument("--image", type=Path, help="inspect a local candidate file without uploading it")
    parser.add_argument("--backup", type=Path, help="request a stock backup (requires a programmer)")
    parser.add_argument("--verify", action="store_true", help="request readback after a write")
    parser.add_argument("--yes", action="store_true", help="skip confirmation only, never hardware checks")
    parser.add_argument("--reboot", action="store_true", help="request adapter restart after verified programming")
    args = parser.parse_args(argv)
    if args.device and not re.fullmatch(r"[0-9a-fA-F]{4}:[0-9a-fA-F]{4}", args.device):
        parser.error("--device expects a USB ID such as 1234:abcd")
    operation = args.yes or args.reboot or args.verify or args.backup is not None
    action = args.action or ("flash" if operation or args.image else "probe")
    if action in ("probe", "check") and operation:
        parser.error("write options cannot be used with probe or check")
    offline = args.dry_run or action == "check"
    if args.compare and (offline or action != "probe"):
        parser.error("--compare is only available for a live probe")
    result = dict(target="gsv1201s", board_design=BOARD, action=action, offline=offline, devices=[], ready=False,
                  chip_programming_reference={"vendor": "Acroview", "socket": SOCKET, "url": REFERENCE},
                  written=False, rebooted=False, reason=BLOCKER, next_step=NEXT)
    try:
        if args.image:
            result["image"] = inspect_image(args.image)
        if not offline:
            for usb_id, name, kinds in sorted(snapshot(args.compare, result)):
                if args.device and usb_id != args.device.lower():
                    continue
                if kinds or args.compare or args.device:
                    result["devices"].append(dict(id=usb_id, name=name, evidence=kinds))
    except (OSError, ValueError, plistlib.InvalidFileException, subprocess.SubprocessError) as exc:
        result["error"] = str(exc)
    if args.json:
        print(json.dumps(result))
    else:
        print("GSV1201S adapter · " + ("offline check" if offline else "read-only USB inspection"))
        if "error" in result:
            print(result["error"], file=sys.stderr)
        if "image" in result:
            info = result["image"]
            print(f"Local file, {info['size']} bytes, SHA-256 {info['sha256']}. Compatibility unknown.")
        for device in result["devices"]:
            evidence = ", ".join(device["evidence"]) or "USB device"
            print(f"{device['id']}  {device['name']}  ({evidence}, identity unverified)")
        if "display_error" in result:
            print(result["display_error"])
        if "displays_before" in result:
            print("Displays before plug-in    " + (", ".join(result["displays_before"]) or "none"))
        if "displays_now" in result:
            print("Displays connected now     " + (", ".join(result["displays_now"]) or "none"))
        if result.get("displays_added"):
            print("New displays              " + ", ".join(result["displays_added"]))
        elif result.get("displays_removed"):
            print("Displays disconnected     " + ", ".join(result["displays_removed"]))
        elif result.get("displays_now") and args.compare:
            print("The same displays were present in both readings.")
        if not offline and not result["devices"] and "error" not in result:
            print(("No new matching USB entries." if args.compare else "No matching USB entries.")
                  + " A working DP-to-HDMI bridge can be invisible on USB.")
            if not args.compare:
                print("To compare before and after plug-in, run ./flash gsv1201s probe --compare")
        print(BLOCKER)
        print(NEXT)
        print(REFERENCE)
        print("No device data was written. No reboot was sent.")
    # A successful offline report or enumeration never represents a flash.
    return int("error" in result or (not offline and action not in ("probe", "check")))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
