# SPDX-License-Identifier: GPL-2.0-only
"""Embed the exact existing Alcatel Microsoft artwork without image changes."""
from pathlib import Path
import hashlib
import zlib

ASSET = Path(__file__).resolve().parents[2] / "common/splash/alcatel-native-cw.rgb.zlib"
RGB_BYTES = 600 * 1024 * 3


def header() -> str:
    data = ASSET.read_bytes()
    if len(data) > 512 * 1024:
        raise ValueError("Alcatel splash compressed asset is too large")
    decoder = zlib.decompressobj()
    rgb = decoder.decompress(data, RGB_BYTES + 1)
    if len(rgb) != RGB_BYTES or not decoder.eof or decoder.unused_data or decoder.unconsumed_tail:
        raise ValueError("Alcatel splash asset has invalid dimensions or stream bounds")
    # The kernel's zlib_inflate_blob consumes raw DEFLATE; zlib validates the
    # original wrapper/checksum here before it is stripped for embedding.
    raw = data[2:-4]
    if zlib.decompress(raw, -15) != rgb:
        raise ValueError("Alcatel splash raw stream differs from the validated asset")
    lines = ["/* SPDX-License-Identifier: GPL-2.0-only */",
             "/* Generated from the unchanged native Alcatel Microsoft splash. */",
             "/* RGB SHA256: " + hashlib.sha256(rgb).hexdigest() + " */",
             "static const unsigned char diamond_pixi7_splash_deflate[] = {"]
    lines.extend("\t" + ",".join(f"0x{v:02x}" for v in raw[i:i + 24]) + ","
                 for i in range(0, len(raw), 24))
    return "\n".join(lines + ["};", ""])
