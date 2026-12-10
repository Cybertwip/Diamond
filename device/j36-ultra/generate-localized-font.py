#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Check committed dashboard fonts; regeneration is an explicit author action.

A normal build verifies input/output hashes and never renders with the host's
Pillow/FreeType. Renderer upgrades therefore cannot dirty font.a8 or silently
change the bitmap shipped by an otherwise identical source checkout.
"""
from pathlib import Path
import argparse
import hashlib
import io
import json
import runpy

ROOT = Path(__file__).resolve().parent
ASSETS = ROOT / "assets/ui"
RECEIPT = ASSETS / "font-assets.json"
INPUTS = ("generate-localized-font.py", "generate-dashboard-icons.py",
          "rust/src/localization.tsv", "assets/ui/unifont.otf",
          "assets/ui/latin-font.a8", "assets/ui/firefox-esr-mark.png")
OUTPUTS = ("font.a8", "localized-glyphs.bin")


def record(path):
    data = path.read_bytes()
    return {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}


def check():
    receipt = json.loads(RECEIPT.read_text())
    if (receipt.get("schema") != "diamond.font-assets.v1"
            or set(receipt.get("inputs", {})) != set(INPUTS)
            or set(receipt.get("outputs", {})) != set(OUTPUTS)):
        raise ValueError("invalid committed font provenance")
    for group, names, base in (("inputs", INPUTS, ROOT), ("outputs", OUTPUTS, ASSETS)):
        for name in names:
            if record(base / name) != receipt[group][name]:
                raise ValueError(f"font {group} changed: {name}; regenerate intentionally with "
                                 "generate-localized-font.py --update-source and include its outputs/receipt")
    return receipt


def generate():
    from PIL import Image, ImageDraw, ImageFont, features
    import PIL
    root, assets = ROOT, ASSETS
    font = ImageFont.truetype(str(assets / 'unifont.otf'), 16)
    text = (root / 'rust/src/localization.tsv').read_text() + 'Español Français Português 日本語 한국어 中文'
    characters = sorted(set(map(chr, range(32, 127))) | {c for c in text + text.upper() if ord(c) > 127})
    # Preserve the original hinted DejaVu ASCII glyphs at all three UI sizes.
    # Unicode glyphs use area filtering at their final pixel size rather than
    # dropping rows and columns from a 16-pixel bitmap during rendering.
    latin = Image.frombytes('L', (512, 512), (assets / 'latin-font.a8').read_bytes())
    atlas = Image.new('L', (1024, 1024))
    bands = (0, 80, 288, 800)
    capacity = min((end - start) // (7 * scale + 2) * (atlas.width // (6 * scale + 2))
                   for scale, (start, end) in enumerate(zip(bands, bands[1:]), 1))
    assert len(characters) <= capacity, 'The glyph atlas needs more space'
    output = io.BytesIO()
    for index, character in enumerate(characters):
        # Unifont uses half-width Latin and full-width CJK cells. Normalize
        # the cell width, retaining the same vertical baseline and accents.
        width = 8 if font.getlength(character) <= 8 else 16
        bitmap = Image.new('1', (width, 16))
        ImageDraw.Draw(bitmap).text((0, 0), character, font=font, fill=1)
        bitmap = bitmap.resize((16, 16), Image.Resampling.NEAREST)
        output.write(ord(character).to_bytes(4, 'little'))
        for y in range(16):
            row = sum(1 << (15-x) for x in range(16) if bitmap.getpixel((x, y)))
            output.write(row.to_bytes(2, 'big'))
        for scale, origin in enumerate(bands[:-1], 1):
            sw, sh = 6 * scale, 7 * scale
            cell_w, cell_h = sw + 2, sh + 2
            columns = atlas.width // cell_w
            x, y = index % columns * cell_w + 1, origin + index // columns * cell_h + 1
            if 32 <= ord(character) < 127 and character != '_':
                old = ord(character) - 32
                sx, sy = old % 16 * 20 + 1, ((scale - 1) * 6 + old // 16) * 26 + 1
                glyph = latin.crop((sx, sy, sx + sw, sy + sh))
            else:
                glyph = bitmap.convert('L').resize((sw, sh), Image.Resampling.BOX if scale < 3 else Image.Resampling.BILINEAR)
            atlas.paste(glyph, (x, y))
    runpy.run_path(str(root / 'generate-dashboard-icons.py'))['update_atlas'](atlas)
    # Key caps have room for a full 8x16 glyph, including the descender and
    # punctuation below the baseline. Keep a one-pixel texture gutter.
    for code in range(32,127):
        key = Image.new('L',(8,16))
        ImageDraw.Draw(key).text((0,0),chr(code),font=font,fill=255)
        atlas.paste(key,((code-32)*10+1,904))
        # Each UI size has a shared baseline and enough space for the full
        # descender. The earlier 6x7 source had already cut these strokes off.
        for scale,origin in enumerate((884,922,963),1):
            size=(6*scale,9*scale)
            stride=size[0]+2
            col,row=(code-32)%(atlas.width//stride),(code-32)//(atlas.width//stride)
            glyph=key.resize(size,Image.Resampling.LANCZOS)
            atlas.paste(glyph,(col*stride+1,origin+row*(size[1]+2)+1))

    return {"font.a8": atlas.tobytes(), "localized-glyphs.bin": output.getvalue()}, {
        "pillow": PIL.__version__, "freetype": features.version("freetype2")}


def write_if_changed(path, data):
    if path.is_file() and path.read_bytes() == data:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".font-tmp")
    temporary.write_bytes(data)
    temporary.replace(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="verify committed assets without regenerating (default)")
    mode.add_argument("--output-dir", type=Path, help="render a separate build/preview directory; source is unchanged")
    mode.add_argument("--update-source", action="store_true", help="deliberately refresh committed font outputs/provenance")
    mode.add_argument("--verify-generation", action="store_true", help="re-render in memory using the recorded renderer versions and compare")
    args = parser.parse_args()
    try:
        if not (args.output_dir or args.update_source or args.verify_generation):
            check()
            print("Committed font assets and generator inputs verified; source unchanged.")
            return
        outputs, renderer = generate()
        if args.verify_generation:
            receipt = check()
            if renderer != receipt["renderer"]:
                raise ValueError(f"font reproduction requires renderer {receipt['renderer']}, observed {renderer}")
            for name, data in outputs.items():
                if data != (ASSETS / name).read_bytes():
                    raise ValueError("font regeneration differs from the committed asset: " + name)
            print("Font generation reproduces committed bytes; source unchanged.")
            return
        directory = ASSETS if args.update_source else args.output_dir.resolve()
        if not args.update_source and (directory == ASSETS or ASSETS in directory.parents):
            raise ValueError("writing committed assets requires explicit --update-source")
        for name, data in outputs.items():
            write_if_changed(directory / name, data)
        receipt = {"schema": "diamond.font-assets.v1", "renderer": renderer,
                   "policy": "Normal builds consume and hash-check committed outputs; no host rasterization.",
                   "inputs": {name: record(ROOT / name) for name in INPUTS},
                   "outputs": {name: record(directory / name) for name in OUTPUTS}}
        write_if_changed(directory / RECEIPT.name, (json.dumps(receipt, indent=2, sort_keys=True) + "\n").encode())
        print("Font assets written to " + str(directory))
    except (OSError, ValueError, KeyError, AssertionError) as error:
        parser.exit(1, "font assets: " + str(error) + "\n")


if __name__ == "__main__":
    main()
