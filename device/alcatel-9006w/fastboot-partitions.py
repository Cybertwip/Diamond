#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Explicit 9006W modem-state maintenance using authorized Fastboot only.

The device must identify itself as 9006W. No bootloader unlock, EDL/raw
operations, SIM personalization operations, or arbitrary partitions are exposed.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile

# Geometry from the captured 9006W device model (3072 sectors of 512 bytes each).
PARTITIONS = {"modemst1": 3072 * 512, "modemst2": 3072 * 512}
CONFIRMATION = "ERASE-MODEM-STATE"


class MaintenanceError(RuntimeError):
    pass


class Fastboot:
    def __init__(self, executable, serial, runner=subprocess.run):
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", serial) or serial.startswith("-"):
            raise MaintenanceError("An explicit USB Fastboot serial is required.")
        self.exe, self.serial, self.runner = executable, serial, runner

    def command(self, *args, timeout=30, selected=True):
        command = [self.exe] + (["-s", self.serial] if selected else []) + list(args)
        try:
            result = self.runner(command, capture_output=True, text=True, timeout=timeout, check=False)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise MaintenanceError(f"Fastboot {args[0]} failed or timed out; device outcome may be unknown. No retry.") from error
        if result.returncode or re.search(r"\bFAILED\b", result.stderr or "", re.I):
            raise MaintenanceError(f"Fastboot {args[0]} rejected or failed. No fallback or retry.")
        return result.stdout + "\n" + result.stderr

    def getvar(self, name):
        result = self.command("getvar", name)
        pattern = r"[ \t]*(?:\(bootloader\)[ \t]*)?" + re.escape(name) + r"[ \t]*:[ \t]*(\S+)[ \t]*"
        values = {match.group(1) for line in result.splitlines()
                  if (match := re.fullmatch(pattern, line))}
        if len(values) != 1:
            raise MaintenanceError(f"Missing or ambiguous Fastboot variable: {name}.")
        return values.pop()

    def validate(self):
        result = self.command("devices", selected=False)
        devices = [match.group(1) for line in result.splitlines()
                   if (match := re.fullmatch(r"(\S+)[ \t]+fastboot(?:[ \t]+.*)?", line))]
        if devices != [self.serial]:
            raise MaintenanceError("Connect exactly one Fastboot device matching the requested USB serial.")
        if self.getvar("product").casefold() != "9006w":
            raise MaintenanceError("Fastboot product is not the verified 9006W model. No maintenance authorized.")
        for name, expected in PARTITIONS.items():
            value = self.getvar("partition-size:" + name)
            try:
                size = int(value, 16 if value.lower().startswith("0x") else 10)
            except ValueError as error:
                raise MaintenanceError(f"Invalid partition size for {name}.") from error
            if size != expected:
                raise MaintenanceError(f"Partition geometry mismatch for {name}.")
        return {"product": "9006W", "partitions": dict(PARTITIONS)}


def durable_directory(directory):
    fd = os.open(directory, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def fresh_backup(fastboot, parent):
    """Never reuse prior backups, even for the same serial."""
    parent = Path(parent).expanduser().resolve()
    if not parent.is_dir():
        raise MaintenanceError("Backup parent must be an existing directory.")
    directory = Path(tempfile.mkdtemp(prefix="9006w-modem-state-", dir=parent))
    print(f"Private backup directory: {directory}", flush=True)
    durable_directory(parent)
    records = {}
    for name, expected in PARTITIONS.items():
        path = directory / (name + ".img")
        # The standard Fastboot fetch request must be supported by both host
        # tool and device. No raw read or erase is attempted as a fallback.
        fastboot.validate()
        fastboot.command("fetch", name, str(path), timeout=120)
        try:
            with path.open("rb") as f:
                info = os.fstat(f.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_size != expected:
                    raise MaintenanceError(f"Incomplete or invalid backup of {name}.")
                os.fchmod(f.fileno(), 0o600)
                digest = hashlib.sha256(f.read()).hexdigest()
                os.fsync(f.fileno())
        except OSError as error:
            raise MaintenanceError(f"Unable to persist backup of {name}.") from error
        records[name] = {"bytes": expected, "sha256": digest}
    receipt = directory / "backup.json"
    with receipt.open("x", encoding="utf-8") as f:
        json.dump({"board": "alcatel-pixi7", "serial": fastboot.serial,
                   "source": "fastboot-fetch", "partitions": records}, f, indent=2)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())
    durable_directory(directory)
    return directory, records


def maintain(fastboot, action, names=(), backup_dir=None, confirm=None):
    layout = fastboot.validate()
    if action == "inspect":
        return layout
    if action not in ("backup", "erase"):
        raise MaintenanceError("Unsupported action.")
    if action == "erase":
        if not names or len(names) != len(set(names)) or any(p not in PARTITIONS for p in names):
            raise MaintenanceError("Specify modemst1, modemst2, or both exactly once.")
        if confirm != CONFIRMATION:
            raise MaintenanceError("Explicit destructive-operation confirmation is required.")
        if fastboot.getvar("unlocked").lower() != "yes":
            raise MaintenanceError("Bootloader does not report an authorized unlocked state. No erase attempted.")
    if backup_dir is None:
        raise MaintenanceError("An existing private backup parent directory is required.")
    directory, records = fresh_backup(fastboot, backup_dir)
    erased = []
    if action == "erase":
        for name in names:
            fastboot.validate()
            if fastboot.getvar("unlocked").lower() != "yes":
                raise MaintenanceError("Device authorization changed. Stop and inspect the device.")
            try:
                fastboot.command("erase", name, timeout=120)
            except MaintenanceError as error:
                raise MaintenanceError(f"Erase outcome for {name} is not confirmed; prior acknowledgments: {erased}. Backup: {directory}. No further commands sent.") from error
            erased.append(name)
            print(f"Fastboot acknowledged erase of {name}", flush=True)
    return {**layout, "backup": str(directory), "backup_records": records,
            "erase_acknowledged": erased, "post_erase_readback_verified": False}


def main(argv=None):
    parser = argparse.ArgumentParser(prog="./flash alcatel-pixi7 partitions", description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    for action in ("inspect", "backup", "erase"):
        cmd = sub.add_parser(action)
        cmd.add_argument("--serial", required=True, help="explicit USB Fastboot serial")
        if action != "inspect":
            cmd.add_argument("--backup-dir", type=Path, required=True, help="existing local directory for fresh private backups")
        if action == "erase":
            cmd.add_argument("names", nargs="+", choices=tuple(PARTITIONS))
            cmd.add_argument("--confirm", required=True, choices=(CONFIRMATION,))
    args = parser.parse_args(argv)
    exe = shutil.which("fastboot")
    if not exe:
        parser.error("Install official Android SDK Platform-Tools; fastboot is not on PATH.")
    os.umask(0o077)
    try:
        result = maintain(Fastboot(exe, args.serial), args.action,
                          getattr(args, "names", ()), getattr(args, "backup_dir", None), getattr(args, "confirm", None))
    except (MaintenanceError, OSError) as error:
        print(f"Maintenance stopped: {error}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
