#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Regenerate exact board-size assets from the supplied generated master.

Pillow is needed only here, never during a normal firmware build. The master
is resized with aspect ratio preserved, centered on black, and never cropped
or recolored. The embedded J36 encoding is lossless after that size conversion.
"""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import struct
import zlib

MAGIC = b"DMSPL001"
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def encode_rgb(rgb: bytes, width: int, height: int) -> bytes:
    """Palette + independently bounded RLE/literal rows; exact RGB values."""
    if len(rgb) != width * height * 3 or not 1 <= width <= 65535 or not 1 <= height <= 65535:
        raise ValueError("invalid RGB image dimensions")
    pixels = [rgb[i:i + 3] for i in range(0, len(rgb), 3)]
    palette = [
        color for color, _ in sorted(Counter(pixels).items(), key=lambda item: (-item[1], item[0]))
    ]
    if len(palette) > 16384:
        raise ValueError("artwork exceeds the bounded two-byte palette index")
    lookup = {color: index for index, color in enumerate(palette)}
    stream = bytearray()
    rows = [0]

    def index_bytes(index):
        return bytes((index,)) if index < 128 else bytes(((index & 127) | 128, index >> 7))

    for y in range(height):
        row = [lookup[color] for color in pixels[y * width:(y + 1) * width]]
        x = 0
        while x < width:
            run = 1
            while x + run < width and row[x + run] == row[x] and run < 128:
                run += 1
            if run >= 3:
                stream.append(128 + run - 1)
                stream.extend(index_bytes(row[x]))
                x += run
            else:
                start, x = x, x + run
                while x < width and x - start < 128:
                    run = 1
                    while x + run < width and row[x + run] == row[x] and run < 128:
                        run += 1
                    if run >= 3:
                        break
                    x += min(run, 128 - (x - start))
                stream.append(x - start - 1)
                for index in row[start:x]:
                    stream.extend(index_bytes(index))
        rows.append(len(stream))
    header = MAGIC + struct.pack("<4HI", width, height, len(palette), 0, len(stream))
    return header + b"".join(palette) + struct.pack(f"<{len(rows)}I", *rows) + stream


def decode_rgb(data: bytes) -> tuple[int, int, bytes]:
    if len(data) < 20 or data[:8] != MAGIC:
        raise ValueError("invalid artwork encoding")
    width, height, count, reserved, length = struct.unpack_from("<4HI", data, 8)
    table = 20 + count * 3
    stream = table + (height + 1) * 4
    if not width or not height or not 1 <= count <= 16384 or reserved or stream + length != len(data):
        raise ValueError("invalid artwork bounds")
    offsets = struct.unpack_from(f"<{height + 1}I", data, table)
    if offsets[0] or offsets[-1] != length:
        raise ValueError("invalid row table")
    result = bytearray()
    for start, end in zip(offsets, offsets[1:]):
        if not 0 <= start < end <= length:
            raise ValueError("invalid row bounds")
        pos, stop, row_pixels = stream + start, stream + end, 0
        while pos < stop:
            code = data[pos]
            pos += 1
            run = (code & 127) + 1
            if row_pixels + run > width:
                raise ValueError("row exceeds native width")
            for _ in range(1 if code & 128 else run):
                if pos >= stop:
                    raise ValueError("truncated palette index")
                index = data[pos]
                pos += 1
                if index & 128:
                    if pos >= stop or data[pos] & 128:
                        raise ValueError("invalid two-byte palette index")
                    index = (index & 127) | (data[pos] << 7)
                    pos += 1
                if index >= count:
                    raise ValueError("palette index out of range")
                color = data[20 + index * 3:23 + index * 3]
                result.extend(color * (run if code & 128 else 1))
            row_pixels += run
        if row_pixels != width:
            raise ValueError("incomplete artwork row")
    return width, height, bytes(result)


def c_array(data: bytes) -> str:
    lines = ["/* BEGIN GENERATED MICROSOFT ARTWORK: generate.py */",
             f"#define J36_MICROSOFT_ASSET_BYTES {len(data)}u",
             "#if defined(MVII_MT6592_WARM_LK)",
             "const unsigned char j36_microsoft_asset[J36_MICROSOFT_ASSET_BYTES] = {",
             "#else",
             "static const unsigned char j36_microsoft_asset[J36_MICROSOFT_ASSET_BYTES] = {",
             "#endif"]
    lines += ["\t" + ",".join(f"0x{value:02x}" for value in data[i:i + 24]) + "," for i in range(0, len(data), 24)]
    lines += ["};", "/* END GENERATED MICROSOFT ARTWORK */"]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--master", type=Path, default=HERE / "microsoft-master.png")
    args = parser.parse_args()
    from PIL import Image, ImageOps, __version__ as pillow_version
    with Image.open(args.master) as loaded:
        if loaded.format != "PNG" or getattr(loaded, "n_frames", 1) != 1:
            raise ValueError("master must be a single PNG")
        master = loaded.convert("RGB")
    files = {}

    def save(name: str, data: bytes, **metadata):
        (HERE / name).write_bytes(data)
        files[name] = {"bytes": len(data), "sha256": digest(data), **metadata}

    def png(name, image):
        import io
        target = io.BytesIO()
        image.save(target, format="PNG", optimize=False)
        save(name, target.getvalue(), width=image.width, height=image.height)

    def fit(size):
        resized = ImageOps.contain(master, size, Image.Resampling.LANCZOS)
        image = Image.new("RGB", size, (0, 0, 0))
        image.paste(resized, ((size[0] - resized.width) // 2, (size[1] - resized.height) // 2))
        return image

    j36 = fit((640, 480))
    png("j36-ultra.png", j36)
    encoded = encode_rgb(j36.tobytes(), j36.width, j36.height)
    if decode_rgb(encoded) != (640, 480, j36.tobytes()):
        raise ValueError("embedded artwork did not round-trip exactly")
    save("j36-microsoft.bin", encoded, format="DMSPL001 lossless palette and RLE/literal rows",
         rgb_bytes=len(j36.tobytes()), rgb_sha256=digest(j36.tobytes()))
    header = ROOT / "device/j36-ultra/linux/j36_splash_diamond.h"
    if header.is_file():
        source = header.read_text()
        begin = source.find("/* BEGIN GENERATED MICROSOFT ARTWORK:")
        end_marker = "/* END GENERATED MICROSOFT ARTWORK */"
        end = source.find(end_marker, begin)
        if begin >= 0 and end >= 0:
            header.write_text(source[:begin] + c_array(encoded) + source[end + len(end_marker):])
    alcatel = fit((1024, 600))
    png("alcatel-landscape.png", alcatel)
    native = alcatel.transpose(Image.Transpose.ROTATE_270)
    png("alcatel-native-cw.png", native)
    rgb = native.tobytes()
    save("alcatel-native-cw.rgb.zlib", zlib.compress(rgb, 9), width=600, height=1024,
         format="zlib wrapped RGB888", uncompressed_bytes=len(rgb), uncompressed_sha256=digest(rgb),
         rotation_to_native="clockwise 90 degrees", physical_orientation_verified=False)
    manifest = {
        "schema": "diamond.microsoft-splash-assets.v1",
        "master": {"filename": args.master.name, "sha256": digest(args.master.read_bytes()),
                   "width": master.width, "height": master.height},
        "conversion": {"fit": "preserve aspect ratio, center letterbox on black", "resampling": "Lanczos",
                       "pillow_version": pillow_version, "zlib_version": zlib.ZLIB_VERSION,
                       "artistic_changes": "none", "cropping": "none", "color_quantization": "none"},
        "files": files,
    }
    (HERE / "assets.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    print(json.dumps(manifest, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
