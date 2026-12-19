#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Upload the M260VA adapter and service an M260VA/M260VA-MX over VGA."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

import vga

BOARD = "arduino:avr:mega:cpu=atmega2560"
SKETCH = Path(__file__).resolve().parents[2] / "firmware/vizio-m260va-mx/M260VA/M260VA.ino"


def arduino_cli():
    override = os.environ.get("ARDUINO_CLI")
    if override:
        return override
    if os.name == "nt":
        roots = [Path(os.environ[name]) for name in ("ProgramFiles", "ProgramFiles(x86)") if os.environ.get(name)]
        if os.environ.get("LOCALAPPDATA"):
            roots.append(Path(os.environ["LOCALAPPDATA"]) / "Programs")
        choices = [root / "Arduino IDE/resources/app/lib/backend/resources/arduino-cli.exe" for root in roots]
    else:
        bundled = "Arduino IDE.app/Contents/Resources/app/lib/backend/resources/arduino-cli"
        choices = [Path("/Applications") / bundled, Path.home() / "Applications" / bundled,
                   Path("/opt/homebrew/bin/arduino-cli"), Path("/usr/local/bin/arduino-cli")]
    return next((str(p) for p in choices if p.is_file()), "arduino-cli")


def arduino(*args, cache=None):
    env = os.environ.copy()
    if cache:
        env["ARDUINO_BUILD_CACHE_PATH"] = str(cache)
    try:
        result = subprocess.run([arduino_cli(), *args], stdin=subprocess.DEVNULL,
                                capture_output=True, text=True, env=env, timeout=180)
    except FileNotFoundError as exc:
        raise RuntimeError("Install Arduino IDE 2 with Arduino AVR Boards or set ARDUINO_CLI") from exc
    if result.returncode:
        raise RuntimeError((result.stdout + result.stderr).strip() or "Arduino CLI failed")
    return result.stdout


def ports():
    listing = json.loads(arduino("board", "list", "--json"))
    return {row["port"]["address"]: [b["fqbn"] for b in row.get("matching_boards", []) if "fqbn" in b]
            for row in listing.get("detected_ports", []) if row["port"].get("protocol") == "serial"
            and not any(tag in row["port"]["address"].lower() for tag in ("bluetooth", "cu.blth"))}


def check_port(port):
    entries = ports()
    if port not in entries:
        raise ValueError(f"Select a current USB serial port from ports. Missing {port!r}")
    if entries[port] and not any(b.split(":")[:3] == BOARD.split(":")[:3] for b in entries[port]):
        raise ValueError(f"Arduino CLI identified {entries[port]}, expected a Mega 2560")


def sketch(port, report):
    # Like Magnos, isolate the sketch, build and cache from prior uploads.
    with tempfile.TemporaryDirectory(prefix="diamond-m260va-") as temp:
        root = Path(temp)
        source = root / "M260VA"
        source.mkdir()
        shutil.copyfile(SKETCH, source / SKETCH.name)
        flags = ["--no-color", "--fqbn", BOARD, "--build-path", root / "build"]
        report("Compiling M260VA for Arduino Mega 2560")
        report(arduino("compile", *flags, source, cache=root / "cache").strip())
        if port:
            check_port(port)
            report(f"Uploading and verifying Mega on {port}")
            report(arduino("upload", "--verify", "--port", port, *flags, source).strip())


