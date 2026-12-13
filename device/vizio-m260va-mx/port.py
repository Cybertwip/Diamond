#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Cross-compile and link-check the MT5387 port without a flash image."""
import argparse
from pathlib import Path
import subprocess
import sys
import tempfile

from build import HERE, ROOT, ascii_font, publish
import update

WOLF = ROOT / "apps/wolfssl"
CRYPTO = [WOLF / "wolfcrypt/src" / (name + ".c") for name in
          ("ed25519", "sha256", "sha512", "fe_low_mem", "ge_low_mem")]
ARM = ["-mcpu=arm926ej-s", "-marm", "-mfloat-abi=soft"]
CHECKS = ["-Wall", "-Wextra", "-Werror"]
PACKAGE = ROOT / "build/stage/armv5te" / HERE.name / "port"
STAGE = ROOT / "build/stage" / HERE.name


def run(folder, *args):
    subprocess.run(args, cwd=folder, check=True)


def flags(folder):
    return ["-DWOLFSSL_USER_SETTINGS", "-I", folder, "-I", HERE, "-I", WOLF]


def test_key(folder):
    """Generate a disposable signing pair, never the release key."""
    key, public = folder / "test.pem", folder / "test.pub"
    run(folder, "openssl", "genpkey", "-algorithm", "ED25519", "-out", key)
    run(folder, "openssl", "pkey", "-in", key, "-pubout", "-out", public)
    der = subprocess.check_output(["openssl", "pkey", "-pubin", "-in", public, "-outform", "DER"])
    if der[:-32] != bytes.fromhex("302a300506032b6570032100"):
        raise ValueError("Expected an Ed25519 test key")
    (folder / "update-key.h").write_text("static const unsigned char release_key[32] = {" +
                                        ",".join(map(str, der[-32:])) + "};\n")
    return key, public


def test(folder):
    run(folder, "cc", "-std=c11", "-O2", *CHECKS, HERE / "hardware.c",
        HERE / "test_hardware.c", "-o", "test_hardware")
    run(folder, folder / "test_hardware")
    key, public = test_key(folder)
    image = bytes(range(256)) * 4
    for name, content, board in [("valid", image, update.BOARD), ("other", image, b"other"),
                                 ("replacement", image[::-1], update.BOARD)]:
        (folder / name).write_bytes(update.sign(content, 2, key, public, board=board))
    cc = ["cc", "-std=c11", "-O2", "-DTV_TEST", *flags(folder)]
    run(folder, *cc, "-c", *CRYPTO)
    run(folder, *cc, *CHECKS, HERE / "mt5387.c", HERE / "hardware.c",
        HERE / "usb_update.c", HERE / "usb_fat.c",
        HERE / "usb_storage.c", HERE / "mt5387_usb.c", HERE / "mt5387_linux.c",
        HERE / "test_port.c", *sorted(folder.glob("*.o")), "-o", "test_port")
    run(folder, "dtc", "-I", "dts", "-O", "dtb", "-o", "board.dtb", HERE / "linux/mt5387-vizio-m260va-mx.dts")
    run(folder, folder / "test_port")
    for bpp, fmt in [(0, "a8r8g8b8"), (2, "r5g6b5"), (4, "a8r8g8b8")]:
        dtb = folder / (f"handoff{bpp}.dtb" if bpp else "headless.dtb")
        for node, prop, expected in (
            ("/chosen", "ranges", ""),
            ("/chosen", "linux,initrd-start", "2600000"),
            ("/chosen", "linux,initrd-end", "2600040"),
            ("/reserved-memory/osd@0", "reg", "3800000 1000" if bpp else "3000000 1000000"),
            ("/chosen/framebuffer@0", "reg", "3800020 40" if bpp else "0 0"),
            ("/chosen/framebuffer@0", "width", "4" if bpp else "0"),
            ("/chosen/framebuffer@0", "height", "4" if bpp else "0"),
            ("/chosen/framebuffer@0", "stride", "10" if bpp else "0"),
            ("/chosen/framebuffer@0", "format", fmt),
            ("/chosen/framebuffer@0", "status", "okay" if bpp else "disabled"),
            ("/soc/timer@20008060", "clock-frequency", f"{54000000 if bpp else 27000000:x}"),
        ):
            kind = "s" if prop in ("format", "status") else "x"
            value = subprocess.check_output(["fdtget", "-t", kind, dtb,
                                             node, prop], text=True).strip()
            if value != expected:
                raise ValueError(f"Unexpected {node} {prop}: {value!r} != {expected!r}")
    print("MT5387 RAM layout, timer, headless entry and both Linux framebuffer formats passed")


def build(folder):
    run(folder, sys.executable, HERE.parent / "j36-ultra/update-key-header.py", folder / "update-key.h")
    (folder / "ascii.a8").write_bytes(ascii_font())
    (folder / "font.S").write_text('.section .rodata\n.global font\nfont:\n.incbin "ascii.a8"\n'
                                   '.section .note.GNU-stack,"",%progbits\n')
    gcc = ["arm-none-eabi-gcc", *ARM]
    cc = [*gcc, "-std=c11", "-Os", "-ffreestanding", "-ffunction-sections", "-fdata-sections",
          "-DTV_MT5387", *flags(folder)]
    run(folder, *cc, "-c", *CRYPTO)
    run(folder, *cc, *CHECKS, "-c", HERE / "dashboard.c", HERE / "mt5387.c", HERE / "usb_update.c",
        HERE / "hardware.c", HERE / "usb_fat.c", HERE / "usb_storage.c", HERE / "mt5387_usb.c",
        HERE / "mt5387_linux.c", HERE / "linux_jump.S", "font.S")
    archive = "libdiamond-mt5387.a"
    run(folder, "arm-none-eabi-ar", "rcsD", archive, *sorted(folder.glob("*.o")))
    # Give the link checker a temporary entry point. Only the library is published.
    run(folder, *gcc, "-nostartfiles", "-Wl,-e,mt5387_start,-u,tv_linux_jump,--gc-sections,-z,noexecstack",
        archive, "-lc", "-lgcc", "-lnosys", "-o", "link-test.elf")
    files = {archive: (folder / archive).read_bytes(),
             "LICENSE_DEJAVU": (HERE.parent / "j36-ultra/assets/ui/LICENSE_DEJAVU").read_bytes()}
    publish(PACKAGE, files, {"schema": "diamond.tv.port.v1", "board": HERE.name,
                            "cpu": "arm926", "flashable": False, "entry": "mt5387_start"})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--test", action="store_true")
    args = parser.parse_args()
    try:
        STAGE.mkdir(parents=True, exist_ok=True)
        if args.test:
            with tempfile.TemporaryDirectory(dir=STAGE) as temp:
                test(Path(temp))
        with tempfile.TemporaryDirectory(dir=STAGE) as temp:
            build(Path(temp))
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        sys.exit(f"MT5387 port failed: {exc}")
