"""Stage the original J36 LK intact, with only trailing sector padding."""
import hashlib
import struct
import sys
from pathlib import Path


STOCK_SHA256 = "91bb0d3512ac150ddf7a816a34117f215b9444a8983135d76025ce80f93a4e06"


def main():
    source, output = map(Path, sys.argv[1:])
    if not source.is_file():
        raise SystemExit(f"Missing original J36 LK: {source}; see README.md in the source root")
    image = source.read_bytes()
    if hashlib.sha256(image).hexdigest() != STOCK_SHA256:
        raise SystemExit("Original J36 LK SHA-256 mismatch")
    magic, size, name = struct.unpack_from("<II32s", image)
    if magic != 0x58881688 or name.rstrip(b"\0") != b"LK" or size + 512 != len(image):
        raise SystemExit("Invalid original MTK LK header or payload length")
    padded = image + b"\0" * (-len(image) % 512)
    if len(padded) > 0x200000:
        raise SystemExit("Original LK exceeds UBOOT slot size")
    output.write_bytes(padded)
    print(f"{output}: {len(padded)} bytes (original LK preserved, {len(padded) - len(image)} bytes sector padding)")
    print(f"SHA256: {hashlib.sha256(padded).hexdigest()}")


if __name__ == "__main__":
    main()