def execute(action, port, image, backup, dry_run, report, confirm):
    if action == "ports":
        found = ports()
        for address, boards in found.items():
            report(f"{address}  {', '.join(boards) or 'unidentified serial adapter'}")
        if not found:
            report("No USB serial ports found.")
        return
    if action == "check":
        sketch(None, report)
        return
    target = None
    if action in ("flash", "verify"):
        target = vga.image_bytes(image)
        report(f"Validated 8 MiB VA image  SHA-256 {vga.digest(target)}")
        if dry_run:
            report("Offline check only. Live comparison and backup required before programming.")
            return
    if action in ("backup", "flash"):
        if backup.exists() or backup.is_symlink():
            raise ValueError("Choose a new backup filename")
    check_port(port)
    if action == "upload":
        confirm(f"Replace the Mega 2560 sketch on {port}? Disconnect the TV and any Magnos equipment.")
        sketch(port, report)
    if action == "flash":
        confirm(f"Program the TV's single-bank firmware via {port} after a verified backup to {backup}?\n"
                f"Image  {image}\nSHA-256  {vga.digest(target)}\n"
                "Only continue with verified level translation, steady power and an independent recovery method.")
    with vga.serial_link(port) as link:
        time.sleep(2.5)  # Mega auto-reset and bootloader
        link.request("HELLO", 4)
        report(f"Verified M260VA adapter on {port}")
        if action in ("upload", "probe"):
            return
        try:
            report("Apply TV power now. Waiting up to 60 seconds for the MT5387 boot banner.")
            if action == "listen":
                link.request("LISTEN", 65)
                report("Received MT5387 Boot Loader v0.1. TV transmit path confirmed.")
                return
            link.identify()
            report("Matched X935 NOR handlers and 128 × 64 KiB erase blocks.")
            if action == "identify":
                return
            if action == "verify":
                if vga.snapshot(link, report, "Verifying NOR") != target:
                    raise ValueError("TV NOR differs from the selected image")
                report("Verified the complete 8 MiB image.")
                return
            current = vga.backup(link, backup, report)
            if action == "flash":
                vga.program(link, current, target, report)
        finally:
            # Release TX on the Mega. Never send a reboot or an automatic retry.
            try:
                link.request("HELLO", 2)
            except (OSError, ValueError):
                pass


def prompt(message):
    print(message, flush=True)
    if input("Type FLASH to continue  ") != "FLASH":
        raise ValueError("Cancelled")


def main(argv=None):
    parser = argparse.ArgumentParser(prog="flash vizio-m260va-mx", description=__doc__)
    actions = parser.add_subparsers(dest="action")
    for name, help_text in (
        ("gui", "Open the flash application"),
        ("ports", "List serial ports without opening them"),
        ("check", "Compile the Mega sketch without uploading"),
        ("upload", "Replace the Mega sketch via USB and verify it"),
        ("probe", "Check the Mega sketch identity"),
        ("listen", "Check the TV boot banner with RX only"),
        ("identify", "Check the TV loader and NOR geometry"),
        ("backup", "Read the entire NOR twice and save a new backup"),
        ("verify", "Compare all NOR bytes to an 8 MiB VA image"),
        ("flash", "Back up NOR, program changed P935 blocks and verify")):
        p = actions.add_parser(name, help=help_text)
        if name not in ("gui", "ports", "check"):
            p.add_argument("--port", required=name != "flash")
        if name in ("verify", "flash"):
            p.add_argument("--image", type=Path, required=True)
        if name in ("backup", "flash"):
            p.add_argument("--backup", type=Path, required=name == "backup")
        if name == "flash":
            p.add_argument("--dry-run", action="store_true", help="Validate the local image without serial I/O")
        if name in ("upload", "flash"):
            p.add_argument("--yes", action="store_true", help="Skip the FLASH prompt")
    args = parser.parse_args(argv)
    if args.action in (None, "gui"):
        from vga_gui import show
        show(execute, ports)
        return
    if args.action == "flash" and not args.dry_run and not (args.port and args.backup):
        parser.error("TV flash requires --port and --backup or an offline --dry-run")
    execute(args.action, getattr(args, "port", None), getattr(args, "image", None),
            getattr(args, "backup", None), getattr(args, "dry_run", False),
            lambda msg: print(msg, flush=True), (lambda _: None) if getattr(args, "yes", False) else prompt)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, RuntimeError, EOFError, ImportError, subprocess.SubprocessError) as exc:
        sys.exit(f"M260VA service stopped. {exc}")
    except KeyboardInterrupt:
        sys.exit("Interrupted. If programming had started, retain the backup and verify the TV before further use.")
