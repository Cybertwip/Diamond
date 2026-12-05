"""Wrap a preloader-loaded ARM LK binary in the original MTK LK header."""
import struct
import sys
from pathlib import Path

payload = Path(sys.argv[1]).read_bytes()
if not payload or len(payload) > 0x80000:
    raise SystemExit("LK payload outside 512 KiB load budget")
header = bytearray(b"\xff" * 512)
struct.pack_into("<II32s", header, 0, 0x58881688, len(payload), b"LK")
image = bytes(header) + payload
image += b"\0" * (-len(image) % 512)
Path(sys.argv[2]).write_bytes(image)
print(f"{sys.argv[2]}: {len(image)} bytes (LK payload {len(payload)} bytes)")
