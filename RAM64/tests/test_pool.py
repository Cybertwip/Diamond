"""Exercise the actual USB boot binaries via the QEMU fallback mailbox."""
import json
import mmap
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT/"host")]
import memory_map as layout
import ram64


class Mailbox:
    # QEMU virt's guest DRAM begins at 0x40000000.
    at = 0x80018000 - 0x40000000

    def __init__(self, mem, guest):
        self.mem = mem
        self.guest = guest
        self.wait()

    def wait(self):
        deadline = time.monotonic()+8
        while self.mem[self.at] != 1:
            if self.guest.poll() is not None:
                raise RuntimeError(self.guest.stderr.read().decode())
            if time.monotonic() >= deadline:
                raise TimeoutError("mailbox did not become ready")
            time.sleep(.001)

    def write(self, packet):
        self.cursor = self.at+12
        self.mem[self.cursor:self.cursor+len(packet)] = packet
        struct.pack_into("<I", self.mem, self.at, 2)
        self.wait()
        # Pixi reports boot READY before trying the USB clock. If its
        # fallback republishes READY over the first HELLO doorbell, ring
        # once more after the controller has released the mailbox.
        if (ram64.HEADER.unpack_from(packet)[2] == 0 and
                self.mem[self.cursor:self.cursor+len(packet)] == packet):
            struct.pack_into("<I", self.mem, self.at, 2)
            self.wait()
        return len(packet)

    def read(self, length):
        start = self.cursor
        self.cursor += length
        return self.mem[start:self.cursor]

    def close(self):
        pass


class PhysicalPool(unittest.TestCase):
    def test_capacity(self):
        for board, expected in [(1,1061814272), (2,947650560), (3,12<<20)]:
            self.assertEqual(layout.pool_bytes(board),expected)
            cursor = layout.POOL_START + (layout.INITIAL_MIB[board-1]<<20)
            for a,b in layout.extension(board):
                self.assertTrue(cursor <= a < b <= 0xc0000000)
                self.assertEqual((a|b)%layout.PAGE,0)
                for lo,hi,name in layout.RESERVED[board]:
                    self.assertTrue(b <= lo or hi <= a,name)
                cursor = b

    @unittest.skipUnless(shutil.which("qemu-system-arm"),"QEMU unavailable")
    def test_mapped_firmware(self):
        for board in (1,2):
            name = ram64.BOARDS[board-1]
            folder = ram64.OUT/"flash"/name
            if not (folder/"worker.bin").exists():
                self.skipTest("build release firmware first")
            with self.subTest(board=name), tempfile.TemporaryDirectory() as tmp:
                info = json.loads((folder/"image.json").read_text())
                self.assertEqual(info["ram_bytes"],layout.pool_bytes(board))
                args = ["qemu-system-arm","-M","virt,memory-backend=ram","-m","2048M",
                        "-object","memory-backend-file,id=ram,mem-path=memory,size=2048M,share=on",
                        "-cpu","cortex-a7" if board==1 else "cortex-a15",
                        "-display","none","-monitor","none","-serial","none",
                        "-device",f"loader,file={folder/'worker.bin'},addr=0x80008000,force-raw=on,cpu-num=0"]
                with (Path(tmp)/"memory").open("w+b") as f:
                    f.truncate(2<<30)
                    with mmap.mmap(f.fileno(),0) as mem:
                        guest = subprocess.Popen(args,cwd=tmp,stderr=subprocess.PIPE)
                        try:
                            node = ram64.Node(name,Mailbox(mem,guest),"mailbox")
                            self.assertEqual(node.board,board)
                            self.assertEqual(node.words*4,info["ram_bytes"])
                            self.exercise(node,mem,board)
                        finally:
                            guest.terminate()
                            guest.wait(timeout=5)
                            guest.stderr.close()

    def exercise(self,node,mem,board):
        # Mark both edges of each reserved region after the display latches.
        guards = [addr-0x40000000 for lo,hi,_ in layout.RESERVED[board] for addr in (lo,hi-4)]
        for at in guards:
            mem[at:at+4] = b"STOP"
        counts = []
        pos = layout.INITIAL_MIB[board-1]<<18
        for lo,hi in layout.extension(board):
            counts.append(pos)
            base = lo-0x40000000
            mem[base:base+8] = b"old data"
            # First contact is a partial write across a bank boundary.
            node.put(pos-1,ram64.encode([3,4]))
            self.assertEqual(ram64.decode(node.get(pos-1,3)),[3,4,0])
            self.assertEqual(mem[base:base+8],ram64.encode([4,0]))
            node.request("zero",pos-1,n=2)
            self.assertEqual(node.get(pos-1,2),bytes(8))
            pos += (hi-lo)//4
            node.put(pos-1,ram64.encode([17]))
            end = hi-0x40000000
            self.assertEqual(mem[end-4:end],ram64.encode([17]))
        self.assertEqual(pos,node.words)
        self.assertEqual(ram64.decode(node.get(pos-1,1)),[17])
        for op in ("get","zero"):
            with self.assertRaisesRegex(ValueError,"bounds"):
                node.request(op,pos-1,n=2)
        with self.assertRaisesRegex(ValueError,"bounds"):
            node.request("put",0xffffffff,data=bytes(4))
        # All three tensors straddle different protected gaps, mid-row.
        a,b,c = [offset-1 for offset in counts[:3]]
        node.put(a,ram64.encode([1,2,3,4]))
        node.put(b,ram64.encode([5,6,7,8]))
        node.request("matmul",a,b,c,2,2,2)
        self.assertEqual(ram64.decode(node.get(c,4)),[19,22,43,50])
        node.request("add",a,b,c,2,2)
        self.assertEqual(ram64.decode(node.get(c,4)),[6,8,10,12])
        node.request("relu",a,0,c,2,2)
        self.assertEqual(ram64.decode(node.get(c,4)),[1,2,3,4])
        node.request("zero",counts[0],n=pos-counts[0])
        self.assertEqual(node.get(pos-1,1),bytes(4))
        self.assertEqual(node.get(counts[0],4),bytes(16))
        for at in guards:
            self.assertEqual(mem[at:at+4],b"STOP",hex(at+0x40000000))


if __name__ == "__main__":
    unittest.main()
