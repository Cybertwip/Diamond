#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Export the generated Alice artwork to the dashboard's bounded RGBA texture.

Only offline asset regeneration needs Pillow. The dashboard embeds the ready
texture, so normal builds have no image decoder or image-generation dependency.
"""
from pathlib import Path
import hashlib
import json

SIDE = 128
HERE = Path(__file__).resolve().parent


def main():
    from PIL import Image
    source = HERE / "assets/ui/alice-icon.png"
    target = source.with_name("alice-icon.rgba")
    with Image.open(source) as image:
        if image.mode != "RGBA" or image.width != image.height:
            raise ValueError("Alice artwork must be square RGBA with original transparency")
        original_size = list(image.size)
        # Filter premultiplied channels, then export straight RGBA for GLES2.
        texture = image.convert("RGBa").resize((SIDE, SIDE), Image.Resampling.LANCZOS).convert("RGBA")
        pixels = texture.tobytes()
    assert len(pixels) == SIDE * SIDE * 4
    target.write_bytes(pixels)
    record = {
        "schema": "diamond.alice-icon.v1",
        "source": source.name,
        "source_dimensions": original_size,
        "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "texture": target.name,
        "texture_dimensions": [SIDE, SIDE],
        "texture_format": "RGBA8 straight alpha; top row first",
        "texture_sha256": hashlib.sha256(pixels).hexdigest(),
        "generation": "Built-in image generation; original colored Wonderland illustration inspired by the user's composition reference.",
        "prompt": "Original Wonderland icon: golden-haired heroine in a blue dress and white apron inside an ornate gold clock, lavender striped grinning cat above right, cream rabbit below right, jewel-colored flowers, curling vines, mushrooms, key and suit-symbol cards. Colored enamel relief, front view, transparent outside, no words or numerals.",
        "renderer": "Shared low-poly relief mesh with bilinear GLES2 texture sampling and matching CPU fallback",
        "generated_firmware": False,
    }
    source.with_name("alice-icon.json").write_text(json.dumps(record, indent=2) + "\n")
    print(json.dumps(record, indent=2))


if __name__ == "__main__":
    main()
