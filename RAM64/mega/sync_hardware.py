#!/usr/bin/env python3
"""Refresh or verify only the inputs embedded in the Mega desktop panel."""
import argparse
from pathlib import Path
from shutil import copyfile

HERE = Path(__file__).resolve().parent
FILES = ["hardware/firmware/RAM64/RAM64.ino", "hardware/firmware/README.md",
         "hardware/kicad/pinout.csv"]
for language in ("", "-es"):
    FILES.append(f"docs/wiring{language}.pdf")
    FILES.extend(f"docs/wiring{language}-{n}.png" for n in range(1,7))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("hardware", type=Path, help="Root of the RAM64 hardware checkout")
    parser.add_argument("--check", action="store_true", help="Report differences without changing files")
    args = parser.parse_args()
    source = args.hardware.expanduser().resolve()
    if source == HERE or not (source/"hardware/kicad/pinout.csv").is_file():
        parser.error("Expected a RAM64 hardware checkout containing hardware/kicad/pinout.csv")
    missing = [name for name in FILES if not (source/name).is_file()]
    if missing:
        parser.error("Missing inputs " + ", ".join(missing))
    changed = [name for name in FILES if not (HERE/name).is_file()
               or (HERE/name).read_bytes() != (source/name).read_bytes()]
    if args.check and changed:
        raise SystemExit("Out of sync\n" + "\n".join(changed))
    for name in changed:
        (HERE/name).parent.mkdir(parents=True, exist_ok=True)
        copyfile(source/name, HERE/name)
    print(f"{len(FILES)} hardware inputs verified, {len(changed)} updated")


if __name__ == "__main__":
    main()
