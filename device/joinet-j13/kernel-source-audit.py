#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Inventory a local candidate kernel. Read-only; no builds, USB or device access."""
import argparse
import json
import re
import subprocess
from pathlib import Path

# Strings are evidence leads, not proof of working drivers or a board match.
FEATURES = {
    "soc_family": ("atm702x", "atm7029", "atm7051", "gs702c", "mach-owl", "mach-leopard", "ARCH_LEOPARD"),
    "board": ("q88_hd", "q88-hd", "atm7051h_demo"),
    "display": ("act_fb", "asoc_fb", "asoc_lcd", "act_pwm_backlight", "asoc_hdmi", "hdmi_plug"),
    "gpu": ("sgx540", "pvrsrvkm", "powervr"),
    "touch": ("gslx680", "gsl1680"),
    "accelerometer": ("mc3230",),
    "wifi": ("8723cs", "8703bs", "rtl8703b"),
    "camera": ("gc0309",),
    "pmic": ("act260x", "atc260x"),
    "audio": ("actsnd", "atc260x-audio", "atc260x_audio"),
    "usb": ("aotg_udc", "aotg"),
    "storage": ("act_nand", "act_mmc", "asoc_mmc", "nandunit", "virnand", "actblk", "act_block"),
}
SOURCE_DIRS = ("arch/arm", "drivers", "sound", "firmware", "include")
SUFFIXES = {".c", ".h", ".s", ".dts", ".dtsi", ".mk", ".txt", ".config"}
MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_EXAMPLES = 8


def git_read(root, *args):
    try:
        result = subprocess.run(["git", "-C", str(root), *args],
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                text=True, timeout=5, check=True)
        return result.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def audit(root):
    root = Path(root).resolve(strict=True)
    makefile = root / "Makefile"
    if not makefile.is_file() or makefile.is_symlink() or not (root / "arch/arm").is_dir():
        raise ValueError("Expected an unpacked Linux kernel source root with Makefile and arch/arm.")
    if makefile.stat().st_size > MAX_FILE_BYTES:
        raise ValueError("Unexpected kernel Makefile size.")
    fields = dict(re.findall(r"(?m)^\s*(VERSION|PATCHLEVEL|SUBLEVEL|EXTRAVERSION)\s*=\s*([^\r\n#]*)", makefile.read_text(errors="replace")))
    if not all(fields.get(k, "").strip().isdigit() for k in ("VERSION", "PATCHLEVEL", "SUBLEVEL")):
        raise ValueError("Kernel Makefile does not contain numeric VERSION, PATCHLEVEL and SUBLEVEL.")
    version = ".".join(fields[k].strip() for k in ("VERSION", "PATCHLEVEL", "SUBLEVEL")) + fields.get("EXTRAVERSION", "").strip()
    patterns = {k: re.compile("|".join(re.escape(t) for t in terms), re.I) for k, terms in FEATURES.items()}
    hits = {k: [] for k in patterns}
    counts = {k: 0 for k in patterns}
    scanned = skipped = 0
    for dirname in SOURCE_DIRS:
        folder = root / dirname
        if not folder.is_dir() or not folder.resolve().is_relative_to(root):
            continue
        for path in folder.rglob("*"):
            if path.is_symlink() or not path.is_file():
                continue
            if path.suffix.lower() not in SUFFIXES and not path.name.startswith(("Kconfig", "Makefile")) and not path.name.endswith("defconfig"):
                continue
            try:
                if not path.resolve().is_relative_to(root) or path.stat().st_size > MAX_FILE_BYTES:
                    skipped += 1
                    continue
                rel = path.relative_to(root).as_posix()
                contents = path.read_text(errors="replace")
            except OSError:
                skipped += 1
                continue
            scanned += 1
            for key, pattern in patterns.items():
                if pattern.search(rel) or pattern.search(contents):
                    counts[key] += 1
                    if len(hits[key]) < MAX_EXAMPLES:
                        hits[key].append(rel)
    config_dir = root / "arch/arm/configs"
    configs = sorted(p.name for p in config_dir.glob("*defconfig") if p.is_file() and not p.is_symlink() and re.search(r"atm|actions|owl|q88|gs702|leopard", p.name, re.I))
    return {
        "schema": "diamond.j13.kernel-source-audit.v1",
        "version": version,
        "stock_kernel_reference": "3.4.0+",
        "commit": git_read(root, "rev-parse", "HEAD"),
        "branch": git_read(root, "branch", "--show-current"),
        "candidate_configs": configs,
        "files_scanned": scanned,
        "files_skipped": skipped,
        "features": {k: {"matching_files": counts[k], "examples": sorted(hits[k])} for k in patterns},
        "limitations": ["Text and filename matches are leads only, not a working driver or board compatibility check.", "Missing matches are not definitive proof of absence.", "No kernel compilation, hardware validation or recovery operation was performed."],
        "build_verified": False,
        "board_boot_verified": False,
        "native_adfu_reboot_verified": False,
        "flash_enabled": False,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Local, unpacked Linux kernel source root")
    args = parser.parse_args()
    try:
        result = audit(args.source)
    except (OSError, ValueError) as exc:
        parser.exit(2, f"J13 kernel audit: {exc}\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
