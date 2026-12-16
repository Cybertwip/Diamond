#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Verify J13 packages and replace individual files through stock recovery."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys

import package
import recovery
from misc_volume import misc_copy


def main(argv=None):
    parser = argparse.ArgumentParser(prog="./flash joinet-j13", description=__doc__)
    parser.add_argument("component", choices=("verify", "recovery", *package.FILES))
    source_options = parser.add_mutually_exclusive_group()
    source_options.add_argument("--package", type=Path, default=package.PACKAGE,
                                help="J13 board package or shared apps directory")
    source_options.add_argument("--image", type=Path, help="select a standalone ARM32 apps image")
    parser.add_argument("--serial", help="select one USB device already in stock recovery")
    parser.add_argument("--stock-dir", type=Path, default=recovery.STOCK,
                        help="directory containing verified stock volume and file backups")
    parser.add_argument("--stock", action="store_true", help="restore the stock boot or splash file")
    parser.add_argument("--verify", action="store_true",
                        help="check the uploaded SHA-256 before replacement and again after remount")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--yes", action="store_true", help="skip the file replacement prompt")
    mode.add_argument("--dry-run", action="store_true", help="verify offline without USB")
    mode.add_argument("--backup", type=Path, metavar="NEW_DIR",
                      help="with recovery, copy the two factory FAT volumes to a new directory")
    mode.add_argument("--prepare-misc", nargs=2, metavar=("STOCK_IMG", "NEW_IMG"), type=Path,
                      help="replace one file in a local copy of a stock J13 misc volume")
    args = parser.parse_args(argv)
    component = args.component
    if args.stock and (component not in recovery.ORIGINALS or args.prepare_misc):
        parser.error("--stock restores only diamond or splash in recovery")
    if args.image and component != "apps":
        parser.error("--image selects the shared apps image only")
    if args.prepare_misc and component == "apps":
        parser.error("only boot and splash belong in the J13 misc filesystem")
    if args.backup and component != "recovery":
        parser.error("--backup needs the recovery command")
    if component in ("verify", "recovery") and (args.yes or args.prepare_misc or args.verify):
        parser.error("file update options require diamond, apps or splash")
    if args.prepare_misc and args.verify:
        parser.error("--verify applies to recovery writes only")
    if component == "recovery" and args.dry_run:
        parser.error("recovery requires USB. Use verify for an offline check")
    try:
        if component == "recovery":
            device = recovery.Recovery(args.serial)
            if args.backup:
                device.backup(args.backup)
                print(f"Verified stock boot and recovery backup saved to {args.backup}")
            else:
                print(json.dumps(device.inspect(apps=True), indent=2))
            return 0
        if args.stock:
            filename, digest = recovery.ORIGINALS[component]
            source = recovery.verified_file(args.stock_dir / filename, digest)
        elif component == "apps":
            source, digest = package.apps_for_flash(args.package, args.image)
        else:
            release = package.verify(args.package, board_only=component != "verify")
            if component == "verify":
                print(json.dumps(release, indent=2))
                return 0
            if component not in release["images"]:
                raise ValueError(f"package lacks {component}. Run make joinet-j13 -j16 with the stock capture")
            image = release["images"][component]
            source, digest = package.image_path(args.package, image["filename"]), image["sha256"]
        vol, dest = recovery.TARGETS[component]
        print(f"J13 ARMv7  {source.name}  {source.stat().st_size} bytes  SHA-256 {digest}")
        print(f"Stock recovery destination: {vol}/{dest}", flush=True)
        if component == "apps":
            print("Local apps SHA-256 verified. Current J13 firmware detects versioned ARM32 apps at startup.")
        if not args.prepare_misc:
            print("Post-write verification: " + ("enabled" if args.verify else "disabled (use --verify to enable)"))
        if args.prepare_misc:
            misc_copy(args.package, component, release, *args.prepare_misc)
            print(f"Prepared local FAT image {args.prepare_misc[1]}. No USB access or installation.")
        elif args.dry_run:
            print("Offline verification passed. No USB access or installation.")
        else:
            recovery.Recovery(args.serial).install(component, source, digest, backup_dir=args.stock_dir,
                                                   restore=args.stock, yes=args.yes, verify=args.verify)
        return 0
    except (ValueError, RuntimeError, OSError, ImportError, KeyError, TypeError, EOFError,
            subprocess.SubprocessError) as exc:
        print(f"J13 {component} stopped: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
