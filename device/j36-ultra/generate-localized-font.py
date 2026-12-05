#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Build the LK bitmap font and size-specific antialiased dashboard glyphs."""
from pathlib import Path
import runpy
from PIL import Image, ImageDraw, ImageFont

root = Path(__file__).resolve().parent
assets = root / 'assets/ui'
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
with (assets / 'localized-glyphs.bin').open('wb') as output:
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
(assets / 'font.a8').write_bytes(atlas.tobytes())
