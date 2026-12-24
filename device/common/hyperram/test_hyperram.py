# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Exercise the actual zcomp callbacks with host memory and a mock Linux ABI."""
from pathlib import Path
import subprocess
import tempfile
import unittest

from install import install


class HyperRAM(unittest.TestCase):
    def test_native_disk_does_not_depend_on_zram(self):
        with tempfile.TemporaryDirectory() as tmp:
            block = Path(tmp) / "drivers/block"
            block.mkdir(parents=True)
            (block / "Kconfig").write_text("config BLK_DEV\n")
            (block / "Makefile").write_text("# block drivers\n")
            driver = block / "diamond_ram64.c"
            driver.write_text("another driver")
            with self.assertRaisesRegex(ValueError, "unrelated file"):
                install(tmp)
            self.assertEqual(driver.read_text(), "another driver")
            driver.unlink()
            result = install(tmp)
            self.assertEqual(len(result), 4)
            self.assertEqual(result, install(tmp))
            self.assertIn("CONFIG_DIAMOND_RAM64", (block / "Makefile").read_text())
            self.assertFalse((block / "zram").exists())

    def test_overlay_and_packets(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "drivers/block/zram"
            folder.mkdir(parents=True)
            (folder.parent / "Kconfig").write_text("config BLK_DEV\n")
            (folder.parent / "Makefile").write_text("obj-$(CONFIG_ZRAM) += zram/\n")
            (folder / "linux").mkdir()
            for header in ("slab.h", "string.h", "kernel.h"):
                (folder / "linux" / header).touch()
            (folder / "Makefile").write_text("zram-y := zcomp.o zram_drv.o\n")
            (folder / "zcomp.c").write_text("static const struct zcomp_ops *backends[] = {\n};\n")
            (folder / "zcomp.h").write_text("""
#include <errno.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
typedef uint32_t u32;
typedef uint16_t u16;
#define kmalloc_array(n,s,flags) malloc((n)*(s))
#define kfree free
struct zcomp_ctx { void *context; };
struct zcomp_params { size_t dict_sz; };
struct zcomp_req { const unsigned char *src; const size_t src_len; unsigned char *dst; size_t dst_len; };
struct zcomp_ops {
    const char *name;
    int (*setup_params)(struct zcomp_params *);
    void (*release_params)(struct zcomp_params *);
    int (*create_ctx)(struct zcomp_params *, struct zcomp_ctx *);
    void (*destroy_ctx)(struct zcomp_ctx *);
    int (*compress)(struct zcomp_params *, struct zcomp_ctx *, struct zcomp_req *);
    int (*decompress)(struct zcomp_params *, struct zcomp_ctx *, struct zcomp_req *);
};
""")
            installed = install(root)
            self.assertIn("config DIAMOND_RAM64", (folder.parent / "Kconfig").read_text())
            self.assertIn("obj-$(CONFIG_DIAMOND_RAM64) += diamond_ram64.o",
                          (folder.parent / "Makefile").read_text())
            for name in ("diamond_ram64.c", "ram64_codec.h"):
                self.assertEqual((folder.parent / name).read_bytes(), Path(__file__).with_name(name).read_bytes())
            stamp = (folder / "zcomp.c").stat().st_mtime_ns
            self.assertEqual(install(root), installed)
            self.assertEqual(stamp, (folder / "zcomp.c").stat().st_mtime_ns)
            (folder / "exercise.c").write_text("""
#include <assert.h>
#include "backend_hyperram.c"
#include "zcomp.c"
int main(void) {
    const struct zcomp_ops *ops = backends[0];
    struct zcomp_ctx ctx = {0};
    struct zcomp_params params = {0};
    u32 src[16384], encoded[16384], dst[16384];
    assert(!ops->setup_params(&params));
    assert(!ops->create_ctx(&params, &ctx));
    for (unsigned words=1024; words<=16384; words*=4) {
        for (unsigned test=0; test<100; test++) {
            for (unsigned i=0; i<words; i++)
                src[i] = test==0 ? 0x06050403 : test==1 ? i : i%100<test ? rand() : i%7;
            struct zcomp_req enc = {(void *)src, words*4, (void *)encoded, words*4};
            assert(!ops->compress(&params, &ctx, &enc));
            if (!test)
                assert(enc.dst_len==12 && encoded[0]==1 && encoded[1]==src[0] &&
                    encoded[2]==65536+words-1);
            if (test==1) assert(enc.dst_len==words*4);
            if (enc.dst_len==words*4) continue;
            struct zcomp_req dec = {(void *)encoded, enc.dst_len, (void *)dst, words*4};
            assert(!ops->decompress(&params, &ctx, &dec));
            assert(!memcmp(src, dst, words*4));
            encoded[0]=0x10001;
            assert(ops->decompress(&params, &ctx, &dec)==-EINVAL);
            encoded[0]=0;
            assert(ops->decompress(&params, &ctx, &dec)==-EINVAL);
        }
    }
    ops->destroy_ctx(&ctx);
    ops->release_params(&params);
}
""")
            subprocess.run(["cc", "-std=c11", "-Wall", "-Werror", "-I.", "exercise.c",
                            "-o", "exercise"], cwd=folder, check=True)
            subprocess.run(["./exercise"], cwd=folder, check=True)


if __name__ == "__main__":
    unittest.main()
