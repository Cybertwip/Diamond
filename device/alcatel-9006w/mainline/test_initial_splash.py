# SPDX-License-Identifier: GPL-2.0-only
"""Execute the production native splash copy on bounded host buffers."""
import importlib.util
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
import splash_asset
import kernel_products
import bootlog_build


class InitialSplashTests(unittest.TestCase):
    def test_generated_raw_deflate_is_the_exact_validated_native_rgb(self):
        header = splash_asset.header()
        payload = bytes(int(value, 16) for value in re.findall(r"0x([0-9a-f]{2})", header))
        self.assertEqual(zlib.decompress(payload, -15), zlib.decompress(splash_asset.ASSET.read_bytes()))

    def test_truncated_trailing_and_wrong_sized_streams_are_rejected(self):
        original = splash_asset.ASSET.read_bytes()
        with tempfile.TemporaryDirectory() as temporary:
            asset = Path(temporary) / "asset.zlib"
            for data in [original[:-1], original+b"trailer", zlib.compress(b"short"),
                         zlib.compress(bytes(splash_asset.RGB_BYTES+1))]:
                asset.write_bytes(data)
                with patch.object(splash_asset, "ASSET", asset), self.assertRaises((ValueError, zlib.error)):
                    splash_asset.header()

    def test_actual_copy_preserves_measured_stride_padding_guards_and_rejects_bad_bounds(self):
        compiler = shlex.split(os.environ.get("CC", "cc"))
        if not shutil.which(compiler[0]):
            self.skipTest("C compiler unavailable")
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            rgb = directory / "native.rgb"
            rgb.write_bytes(zlib.decompress(splash_asset.ASSET.read_bytes()))
            source = directory / "copy.c"
            source.write_text(r'''
#include <assert.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "''' + str(HERE / "diamond-pixi7-splash-pixels.h") + r'''"
enum { STRIDE=2432, GUARD=257, BYTES=STRIDE*1024 };
static unsigned char buffer[BYTES+2*GUARD], rgb[DIAMOND_SPLASH_RGB_BYTES];
static void unchanged(void) {
    unsigned long i;
    for (i=0;i<sizeof(buffer);i++) assert(buffer[i]==0xa5);
}
int main(int argc, char **argv) {
    unsigned long x,y,i;
    unsigned char *target=buffer+GUARD;
    FILE *input;
    assert(argc==2); input=fopen(argv[1],"rb"); assert(input);
    assert(fread(rgb,1,sizeof(rgb),input)==sizeof(rgb)); assert(fgetc(input)==EOF); fclose(input);
    memset(buffer,0xa5,sizeof(buffer));
    assert(diamond_splash_copy(target,BYTES,STRIDE,rgb,sizeof(rgb))==0);
    for(i=0;i<GUARD;i++) assert(buffer[i]==0xa5 && buffer[GUARD+BYTES+i]==0xa5);
    for(y=0;y<1024;y++) {
        for(x=0;x<600;x++) {
            unsigned long at=y*STRIDE+4*x, source=(y*600+x)*3;
            assert(target[at]==rgb[source+2] && target[at+1]==rgb[source+1]);
            assert(target[at+2]==rgb[source] && target[at+3]==255);
        }
        for(x=2400;x<STRIDE;x++) assert(target[y*STRIDE+x]==0xa5);
    }
    memset(buffer,0xa5,sizeof(buffer));
    assert(diamond_splash_copy(target,BYTES-1,STRIDE,rgb,sizeof(rgb))<0); unchanged();
    assert(diamond_splash_copy(target,BYTES,2399,rgb,sizeof(rgb))<0); unchanged();
    assert(diamond_splash_copy(target,BYTES,ULONG_MAX,rgb,sizeof(rgb))<0); unchanged();
    assert(diamond_splash_copy(target,BYTES,STRIDE,rgb,sizeof(rgb)-1)<0); unchanged();
    assert(diamond_splash_copy(target,BYTES,STRIDE,NULL,sizeof(rgb))<0); unchanged();
    assert(diamond_splash_copy(NULL,BYTES,STRIDE,rgb,sizeof(rgb))<0); unchanged();
    return 0;
}
''')
            binary = directory / "copy"
            built = subprocess.run(compiler+["-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", str(source), "-o", str(binary)],
                                   capture_output=True, text=True, timeout=60)
            self.assertEqual(built.returncode, 0, built.stderr)
            tested = subprocess.run([str(binary), str(rgb)], capture_output=True, text=True, timeout=15)
            self.assertEqual(tested.returncode, 0, tested.stdout+tested.stderr)

    def test_warm_decode_is_consumed_once_without_redecoding_under_guard(self):
        compiler = shlex.split(os.environ.get("CC", "cc"))
        if not shutil.which(compiler[0]):
            self.skipTest("C compiler unavailable")
        production = (HERE / "diamond-pixi7-splash.c").read_text()
        cache = production[production.index("static DEFINE_MUTEX("):
                           production.index("int diamond_pixi7_splash_guard(")]
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            c_source = directory / "cache.c"
            c_source.write_text(r'''#include <assert.h>
#include <stdbool.h>
#include <stdlib.h>
#define DIAMOND_SPLASH_RGB_BYTES 96
#define GFP_KERNEL 0
#define DEFINE_MUTEX(name) int name
static const unsigned char diamond_pixi7_splash_deflate[] = {23};
static int inflate_calls, live_allocations;
static bool result_ok = true;
static void mutex_lock(int *m) { assert((*m)++ == 0); }
static void mutex_unlock(int *m) { assert((*m)-- == 1); }
static void *kvmalloc(int size, int flags) {
    assert(!flags && size==DIAMOND_SPLASH_RGB_BYTES); live_allocations++; return malloc(size);
}
static void kvfree(void *p) { if (p) live_allocations--; free(p); }
static int zlib_inflate_blob(void *p, int bytes, const unsigned char *blob, int size) {
    unsigned char *rgb = p;
    assert(bytes==DIAMOND_SPLASH_RGB_BYTES && *blob==23 && size==1);
    inflate_calls++;
    rgb[0]=42;
    return result_ok?bytes:-1;
}
''' + cache + r'''int main(void) {
    unsigned char *rgb;
    diamond_splash_predecode_once();
    assert(inflate_calls==1 && live_allocations==1);
    diamond_splash_predecode_once(); // Reentry through MDP5.
    assert(inflate_calls==1 && live_allocations==1);
    rgb=diamond_splash_take_decoded();
    assert(rgb && rgb[0]==42 && !diamond_splash_take_decoded());
    kvfree(rgb);
    diamond_splash_predecode_once();
    assert(inflate_calls==1 && !live_allocations);
    result_ok=false;
    assert(!diamond_splash_decode() && inflate_calls==2 && !live_allocations);
    return 0;
}
''')
            exe = directory / "cache"
            subprocess.run(compiler + ["-std=c11", "-Wall", "-Wextra", "-Werror", str(c_source),
                                       "-o", str(exe)], check=True)
            subprocess.run([str(exe)], check=True)

    def test_import_gate_requires_artwork_decoder_and_rejects_text_console(self):
        baseline = {symbol: "y" for symbol in kernel_products.MAINLINE_RUNTIME_REQUIRED}
        kernel_products.validate_mainline_runtime(baseline)
        for symbol in ["CONFIG_DRM_DIAMOND_PIXI7_SPLASH", "CONFIG_ZLIB_INFLATE"]:
            for value in [None, "n", "m"]:
                config = dict(baseline)
                if value is None: config.pop(symbol)
                else: config[symbol] = value
                with self.subTest(symbol=symbol, value=value), self.assertRaisesRegex(ValueError, symbol):
                    kernel_products.validate_mainline_runtime(config)
        config = dict(baseline, CONFIG_FRAMEBUFFER_CONSOLE="y")
        with self.assertRaisesRegex(ValueError, "CONFIG_FRAMEBUFFER_CONSOLE"):
            kernel_products.validate_mainline_runtime(config)

    def test_automatic_boot_logging_removes_verbose_kernel_flags_and_keeps_init_arguments(self):
        source = "console=tty0 initcall_debug ignore_loglevel printk.time=0 log_buf_len=64K -- initcall_debug=0 ignore_loglevel=0"
        result, identifier = bootlog_build.command_line(source, automatic=True, compiled_logger=True)
        kernel, init = result.split(" -- ")
        self.assertNotIn("initcall_debug", kernel)
        self.assertNotIn("ignore_loglevel", kernel)
        self.assertIn("console=tty0", kernel)
        self.assertIn("printk.time=1", kernel)
        self.assertIn("log_buf_len=1M", kernel)
        self.assertIn("diamond.bootlog_id="+identifier, kernel)
        self.assertEqual(init, "initcall_debug=0 ignore_loglevel=0")


if __name__ == "__main__":
    unittest.main()
