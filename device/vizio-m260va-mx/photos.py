#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Convert two actual emulator captures for the stock TV's USB photo viewer."""
import os
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
BOARD = "armv5te/vizio-m260va-mx"
CAPTURES = ROOT / "build/stage/reports" / BOARD
PHOTO_DIR = ROOT / "build/stage" / BOARD / "usb"
PHOTOS = {"DIAMOND.JPG": "dashboard.ppm", "COLORS.JPG": "colors.ppm"}


def main():
    PHOTO_DIR.mkdir(parents=True, exist_ok=True)
    if PHOTO_DIR.is_symlink() or any(item.name not in PHOTOS for item in PHOTO_DIR.iterdir()):
        raise ValueError(f"Unexpected contents in {PHOTO_DIR}. Keep only the test photos here.")
    with tempfile.TemporaryDirectory(dir=PHOTO_DIR.parent) as stage:
        for name, source in PHOTOS.items():
            output = Path(stage) / name
            subprocess.run([
                "ffmpeg", "-nostdin", "-v", "error", "-i", CAPTURES / source,
                "-frames:v", "1", "-c:v", "mjpeg", "-pix_fmt", "yuvj420p", "-q:v", "2",
                "-f", "image2", "-update", "1", output,
            ], check=True)
            data = output.read_bytes()
            # Baseline SOF0, 8 bits, height 576 and width 1024.
            if not (data.startswith(b"\xff\xd8") and data.endswith(b"\xff\xd9") and
                    b"\xff\xc0\x00\x11\x08\x02\x40\x04\x00" in data):
                raise ValueError(f"Unexpected JPEG encoding for {name}")
        for name in PHOTOS:
            os.replace(Path(stage) / name, PHOTO_DIR / name)
    print(f"USB photo test only: {PHOTO_DIR.relative_to(ROOT)}")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        raise SystemExit(f"TV photo export failed: {exc}")
