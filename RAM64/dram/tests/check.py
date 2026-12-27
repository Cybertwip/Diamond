"""Offline checks on the exact two packaged ARM images. No hardware access."""
from contextlib import contextmanager, redirect_stdout
import hashlib
import io
import json
import mmap
import os
from pathlib import Path
import random
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

FW = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(FW))
from hyper import ROOT, info, ram64
import hyper
sys.path.insert(0, str(ROOT / "RAM64/tests"))
from test_pool import Mailbox
import memory_map

OUT = ROOT / "build/package/ram64/j36-ultra"
PAGE = 16384
CHUNK = ram64.CHUNK


@contextmanager
def boot(name):
    image = (OUT / (name + ".img")).read_bytes()
    length, start = struct.unpack_from("<II", image, 8)
    assert start == 0x80008000
    with tempfile.TemporaryDirectory(dir=ROOT / "build/stage") as folder:
        kernel = Path(folder) / "worker.bin"
        kernel.write_bytes(image[2560:2048+length])
        cmd = ["qemu-system-arm", "-M", "virt,memory-backend=ram", "-m", "2048M",
               "-object", "memory-backend-file,id=ram,mem-path=memory,size=2048M,share=on",
               "-cpu", "cortex-a7", "-display", "none", "-monitor", "none", "-serial", "none",
               "-device", f"loader,file={kernel},addr=0x80008000,force-raw=on",
               "-device", "loader,addr=0x80008004,cpu-num=0"]
        with (Path(folder) / "memory").open("w+b") as file:
            file.truncate(2 << 30)
            with mmap.mmap(file.fileno(), 0) as mem:
                guest = subprocess.Popen(cmd, cwd=folder, stderr=subprocess.PIPE)
                try:
                    node = ram64.Node(name, Mailbox(mem, guest), "mailbox")
                    try:
                        yield node, mem
                    finally:
                        node.close()
                finally:
                    guest.terminate()
                    guest.wait(timeout=5)
                    guest.stderr.close()


