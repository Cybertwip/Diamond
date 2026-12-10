# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Actual generated artwork, lossless encoding and native C/Rust rendering."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import struct
import subprocess
import tempfile
import unittest
import zlib

HERE = Path(__file__).resolve().parents[1]
ROOT = HERE.parents[2]
SPEC = importlib.util.spec_from_file_location("splash_asset_generator", HERE / "generate.py")
generator = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(generator)
try:
    from PIL import Image
except ImportError:
    Image = None


class AssetFiles(unittest.TestCase):
    def test_manifest_and_zlib_payload_match_actual_checked_in_bytes(self):
        manifest = json.loads((HERE / "assets.json").read_text())
        for name, entry in manifest["files"].items():
            data = (HERE / name).read_bytes()
            self.assertEqual(len(data), entry["bytes"], name)
            self.assertEqual(hashlib.sha256(data).hexdigest(), entry["sha256"], name)
        entry = manifest["files"]["alcatel-native-cw.rgb.zlib"]
        data = zlib.decompress((HERE / "alcatel-native-cw.rgb.zlib").read_bytes())
        self.assertEqual(len(data), 600 * 1024 * 3)
        self.assertEqual(hashlib.sha256(data).hexdigest(), entry["uncompressed_sha256"])

    def test_encoded_stream_is_exactly_the_embedded_c_array(self):
        encoded = (HERE / "j36-microsoft.bin").read_bytes()
        source = (ROOT / "device/j36-ultra/linux/j36_splash_diamond.h").read_text()
        section = source.split("/* BEGIN GENERATED MICROSOFT ARTWORK:", 1)[1].split("/* END GENERATED MICROSOFT ARTWORK */", 1)[0]
        compiled = bytes(int(value, 16) for value in re.findall(r"0x([0-9a-f]{2})", section))
        self.assertEqual(encoded, compiled)
        width, height, rgb = generator.decode_rgb(encoded)
        self.assertEqual((width, height), (640, 480))
        self.assertEqual(len(rgb), 640 * 480 * 3)
        self.assertEqual(generator.encode_rgb(rgb, width, height), encoded)

    @unittest.skipIf(Image is None, "Pillow required to verify preview pixels")
    def test_preview_pixels_equal_lossless_decoded_rgb_and_explicit_rotation(self):
        _, _, actual = generator.decode_rgb((HERE / "j36-microsoft.bin").read_bytes())
        with Image.open(HERE / "j36-ultra.png") as image:
            self.assertEqual(image.convert("RGB").tobytes(), actual)
        with Image.open(HERE / "alcatel-landscape.png") as image:
            expected = image.convert("RGB").transpose(Image.Transpose.ROTATE_270).tobytes()
        self.assertEqual(zlib.decompress((HERE / "alcatel-native-cw.rgb.zlib").read_bytes()), expected)

    def test_malformed_asset_bounds_and_truncated_indices_are_rejected(self):
        encoded = (HERE / "j36-microsoft.bin").read_bytes()
        for data in (b"", encoded[:-1], b"wrongtag" + encoded[8:]):
            with self.assertRaises(ValueError):
                generator.decode_rgb(data)
        count = struct.unpack_from("<H", encoded, 12)[0]
        table = 20 + count * 3
        corrupted = bytearray(encoded)
        struct.pack_into("<I", corrupted, table + 4, 0xffffffff)
        with self.assertRaises(ValueError):
            generator.decode_rgb(bytes(corrupted))


