# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Exercise the J36 DHCP hook and the radio FIFO without changing host interfaces."""
from pathlib import Path
import os
import subprocess
import tempfile
import unittest

BOARD = Path(__file__).resolve().parents[1]


class Links(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.binary = self.root / "test"

    def compile(self, source, *flags):
        subprocess.run(["cc", "-O2", "-Wall", "-Wextra", "-Werror", *flags,
                        "-x", "c", "-", "-o", self.binary],
                       input=source, text=True, check=True)

    def test_wifi_and_wired_renew_and_disconnect_independently(self):
        run = self.root / "run/diamond-wifi"
        run.mkdir(parents=True)
        resolver = self.root / "etc/resolv.conf"
        resolver.parent.mkdir()
        self.compile((BOARD / "tools/dhcp-hook.c").read_text(),
                     f'-DDIAMOND_DHCP_ROOT="{self.root}"')

        def hook(interface, reason, servers="", addr="192.0.2.20"):
            return subprocess.run([self.binary], check=True,
                                  env=dict(os.environ, interface=interface, reason=reason,
                                           new_ip_address=addr, new_domain_name_servers=servers))

        hook("wlan0", "BOUND", "192.0.2.1 invalid")
        hook("eth0", "BOUND", "198.51.100.2", "198.51.100.3")
        hook("wlan0", "RENEW", "192.0.2.2")
        self.assertEqual(resolver.read_text(), "nameserver 198.51.100.2\n")
        self.assertEqual((run / "lease").read_text().strip(), "192.0.2.20")
        self.assertEqual((run / "ethernet").read_text().strip(), "198.51.100.3")
        hook("wlan0", "EXPIRE")
        self.assertEqual(resolver.read_text(), "nameserver 198.51.100.2\n")
        hook("wlan0", "REBIND", "192.0.2.1 192.0.2.2")
        hook("eth0", "RENEW", "")
        fallback = "nameserver 192.0.2.1\nnameserver 192.0.2.2\n"
        self.assertEqual(resolver.read_text(), fallback)
        hook("eth0", "RENEW", "198.51.100.2")
        with self.assertRaises(subprocess.CalledProcessError):
            hook("eth0", "BOUND", "198.51.100.9", "invalid")
        self.assertEqual(resolver.read_text(), "nameserver 198.51.100.2\n")
        hook("eth0", "NOCARRIER")
        self.assertFalse((run / "ethernet").exists())
        hook("eth1", "BOUND", "192.0.2.9")
        self.assertEqual(resolver.read_text(), fallback)
        hook("wlan0", "STOP")
        self.assertFalse(resolver.exists())

    def test_wifi_fifo_drains_even_on_short_and_unaligned_buffers(self):
        hif = (BOARD / "linux/j36_mt6592_wifi_hif.c").read_text()

        def function(start):
            pos = hif.index(start)
            return hif[pos:hif.index("\n}", pos) + 2] + "\n"

        self.compile(r"""
#include <assert.h>
#include <stdint.h>
#include <string.h>
#include <errno.h>
typedef uint32_t u32;
typedef uint8_t u8;
#define ALIGN(n,a) (((n)+(a)-1)&~((a)-1))
#define min(x,y) ((x)<(y)?(x):(y))
struct j36_wifi { u32 fifo[1024], n; };
static void j36_hif_configure_transfer(struct j36_wifi *w, u32 target, u32 size) {
    assert(target == 9 && size <= sizeof(w->fifo)); w->n = 0;
}
static void j36_hif_write(struct j36_wifi *w, u32 port, u32 v) {
    assert(port == 3 && w->n < 1024); w->fifo[w->n++] = v;
}
static u32 j36_hif_read(struct j36_wifi *w, u32 port) {
    assert(port == 3 && w->n < 1024); return w->fifo[w->n++];
}
""" + function("static void j36_put_le32(") + function("static u32 j36_get_le32(")
                     + function("static void j36_hif_write_port(")
                     + function("static int j36_hif_read_port(") + r"""
int main(void) {
    struct j36_wifi w = {0};
    u8 in[4104], out[4104];
    for (unsigned i = 0; i < sizeof in; i++) in[i] = (i * 13 + 17) & 255;
    for (u32 size = 0; size <= 4096; size++) {
        const u8 *p = in + size % 4;
        j36_hif_write_port(&w, 3, 9, p, size);
        assert(w.n == (size + 3) / 4);
        for (u32 i = 0; i < w.n * 4; ++i)
            assert((u8)(w.fifo[i / 4] >> ((i % 4) * 8)) == (i < size ? p[i] : 0));
        const u32 limits[] = {0, size / 2, size ? size - 1 : 0, size, size + 3};
        for (u32 i = 0; i < 5; ++i) {
            u32 cap = limits[i], used = min(cap, size);
            memset(out, 0xa5, sizeof out);
            int result = j36_hif_read_port(&w, 3, 9, out + 1, size, cap);
            assert(result == (size <= cap ? 0 : -EMSGSIZE));
            assert(w.n == (size + 3) / 4);
            assert(!memcmp(p, out + 1, used) && out[0] == 0xa5 && out[used + 1] == 0xa5);
        }
    }
    return 0;
}
""")
        subprocess.run([self.binary], check=True, timeout=10)


if __name__ == "__main__":
    unittest.main()