class Firmware(unittest.TestCase):
    def test_wifi_priority(self):
        # Exercise Diamond's real J36 menu and settings against our images.
        from test_panel import Panel
        for name in ("ram64.img", "dram.img"):
            with self.subTest(image=name):
                self.assertIn(b"&scale=1", (OUT / name).read_bytes(),
                              "rebuild with Diamond's J36 row-scale panel")
                Panel().check_c(1, "panel.c", OUT / name)
        # Its USB event-loop test uses paths relative to Diamond/RAM64.
        subprocess.run([sys.executable, "-B", "-m", "unittest",
                        "test_panel.Panel.test_protocol", "test_panel.Panel.test_wifi",
                        "test_panel.Panel.test_dns_sd", "test_usb.UsbFleet.test_idle_power",
                        "test_usb.UsbFleet.test_j36_interface_handoff", "test_dhcp.Dhcp.test_ethernet"],
                       cwd=ROOT / "RAM64", env=dict(os.environ, PYTHONPATH="tests"), check=True)

    def test_client(self):
        # Substitute only the byte transport. Use the CLI's real serial-mode
        # HELLO, framing, readback and live counters against the ARM worker.
        with boot("dram") as (node, _), tempfile.TemporaryDirectory() as tmp:
            def command(*args):
                output = io.StringIO()
                with patch.object(ram64, "Serial", return_value=node.link), \
                     patch.object(sys, "argv", ["hyper.py", "--port", "test", "--json", *args]), \
                     redirect_stdout(output):
                    hyper.main()
                return json.loads(output.getvalue())

            last = str(command("info")["logical_pages"]-1)
            source, copy = Path(tmp)/"page.bin", Path(tmp)/"copy.bin"
            source.write_bytes(bytes(range(256))*64)
            self.assertEqual(command("write", last, str(source))["mapped_bytes"], PAGE)
            self.assertEqual(command("read", last, str(copy))["compressed_pages"], 1)
            self.assertEqual(copy.read_bytes(), source.read_bytes())
            self.assertEqual(command("trim", last, "1")["used_bytes"], 0)
            self.assertIn("15.76 GiB", hyper.report(command("info")))
            source.write_bytes(struct.pack("<8f", *range(1, 9)).ljust(PAGE, b"\0"))
            command("write", "0", str(source))
            self.assertEqual(command("solve", "matmul", "0", "4", "4096", "2", "2", "2")["last_bytes"], 48)
            command("solve", "relu", "4096", "0", "8192", "2", "2")
            result = Path(tmp)/"result.bin"
            command("read", "2", str(result))
            self.assertEqual(struct.unpack_from("<4f", result.read_bytes()), (19, 22, 43, 50))
            self.assertEqual(command("trim", "0", "3")["used_bytes"], 0)

    def test_allocator(self):
        with tempfile.TemporaryDirectory(dir=ROOT / "build/stage") as tmp:
            exe = Path(tmp) / "store"
            flags = [os.getenv("CC", "cc"), "-O3", "-std=c11", "-Wall", "-Wextra", "-Werror",
                     "-fno-strict-aliasing", "-DPOOL_MIB=24", "-DBOARD=1", "-DRAM64_SMP",
                     "-I", FW / "tests", "-I", ROOT / "RAM64/firmware", "-I", FW,
                     FW / "tests/store.c", ROOT / "RAM64/firmware/worker.c", "-lm", "-o", exe]
            subprocess.run([*flags, "-DHYPER_TEST_SLOTS=66"], check=True)
            subprocess.run([exe], check=True)
            subprocess.run(flags, check=True)
            subprocess.run([exe], check=True)

    def test_flash_plans(self):
        def check(name, *args, ok=True):
            cmd = [ROOT / "flash", "j36-ultra", name, "--yes", "--reboot", "--dry-run", *args]
            p = subprocess.run(cmd, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            self.assertEqual(p.returncode == 0, ok, p.stdout)
            if ok:
                self.assertIn("Destination: BOOTIMG", p.stdout)
                self.assertIn("enabled after successful verification", p.stdout)
                self.assertIn("No device was opened", p.stdout)
                self.assertIn(hashlib.sha256((OUT / (name + ".img")).read_bytes()).hexdigest(), p.stdout)
            return p.stdout
        for name in ("ram64", "dram"):
            image = OUT / (name + ".img")
            self.assertIn("--image", check(name, ok=False))
            self.assertIn("--image", check(name, "--package", OUT, ok=False))
            self.assertIn("--package", check(name, "--package", OUT, "--image", image, ok=False))
            self.assertIn(str(image), check(name, "--image", image))
            check(name, "--image", image, "--verify", "--no-pre-read")
        self.assertIn("matching J36", check("dram", "--image", OUT / "ram64.img", ok=False))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "dram.img"
            data = bytearray((OUT / path.name).read_bytes())
            data[3000] ^= 1
            path.write_bytes(data)
            (path.parent / "dram.img.sha256").write_bytes((OUT / "dram.img.sha256").read_bytes())
            self.assertIn("mismatch", check("dram", "--image", path, ok=False))

    def test_baseline(self):
        with boot("ram64") as (node, _):
            self.assertEqual(node.words * 4, memory_map.pool_bytes(1))
            self.assertEqual(node.storage, 0)
            node.put(node.words - 1, b"TEST")
            self.assertEqual(node.get(node.words - 1, 1), b"TEST")
            with self.assertRaisesRegex(ValueError, "opcode"):
                info(node)

    def test_hyper(self):
        with boot("dram") as (node, mem):
            self.assertEqual(node.words, ram64.SCRATCH)
            memory = ram64.Memory([node])
            self.assertEqual(memory.words * 4, 16 * (memory_map.pool_bytes(1) - 3 * 2**20))
            self.assertEqual(info(node)["used_bytes"], 0)
            end = memory.words - CHUNK
            self.assertEqual(memory.read(end, CHUNK), bytes(PAGE))
            guards = [addr - 0x40000000 for lo, hi, _ in memory_map.RESERVED[1] +
                      [(0x8f000000, 0x8f020000, "smp")] for addr in (lo, hi-4)]
            for addr in guards:
                mem[addr:addr+4] = b"STOP"
            # High and low words share a physical representation until changed.
            sample = struct.pack("<32I", *range(32)) * 128
            memory.write(0, sample)
            memory.write(end, sample)
            first = info(node)
            self.assertEqual(first["shared_pages"], 1)
            self.assertEqual(first["compressed_pages"], 1)
            self.assertGreaterEqual(first["mapped_to_used_ratio"], 16)
            memory.write(end+3, b"\x00\xff\x80\x7f")
            self.assertEqual(memory.read(0, CHUNK), sample)
            self.assertEqual(memory.read(end, CHUNK), sample[:12]+b"\x00\xff\x80\x7f"+sample[16:])
            for i in range(1, 4):
                pos = i * (1 << 30) - 7
                memory.write(pos, sample)
                self.assertEqual(memory.read(pos, CHUNK), sample)
            # Trim the entire 16x window in one command.
            node.request("hyper_trim", b=0, n=memory.words)
            self.assertEqual(info(node)["used_bytes"], 0)
            self.assertEqual(memory.read(end, CHUNK), bytes(PAGE))
            rng = random.Random(6592)
            raw = rng.randbytes(PAGE)
            memory.write(0, raw)
            self.assertEqual(info(node)["raw_pages"], 1)
            self.assertEqual(memory.read(0, CHUNK), raw)
            memory.write(0, bytes(PAGE))
            self.assertEqual(info(node)["used_bytes"], 0)
            # Compute stays separate from compressed metadata and payload.
            memory.write(end, raw)
            node.put(0, ram64.encode([1, 2, 3, 4, 5, 6, 7, 8]))
            node.request("matmul", 0, 4, 8, 2, 2, 2)
            self.assertEqual(ram64.decode(node.get(8, 4)), [19, 22, 43, 50])
            self.assertEqual(memory.read(end, CHUNK), raw)
            for op, args in (("put", dict(a=node.words, data=b"FAIL")),
                             ("save", dict(a=node.words-1, n=2)),
                             ("load", dict(b=memory.words-1, n=2)),
                             ("save", dict(out=1, n=1)), ("save", dict(n=CHUNK+1)),
                             ("hyper_trim", dict(b=1, n=CHUNK))):
                with self.assertRaisesRegex(ValueError, "bounds|length"):
                    node.request(op, **args)
            for addr in guards:
                self.assertEqual(mem[addr:addr+4], b"STOP")
            print(f'\n{memory.words*4:,} logical bytes, verified last byte on ARM', flush=True)

    def test_adaptive(self):
        with boot("dram") as (node, mem):
            memory = ram64.Memory([node])
            count = 1024 * 1024
            end = memory.words - count
            # Both operands are above 4 GiB. Validate every output element,
            # and use the stored result as input without a host round trip.
            left, right = (1 << 30) + 9, (2 << 30) + 5
            a = struct.pack("<4f", 1, -2, 0, 4) * (count // 4)
            b = struct.pack("<4f", 4, 2, 3, -5) * (count // 4)
            memory.write(left, a)
            memory.write(right, b)
            node.put(0, b"KEEP")
            hyper.solve(node, "add", left, right, end, 1024, 1024)
            stats = info(node)
            self.assertTrue(stats["adaptive"])
            self.assertEqual((stats["active_bytes"], stats["last_bytes"], stats["peak_bytes"]),
                             (0, 12 << 20, 12 << 20))
            self.assertEqual(node.get(0, 1), b"KEEP")
            hyper.solve(node, "relu", end, 0, 0, 1024, 1024)
            self.assertEqual(memory.read(0, count), struct.pack("<4f",5,0,3,0) * (count // 4))
            self.assertEqual(memory.read(end, count), struct.pack("<4f",5,0,3,-1) * (count // 4))
            self.assertEqual(memory.read(left, count), a)
            self.assertEqual(memory.read(right, count), b)
            # Split a larger tensor automatically. The first band cannot
            # overwrite a later input, even when firmware sees only one band.
            with self.assertRaisesRegex(ValueError, "overlap"):
                hyper.solve(node, "relu", 0, 0, count, 1025, 1024)
            hyper.solve(node, "relu", 0, 0, 2*count, 1025, 1024)
            self.assertEqual(info(node)["jobs"], 4)
            for error, a0, out, m, n in (("bounds", end+1, 0, 1024, 1024),
                                         ("bounds", 0, end+1, 1024, 1024),
                                         ("overlap", 0, 1, 2, 2),
                                         ("shape", 0, end, 0xffffffff, 4096)):
                with self.assertRaisesRegex(ValueError, error):
                    node.request("hyper_add", a0, right, out, m, n)
            self.assertEqual(info(node)["active_bytes"], 0)
            print(f'\nARM FP32 scratch peak {stats["peak_bytes"]:,} bytes, released', flush=True)

    def test_adaptive_kernels(self):
        with boot("dram") as (node, _):
            memory = ram64.Memory([node])
            data = ram64.encode([1, -2, 3, 4, 5, -6, 7, 8])
            memory.write(0, data)
            for op in ram64.MATH:
                k = 2 if op == "matmul" else 0
                node.put(0, data)
                node.request(op, 0, 4, 8, 2, 2, k)
                expected = node.get(8, 4)
                hyper.solve(node, op, 0, 4, CHUNK-2, 2, 2, k)
                self.assertEqual(memory.read(CHUNK-2, 4), expected, op)
            self.assertEqual(memory.read(0, 8), data)
            self.assertEqual(info(node)["jobs"], len(ram64.MATH))

    def test_physical_banks(self):
        # Skip empty slots in the emulator's backing file to exercise every
        # reserved gap with the production ARM code and a handful of writes.
        with boot("dram") as (node, mem):
            stats = info(node)
            memory = ram64.Memory([node])
            base = memory_map.POOL_START - 0x40000000 + stats["scratch_bytes"]
            frontier = base + 4 * (stats["logical_pages"] + (1 << 18) + 1)
            banks = [(memory_map.POOL_START + (9 << 20), memory_map.POOL_START + (24 << 20)),
                     *memory_map.extension(1)]
            edges = [addr-0x40000000 for lo, hi, _ in memory_map.RESERVED[1] +
                     [(0x8f000000, 0x8f020000, "smp")] for addr in (lo, hi-4)]
            for at in edges:
                mem[at:at+4] = b"KEEP"
            rng = random.Random(1066)
            slots, pages = 0, []
            for i, (lo, hi) in enumerate(banks):
                slots += (hi-lo)//512
                # A raw page uses 33 slots. End the final one at 0xc0000000.
                start = slots - (33 if i == len(banks)-1 else 1)
                struct.pack_into("<I", mem, frontier, start)
                data = rng.randbytes(PAGE)
                pages.append(data)
                memory.write(i*CHUNK, data)
                self.assertEqual(struct.unpack_from("<I", mem, frontier)[0], start+33)
                if i < len(banks)-1:
                    addr = banks[i+1][0] - 0x40000000
                    self.assertEqual(mem[addr+4:addr+8], data[492:496])
            for i, data in enumerate(pages):
                self.assertEqual(memory.read(i*CHUNK, CHUNK), data)
            for at in edges:
                self.assertEqual(mem[at:at+4], b"KEEP")


if __name__ == "__main__":
    unittest.main(verbosity=2)
