# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Graphical board selector for the packaged Diamond flash command."""
import codecs
import os
from pathlib import Path
import subprocess
import sys

VIZIO = "vizio-m260va-mx"
J13 = "joinet-j13"
PIXI = "alcatel-pixi7"
J36 = "j36-ultra"
BOARDS = {
    PIXI: ("Alcatel Pixi 7 / 9006W", "Qualcomm EDL  ·  Connect the powered-off Pixi in 9008 mode when prompted."),
    J36: ("J36 Ultra", "MediaTek BROM  ·  Hold Power + L1 and connect OTG when prompted."),
    J13: ("Joinet J13", "Stock recovery  ·  Hold Volume Down while connecting USB, then run adb root."),
    VIZIO: ("Vizio M260VA / M260VA-MX", "Experimental VGA service  ·  Confirm UART pins and isolation before wiring."),
}


def board_args(board, operation, *, component="diamond", package="", image="", device="",
               verify=True, reboot=False, backup=""):
    """Construct only the supported, explicit board commands. Keep CLI confirmation."""
    if board not in (PIXI, J36, J13):
        raise ValueError("Select a supported USB board")
    if operation == "list":
        return ["list", board] if board != J13 else [board, "recovery"] + (["--serial", device] if device else [])
    if operation == "backup" and board == J13 and backup:
        return board_args(board, "list", device=device) + ["--backup", backup]
    args = [board]
    if operation == "reboot" and board != J13:
        args.append("--reboot")
    elif operation in ("check", "write"):
        if component not in ("diamond", "apps", "splash") and not (component == "diagnostic" and board == PIXI):
            raise ValueError("Unsupported component for this board")
        args.append(component)
        if package:
            args.extend(["--package", package])
        if image:
            if component == "diagnostic" or (board == J13 and component != "apps"):
                raise ValueError("This operation requires a package")
            args.extend(["--image", image])
        if verify and component != "diagnostic":
            args.append("--verify")
        if reboot and board != J13:
            args.append("--reboot")
        if operation == "check":
            args.append("--dry-run")
    else:
        raise ValueError("Unsupported board operation")
    if device:
        args.extend(["--serial" if board == J13 else "--device", device])
    return args


def run_cli(exe, args, report, confirm, waiting):
    """Stream the same preflight, warnings and prompts the terminal user sees."""
    prompt = ("Proceed with this file update? [y/N] " if args[0] == J13 else
              " (before connecting the device): ")
    answer = b"y\n" if args[0] == J13 else b"FLASH\n"
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
    with subprocess.Popen([exe, *args], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, creationflags=flags,
                          env=dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")) as proc:
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        output = ""
        while chunk := proc.stdout.read1(4096):
            text = decoder.decode(chunk)
            report(text)
            output = (output + text)[-4000:]
            if output.rstrip().endswith("Ctrl+C cancels."):
                waiting(proc)
            else:
                waiting(None)
            if output.endswith(prompt) and not proc.stdin.closed:
                try:
                    confirm(output.removesuffix(prompt).strip() + "\n\nProceed with this write?")
                    proc.stdin.write(answer)
                finally:
                    proc.stdin.close()
        if proc.wait():
            raise RuntimeError("Command stopped. See the log above.")


def show(exe, initial=PIXI):
    if exe and "DIAMOND_FLASH_ROOT" not in os.environ:
        for parent in Path(exe).resolve().parents:
            if (parent / "build/package").is_dir() or (parent / "device/common/build.py").is_file():
                os.environ["DIAMOND_FLASH_ROOT"] = str(parent)
                break
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / VIZIO))
    try:
        import flash_panel
    except ImportError as exc:
        sys.exit(f"Install PySide6 with {sys.executable} -m pip install PySide6 for the GUI or use flash --help. {exc}")
    flash_panel.open_window(exe, initial)


if __name__ == "__main__":
    show(*sys.argv[1:])
