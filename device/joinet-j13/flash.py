#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Validate J13 file updates and check the Actions recovery transport."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import adfu
import package


def misc_copy(directory, component, release, source, output):
    """Prepare a local copy of a verified stock FAT volume without raw offsets."""
    geometry = package.BOARD["storage"]["observed_sizes_kib"]["actb"] * 1024
    if source.is_symlink() or not source.is_file() or source.stat().st_size != geometry:
        raise ValueError("expected a regular 48 MiB J13 stock misc filesystem backup")
    if output.is_symlink() or output.exists():
        raise ValueError("choose a new output file to preserve the original backup")
    if component not in ("diamond", "splash"):
        raise ValueError("only boot and splash belong in the J13 misc filesystem")
    record = release["images"][component]
    filename = Path(record["target_path"]).name
    stock = {"boot.img": release["stock_boot_sha256"], "boot_pic.bin": release["stock_splash_sha256"]}
    with tempfile.TemporaryDirectory(dir=output.parent, prefix=".j13-misc-") as tmp:
        volume = Path(tmp) / "misc.img"
        shutil.copyfile(source, volume)
        command = ["mcopy", "-i", str(volume)]

        def check(files):
            for name, sha in files.items():
                local = Path(tmp) / name
                subprocess.run([*command, "-o", "::/" + name, local], check=True)
                if package.pipeline.sha256(local) != sha:
                    raise ValueError("unexpected J13 misc file hash for " + name)

        check(stock)
        subprocess.run([*command, "-o", directory / record["filename"], "::/" + filename], check=True)
        check({**stock, filename: record["sha256"]})
        if volume.stat().st_size != geometry:
            raise ValueError("misc filesystem size changed")
        os.link(volume, output)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="./flash joinet-j13", description=__doc__)
    parser.add_argument("component", choices=("verify", *package.FILES))
    parser.add_argument("--package", type=Path, default=package.PACKAGE)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--yes", action="store_true", help="check ADFU readiness for installation")
    mode.add_argument("--dry-run", action="store_true", help="verify the component offline without USB")
    mode.add_argument("--prepare-misc", nargs=2, metavar=("STOCK_IMG", "NEW_IMG"), type=Path,
                      help="replace one file in a local copy of a stock J13 misc volume using mtools")
    args = parser.parse_args(argv)
    if args.component == "verify" and (args.yes or args.prepare_misc):
        parser.error("verify only checks the local release")
    try:
        release = package.verify(args.package)
        if args.component == "verify":
            print(json.dumps(release, indent=2))
            return 0
        if args.component not in release["images"]:
            raise ValueError(f"package lacks {args.component}. Run make joinet-j13 -j16 with the stock capture")
        image = release["images"][args.component]
        print(f"J13 ARMv7  {image['filename']}  {image['size_bytes']} bytes  SHA-256 {image['sha256']}")
        print(f"Intended file on NAND: {image['target_path']}", flush=True)
        if args.component == "apps":
            print("The corresponding boot.img contains this apps digest. Keep the pair together.")
        if args.prepare_misc:
            misc_copy(args.package, args.component, release, *args.prepare_misc)
            print(f"Prepared local FAT image {args.prepare_misc[1]}. No USB access or installation.")
            return 0
        if args.dry_run:
            print("Offline verification passed. ADFU NAND installation is unavailable.")
            return 0
        info = adfu.connected_inquiry()
        if not info["matches_observed_inquiry"]:
            raise ValueError("unexpected Actions recovery response")
        print(f"ADFU inquiry matched {info['reply_ascii']}. This response is shared across devices.")
        # This is a boot ROM interface, not a mounted filesystem. Neither
        # the filename nor a Linux act* minor is an ADFU write address.
        raise ValueError("no verified GS702C NAND loader or file update protocol. "
                         "No firmware uploaded or storage written. --yes cannot supply a loader.")
    except (ValueError, RuntimeError, OSError, ImportError, KeyError, TypeError,
            subprocess.CalledProcessError) as exc:
        print(f"J13 {args.component} stopped: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
