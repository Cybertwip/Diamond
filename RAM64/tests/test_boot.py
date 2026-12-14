"""Offline packaging and cold-start checks. No flasher or USB access."""
import hashlib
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
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"host"))
from ram64 import BOARDS, CHUNK, DIM, HEADER, MAGIC, OUT
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import memory_map

@unittest.skipUnless(shutil.which("qemu-system-arm"),"QEMU unavailable")
class ColdBoot(unittest.TestCase):
    folder = OUT
    def boot(self, payload, board, words, expected, uart, display=None, j36=False):
        # Only the fixed-address physical USB entry enables the extra banks.
        advertised = memory_map.pool_bytes(board)//4 if display or j36 else words
        # QEMU virt starts RAM at 0x40000000. Use only a private mapped
        # backing file to observe the actual first entry in the packed code.
        with tempfile.TemporaryDirectory(prefix="ram64-boot-") as directory:
            tmp = Path(directory)
            (tmp/"payload").write_bytes(payload)
            with (tmp/"memory").open("w+b") as file:
                # Map physical handoff and display addresses as guest RAM.
                size = 1104 if display or j36 else 64
                entry = 0x80008000 if display or j36 else 0x40410000
                at = entry-0x40000000+65536
                end = at+16512+4*words
                file.truncate(size<<20)
                if j36:
                    file.seek(end-4)
                    file.write(b"lastSTOP")
                    file.flush()
                with mmap.mmap(file.fileno(),0,access=mmap.ACCESS_READ) as mem:
                    args = ["qemu-system-arm","-M","virt,memory-backend=ram","-m",f"{size}M",
                            "-object",f"memory-backend-file,id=ram,mem-path=memory,size={size}M,share=on",
                            "-cpu","cortex-a7" if j36 else "cortex-a15","-display","none","-monitor","none","-serial","none",
                            "-device",f"loader,file=payload,addr={entry:#x},force-raw=on,cpu-num=0"]
                    if display:
                        (tmp/"frame").write_bytes(display[0])
                        args += ["-device","loader,file=frame,addr=0x83000000,force-raw=on"]
                    guest = subprocess.Popen(args,cwd=tmp,stderr=subprocess.PIPE)
                    try:
                        deadline = time.monotonic()+6
                        while mem[at] != 1:
                            if guest.poll() is not None:
                                self.fail(guest.stderr.read().decode())
                            self.assertLess(time.monotonic(),deadline,"no READY from mailbox entry")
                            time.sleep(.01)
                        start = at + 12
                        message = mem[start:start+HEADER.size+8]
                        *fields, crc = HEADER.unpack_from(message)
                        # UART starts receiving into frame immediately. QEMU virt
                        # does not model MT6592 MMIO, only inspect stable state.
                        self.assertEqual(struct.unpack_from("<I",mem,at+4)[0],1)
                        if not uart:
                            self.assertEqual(fields,[MAGIC,0,0,0,advertised,board,1,CHUNK,DIM,2])
                            self.assertEqual(crc,zlib.crc32(message[:40]+bytes(12)))
                            self.assertEqual(message[-8:],bytes(8))
                        values = [x for row in expected for x in row]
                        self.assertEqual(list(struct.unpack_from(f"<{len(values)}f",mem,at+16512)),values)
                        if j36:
                            # QEMU has no MT6592 clock controller. The clock
                            # failure path must finish clearing RAM and keep
                            # the diagnostic diamond visible in the mailbox.
                            self.assertEqual(mem[end-4:end+4],bytes(4)+b"STOP")
                            base = 0x82700000-0x40000000
                            def pixel(x,y):
                                return struct.unpack_from("<I",mem,base+(640*y+x)*4)[0]
                            self.assertEqual(pixel(320,240),0xff58e0bf)
                            self.assertEqual(pixel(0,0),0xff0b1918)
                            self.assertEqual(pixel(266,360),0xff8bf9d7)
                        if display:
                            # The physical USB path starts after READY. QEMU virt
                            # has no Qualcomm clock controller, so the first
                            # indicator must latch and stay at USB 01.
                            while True:
                                frame = mem[0x43000000:0x43000000+len(display[1])]
                                if frame == display[1] or time.monotonic()>=deadline:
                                    break
                                time.sleep(.01)
                            self.assertEqual(hashlib.sha256(frame).digest(),hashlib.sha256(display[1]).digest())
                    finally:
                        guest.terminate()
                        guest.wait(timeout=3)
                        guest.stderr.close()

    def test_containers(self):
        for i,name in enumerate(BOARDS,1):
            with self.subTest(board=name):
                folder = self.folder/name
                if not (folder/"boot.img").exists():
                    self.skipTest("build with --pack to test containers")
                info = json.loads((folder/"image.json").read_text())
                if "boot_sha256" not in info:
                    self.skipTest("last build did not include --pack")
                image = (folder/"boot.img").read_bytes()
                self.assertEqual(hashlib.sha256(image).hexdigest(), info["boot_sha256"])
                self.assertEqual(image[:8],b"ANDROID!")
                ks,ka,rs,ra,second,_,tags,page,dt,_ = struct.unpack_from("<10I",image,8)
                self.assertEqual(ka,0x8000 if i==3 else 0x80008000)
                self.assertEqual((page,second,tags),(2048,0,ka-0x7f00))
                self.assertLess(ka+65536+0x5000+info["initial_ram_bytes"],ra)
                self.assertEqual(bool(dt),i==2)
                part = image[page:page+ks]
                offset = page + (ks+page-1)//page*page
                rd = image[offset:offset+rs]
                if i == 1:
                    self.assertEqual(image[48:64],b"j36-ultra".ljust(16,b"\0"))
                    self.assertIn(b"rdinit=/init",image[64:576].split(b"\0")[0].split())
                    digest = hashlib.sha1()
                    for data in (part,rd,b""):
                        digest.update(data+struct.pack("<I",len(data)))
                    self.assertEqual(image[576:596],digest.digest())
                    for data,label in ((part,b"KERNEL"),(rd,b"ROOTFS")):
                        self.assertEqual(struct.unpack_from("<II",data),(0x58881688,len(data)-512))
                        self.assertEqual(data[8:40],label.ljust(32,b"\0"))
                    part,rd = part[512:],rd[512:]
                if i != 3:
                    rd = zlib.decompress(rd,31)
                self.assertTrue(rd.startswith(b"070701"))
                self.assertIn(b"TRAILER!!!",rd)
                self.assertNotIn(b"/init",rd)
                self.assertEqual(part,(folder/"worker.bin").read_bytes())
                if info["entry"]!="uart0":
                    self.assertEqual(info["entry"],"usb-cdc")
                    self.assertEqual(part[60:64],b"CDC1")
                self.assertEqual(hashlib.sha256(part).hexdigest(),info["sha256"])
                self.assertEqual(struct.unpack_from("<3I",part,36),(0x016f2818,0,len(part)))
                self.assertEqual(struct.unpack_from("<I",part,56)[0],info["ram_bytes"])
                args = (part,i,info["initial_ram_bytes"]//4,info["expected"],info["entry"]=="uart0")
                self.boot(*args)
                if i == 1 and info["entry"]=="usb-cdc":
                    self.boot(*args,j36=True)
                prior = OUT.parent/"package/arm/alcatel-pixi7/splash.img"
                if i == 2 and prior.exists():
                    pixels = prior.read_bytes()[512:512+600*1024*3]
                    splash = (folder/"splash.img").read_bytes()
                    self.assertEqual(hashlib.sha256(splash).hexdigest(),info["splash_sha256"])
                    self.assertEqual(splash[:16],struct.pack("<8sII",b"SPLASH!!",600,1024))
                    self.assertEqual(len(splash),512+600*1024*3)
                    self.assertEqual(splash[512+3*(512*600+300):][:3],bytes.fromhex("c8ef5a"))
                    expected = splash[512:]
                    if info["entry"]=="usb-cdc":
                        self.assertEqual(subprocess.check_output([folder/"render","0"]),expected)
                        marked = subprocess.check_output([folder/"render","1"])
                        self.assertNotEqual(marked,expected)
                        self.boot(*args,display=(expected,marked))
                        expected = marked
                    if zlib.crc32(pixels) == info["prior_splash_crc"]:
                        self.boot(*args,display=(pixels,expected))
                        prefix = bytes([0x55])*0x200200
                        guard = bytes([0xaa])*512
                        self.boot(*args,display=(prefix+pixels+guard,prefix+expected+guard))
                        # An extra copy in the reservation is ambiguous.
                        both = pixels+guard+splash[512:]
                        self.boot(*args,display=(both,both))
                    other = bytes([pixels[0]^1])+pixels[1:]
                    self.boot(*args,display=(other,other))


if __name__ == "__main__":
    if not shutil.which("qemu-system-arm"):
        raise SystemExit("release verification requires qemu-system-arm")
    ColdBoot.folder = OUT/"flash"
    unittest.main()
