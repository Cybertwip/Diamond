"""Pixi charger handoff tests. No hardware ports or flasher required."""
import mmap
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT.parent / "build/stage/ram64"


class PixiPark(unittest.TestCase):
    def test_policy(self):
        with tempfile.TemporaryDirectory() as folder:
            exe=Path(folder)/"park"
            subprocess.run(["cc","-std=gnu11","-Wall","-Wextra","-Werror","-Ifirmware",
                            "tests/pixi_park.c","-o",exe],cwd=ROOT,check=True)
            subprocess.run([exe],check=True)

    @unittest.skipUnless(shutil.which("qemu-system-arm"),"QEMU unavailable")
    def test_cold_entry(self):
        # Deliberately omit the initrd and charger boot arguments. QEMU
        # has no PM8916. The controls must start from the ARM image alone.
        # The charge-only path must render the neutral screen and leave
        # sentinel bytes across the entire initial pool intact.
        folder=OUT/"flash"/"alcatel-pixi7"
        if not (folder/"boot.img").exists():
            self.skipTest("Build Pixi release first")
        with tempfile.TemporaryDirectory() as tmp:
            work=Path(tmp)
            image=(folder/"boot.img").read_bytes()
            length,entry=struct.unpack_from("<II",image,8)
            tags,page=struct.unpack_from("<II",image,32)
            (work/"kernel").write_bytes(image[page:page+length])
            (work/"entry").write_bytes(struct.pack("<4I",0xe59f2000,0xe59ff000,tags,entry))
            (work/"splash").write_bytes((folder/"splash.img").read_bytes()[512:])
            render=subprocess.check_output([folder/"render","park","0"])
            panel=(folder/"panel.bin").read_bytes()
            strip=3*600*(600+(1024-480)//2)
            bottom=strip+3*600*54
            frame=0x43000000
            slots=(0x40018000+16512,0x40c18000,0x40d00000,0x4f000000)
            with (work/"ram").open("w+b") as data:
                data.truncate(1280<<20)
                with mmap.mmap(data.fileno(),0) as mem:
                    for slot in slots:
                        mem[slot:slot+4]=b"KEEP"
                    cmd=["qemu-system-arm","-M","virt,memory-backend=ram","-cpu","cortex-a15",
                         "-object","memory-backend-file,id=ram,mem-path=ram,size=1280M,share=on",
                         "-m","1280M","-display","none","-monitor","none","-serial","none"]
                    for name,addr in (("kernel",entry),("splash",0x83000000),("entry",0x80000000)):
                        start=",cpu-num=0" if name=="entry" else ""
                        cmd+=["-device",f"loader,file={name},addr={addr:#x},force-raw=on{start}"]
                    guest=subprocess.Popen(cmd,cwd=tmp,stderr=subprocess.PIPE)
                    try:
                        deadline=time.monotonic()+10
                        while (mem[frame+strip:frame+strip+3]!=bytes.fromhex("212410") or
                               bytes.fromhex("ccec72") not in mem[frame+strip:frame+bottom]):
                            if guest.poll() is not None:
                                self.fail(guest.stderr.read().decode())
                            self.assertLess(time.monotonic(),deadline,"no Pixi menu hint")
                            time.sleep(.05)
                        time.sleep(.15)
                        self.assertEqual(mem[0x41000200:0x41000200+len(panel)],panel)
                        self.assertEqual(mem[frame:frame+strip],render[:strip])
                        self.assertEqual(mem[frame+bottom:frame+len(render)],render[bottom:])
                        self.assertEqual(mem[0x40018000:0x40018004], bytes(4))
                        for slot in slots:
                            self.assertEqual(mem[slot:slot+4],b"KEEP")
                    finally:
                        guest.terminate()
                        guest.wait(timeout=4)
                        guest.stderr.close()


if __name__=="__main__":
    unittest.main()