class NativeRenderers(unittest.TestCase):
    def test_c_renderer_matches_every_expected_pixel_and_preserves_dirty_bounds(self):
        compiler = shlex.split(os.environ.get("CC", "cc"))
        if not shutil.which(compiler[0]):
            self.skipTest("C compiler unavailable")
        with tempfile.TemporaryDirectory() as temporary:
            tmp = Path(temporary)
            header = ROOT / "device/j36-ultra/linux/j36_splash_diamond.h"
            source = tmp / "render.c"
            source.write_text(r'''
#include <assert.h>
#include <stdio.h>
static void splash_fill(unsigned int *p, unsigned int color, int count) { while (count--) *p++ = color; }
#include "''' + str(header) + r'''"
int main(int argc, char **argv) {
    static unsigned int pixels[640 * 480 + 1];
    struct diamond_history history = {0};
    unsigned int i, x, y; int fraction = 0;
    assert(argc == 2);
    for (i=0;i<640*480+1;i++) pixels[i] = 0x12345678;
    assert(microsoft_blit(pixels, 0, 0, 640, 480));
    assert(pixels[640*480] == 0x12345678);
    FILE *output = fopen(argv[1], "wb"); assert(output);
    assert(fwrite(pixels, 4, 640*480, output) == 640*480); assert(fclose(output) == 0);
    for (i=0;i<640*480+1;i++) pixels[i] = 0x12345678;
    diamond_draw(&history, pixels, 0, 8500, 0xf8ffff, 1);
    assert(history.valid);
    for (y=0;y<480;y++) for (x=0;x<640;x++) {
        if (x<SPLASH_LEFT || x>=SPLASH_RIGHT || y<SPLASH_TOP || y>=SPLASH_BOTTOM)
            assert(pixels[y*640+x] == 0x12345678);
        else assert((pixels[y*640+x] >> 24) == 255);
    }
    pixels[220*640+320] = 0x12345678;
    diamond_draw(&history, pixels, 999, 4500, 0xff0000, 8);
    assert(pixels[220*640+320] == 0x12345678); /* static redraw does not disturb later owners */
    assert(pixels[640*480] == 0x12345678);
    assert(!microsoft_blit(pixels, 0, 0, 641, 480));
    assert(diamond_zoom(8500, 0, 100000, &fraction) == 8500);
    return 0;
}
''')
            binary, output = tmp / "render", tmp / "pixels.bin"
            compiled = subprocess.run(compiler + ["-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
                                                 "-DMVII_MT6592_WARM_LK=1", str(source), "-o", str(binary)],
                                      capture_output=True, text=True, timeout=60)
            self.assertEqual(compiled.returncode, 0, compiled.stderr)
            result = subprocess.run([str(binary), str(output)], capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stderr)
            _, _, rgb = generator.decode_rgb((HERE / "j36-microsoft.bin").read_bytes())
            expected = b"".join(struct.pack("=I", 0xff000000 | int.from_bytes(rgb[i:i+3], "big"))
                                for i in range(0, len(rgb), 3))
            self.assertEqual(output.read_bytes(), expected)

    def test_rust_firmware_brand_matches_master_and_userspace_spinner_animates(self):
        compiler = shlex.split(os.environ.get("RUSTC", "rustc"))
        if not shutil.which(compiler[0]):
            self.skipTest("Rust compiler unavailable")
        with tempfile.TemporaryDirectory() as temporary:
            tmp = Path(temporary)
            expected = tmp / "expected.rgb"
            expected.write_bytes(generator.decode_rgb((HERE / "j36-microsoft.bin").read_bytes())[2])
            rust = ROOT / "device/j36-ultra/rust/src"
            source = tmp / "render.rs"
            source.write_text('''#![allow(dead_code)]
#[path = "''' + str(rust / "font.rs") + '''"] mod font;
#[path = "''' + str(rust / "localization.rs") + '''"] mod localization;
#[path = "''' + str(rust / "boot_splash.rs") + '''"] mod boot_splash;
#[test]
fn actual_normal_boot_pixels_match_the_generated_master() {
    let expected = include_bytes!("''' + str(expected) + '''");
    let mut pixels = vec![0x12345678; 640*480+1];
    for stage in 0..=8 { for phase in [0, 317, 1023] {
        // A returning explicit prompt must also be replaced completely.
        boot_splash::render_boot_prompt(&mut pixels,"RELEASE BOTH VOLUME KEYS FOR BROM");
        boot_splash::render_boot_brand(&mut pixels, stage, false, "", boot_splash::message(stage,false), phase, boot_splash::Style::DEFAULT);
        boot_splash::update_boot_caption(&mut pixels,stage);
        for y in 0..480 { for x in 0..640 {
            let at = (y*640+x)*3;
            let color = 0xff000000 | ((expected[at] as u32)<<16) | ((expected[at+1] as u32)<<8) | expected[at+2] as u32;
            assert_eq!(pixels[y*640+x],color,"stage {stage}, phase {phase}, pixel {x},{y}");
        }}
        assert_eq!(pixels[640*480],0x12345678);
    }}
}
#[test]
fn explicit_boot_prompts_and_errors_keep_their_existing_pixels() {
    let output=std::path::Path::new("''' + str(tmp) + '''");
    let mut pixels=vec![0x12345678;640*480+1];
    let save=|name:&str,pixels:&[u32]| {
        assert_eq!(pixels[640*480],0x12345678);
        let bytes:Vec<u8>=pixels[..640*480].iter().flat_map(|pixel|pixel.to_le_bytes()).collect();
        std::fs::write(output.join(name),bytes).unwrap();
    };
    for (name,caption) in [
        ("hold.bin","HOLD BOTH VOLUME KEYS FOR BROM"),
        ("release.bin","RELEASE BOTH VOLUME KEYS FOR BROM"),
        ("confirmation.bin","ENTERING BROM DOWNLOAD MODE"),
        ("request-error.bin","BROM REQUEST ERROR - POWER CYCLE"),
    ] {
        boot_splash::render_boot_prompt(&mut pixels,caption);
        save(name,&pixels);
    }
    for stage in 1..=6 {
        boot_splash::render_boot_brand(&mut pixels,stage,true,"",boot_splash::message(stage,true),0,boot_splash::Style::DEFAULT);
        save(&format!("failure-{stage}.bin"),&pixels);
    }
    let mut too_short=vec![0x12345678;640*480-1];
    boot_splash::render_boot_prompt(&mut too_short,"RELEASE BOTH VOLUME KEYS FOR BROM");
    assert!(too_short.iter().all(|pixel|*pixel==0x12345678));
}
''')
            binary = tmp / "render-rust"
            compiled = subprocess.run(compiler + ["--edition", "2021", "--test", "-O", str(source), "-o", str(binary)],
                                      capture_output=True, text=True, timeout=90)
            self.assertEqual(compiled.returncode, 0, compiled.stderr)
            result = subprocess.run([str(binary), "--test-threads=1"], capture_output=True, text=True, timeout=90)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("test result: ok", result.stdout)
            # Captured from the production r22.3.1 renderer before removing
            # ordinary progress overlays; explicit instructions must not change.
            references = {
                "hold.bin": "550a8e4749680a180716e673b697d49177db3506b22303bd54d70e8ee70cd554",
                "release.bin": "e2b84291dc3a78115099e7751be89a61b4b910ce601fca7286e0463dade94bab",
                "confirmation.bin": "e9ca35de925987945444c53db0573157f0b94cebb08a54c0002894f49c9c955f",
                "request-error.bin": "3cb9a45e7a00b99bdcd2a63480496c746e7b79f62818e688d8e3dc346e54a736",
                "failure-1.bin": "50c62c0fd03e1fe3abeb50f5783509bd15ed38fad1aa9955b899fabe25511a5e",
                "failure-2.bin": "0107af16cf59a0e78d80287a8bcb1151cd1dca18addad96adaaac44a8b25f3fa",
                "failure-3.bin": "bb2cbc73a4288bcf66e464b5d2e193d439ede3853e16983b9dd9163818c96f4e",
                "failure-4.bin": "cd97920665d16550e474b5cdd5f3dbb742abe0b2d540b32b1437b6f312dfcf7c",
                "failure-5.bin": "96944cbb04e6f0874e24fdb5d3e5a84d8d77c22863dcb6263500fb325ee9d63b",
                "failure-6.bin": "482b9c563515a58bd2165dd081f52ffd4c772d3d31119bfa4cb9483744d6237d",
            }
            for name, expected_hash in references.items():
                self.assertEqual(hashlib.sha256((tmp / name).read_bytes()).hexdigest(), expected_hash, name)


if __name__ == "__main__":
    unittest.main()
