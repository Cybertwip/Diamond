# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Restore a detached M260VA SPI NOR through the Mega serprog sketch."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

import stock
import vga


def flashrom():
    if os.environ.get("FLASHROM"):
        return os.environ["FLASHROM"]
    name = "flashrom.exe" if os.name == "nt" else "flashrom"
    found = shutil.which(name)
    if found:
        return found
    for root in (Path("/opt/homebrew/sbin"), Path("/usr/local/sbin"),
                 Path("/opt/homebrew/bin"), Path("/usr/local/bin")):
        if (root / name).is_file():
            return str(root / name)
    support = Path(__file__).resolve().parents[2]
    if support.name == "support":
        tools = support.parent
        if tools.name == "Resources" and tools.parent.name == "Contents":
            tools = tools.parents[2]
        if (tools / name).is_file():
            return str(tools / name)
    raise RuntimeError("Install flashrom with serprog support or set FLASHROM to its executable.")


def run(action, port, chip, target, backup, report, confirm):
    if action not in ("probe", "backup", "verify", "flash"):
        raise ValueError("Choose an SPI recovery operation")
    if not chip and action != "probe":
        raise ValueError("Specify the flashrom chip name matching the physical NOR marking.")
    if not port or any(c in port for c in ",:"):
        raise ValueError("Select the Mega USB serial port")
    command = [flashrom(), "-p", f"serprog:dev={port}:115200"]
    if chip:
        command.extend(["-c", chip])
    confirm("Direct SPI requires M260VASPI on the Mega and a detached chip in a voltage-matched fixture. "
            "Disconnect VGA. Confirm the setup before enabling SPI on D50–D53.")

    def invoke(*args):
        # Keep flashrom's chip detection and automatic verification enabled.
        # Never force a chip match, retry a failed write or kill a slow erase.
        proc = subprocess.run([*command, *args], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, text=True, errors="replace")
        report(proc.stdout.strip())
        if proc.returncode:
            raise RuntimeError("flashrom stopped. Check the log and retain any backup. No automatic retry.")

    if action == "probe":
        invoke()
        return
    with tempfile.TemporaryDirectory(prefix="diamond-nor-") as tmp:
        path = Path(tmp) / "read.bin"

        def read(label):
            report(label)
            invoke("-r", path)
            if path.stat().st_size != stock.NOR_SIZE:
                raise ValueError("Expected an 8 MiB SPI chip. Check the chip marking and adapter.")
            data = path.read_bytes()
            path.unlink()
            return data

        current = read("Reading all 8 MiB via SPI…")
        if action == "verify":
            if current != target:
                raise ValueError("SPI NOR differs from the selected stock backup")
            report("Verified all 8 MiB against the stock backup.")
            return
        if read("Checking with an independent second read…") != current:
            raise ValueError("Two SPI reads differ. Check the fixture and power. Nothing written.")
        backup.parent.mkdir(parents=True, exist_ok=True)
        vga.save_backup(backup, current, report)
        if action == "backup":
            return
        if current == target:
            report("The entire chip already matches stock. No NOR writes.")
            return
        if not current.strip(b"\xff") or not current.strip(b"\x00"):
            raise ValueError("Uniform SPI read. Rule out a wiring fault before recovery. Nothing written.")
        ranges = [(0, stock.FIRM, "bootloader"), (stock.FIRM, stock.RESOURCES, "application"),
                  (stock.RESOURCES, stock.NOR_SIZE, "resources and settings")]
        changed = ", ".join(name for a, b, name in ranges if current[a:b] != target[a:b])
        confirm(f"Restore the entire 8 MiB {chip} on {port} from this TV’s known-good stock backup?\n"
                f"Changed areas  {changed}\nStock SHA-256  {vga.digest(target)}\nSaved current chip  {backup}\n"
                "This replaces all differing bytes, including boot code and settings. Keep power and USB steady.")
        image = Path(tmp) / "restore.bin"
        image.write_bytes(target)
        if image.read_bytes() != target:
            raise ValueError("Temporary recovery image failed verification")
        report("Restoring the detached SPI chip. Keep USB and power connected.")
        invoke("-w", image)
        if read("Reading back the restored chip…") != target:
            raise ValueError("SPI readback mismatch. Retain the backup and do not reinstall the chip.")
        report("Stock recovery verified against all 8 MiB.")
