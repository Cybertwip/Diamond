#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Build ARM64 Samsung diagnostic initramfs files without supplying a kernel."""
import argparse
import fcntl
import json
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "diamond-virtual"))
from guest import ROOT, STAGE, publish, ramdisk

BOARDS = json.loads((HERE / "boards.json").read_text())


def build(board):
    profile = BOARDS[board]
    entries = {
        "etc/diamond-model": (board + "\n").encode(),
        "etc/galaxy-device": (profile["device"] + "\n").encode(),
        "etc/galaxy-models": (" ".join(profile["models"]) + "\n").encode(),
        "etc/identify.awk": (HERE / "identify.awk").read_bytes(),
    }
    files = {
        "initramfs.cpio.gz": ramdisk("arm64", "samsung-galaxy", HERE / "init", entries),
        "kernel.fragment": (HERE / "kernel.fragment").read_bytes(),
    }
    publish(ROOT / "build/package/arm64" / board, files, {
        "schema": "diamond.samsung.diagnostic.v1", "architecture": "arm64",
        "board": board, "profile": profile, "flashable": False,
        "requires": ["matching vendor kernel", "device tree", "panel and touch drivers"],
    })


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("board", choices=BOARDS)
    parser.add_argument("--architecture", type=int, choices=[64], default=64)
    args = parser.parse_args()
    STAGE.mkdir(parents=True, exist_ok=True)
    try:
        with (STAGE / "build.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            build(args.board)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"Galaxy ramdisk build failed: {exc}\n")
