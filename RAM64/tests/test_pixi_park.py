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
OUT = ROOT.parent / "build/ram64"


def tree(mode, node=b"chosen", prop=b"bootargs"):
    def word(*values):
        return struct.pack(">"+"I"*len(values),*values)

    def string(data):
        return data + bytes(4-len(data)%4)

    cmd = b"ram64 androidboot.mode="+mode+b" quiet\0"
    block = (word(1,0,1) + string(node) + word(3,len(cmd),0)
             + cmd.ljust((len(cmd)+3)&~3,b"\0") + word(2,2,9))
    names = prop+b"\0"
    offset = 56+len(block)
    return (word(0xd00dfeed,offset+len(names),56,offset,40,17,16,0,len(names),len(block))
            + bytes(16)+block+names)


class PixiPark(unittest.TestCase):
    def test_policy(self):
        with tempfile.TemporaryDirectory() as folder:
            exe=Path(folder)/"park"
            subprocess.run(["cc","-std=gnu11","-Wall","-Wextra","-Werror","-Ifirmware",
                            "tests/pixi_park.c","-o",exe],cwd=ROOT,check=True)
            subprocess.run([exe],check=True)
            for mode in (b"charging",b"charger",b"chargerlogo"):
                subprocess.run([exe,"1"],input=tree(mode),check=True)
            for bad in (tree(b"normal"),tree(b"chargerXYZ"),tree(b"charger",b"other"),
                        tree(b"charger",prop=b"bootargs-extra"),bytes(64)):
                subprocess.run([exe,"0"],input=bad,check=True)
            for at in (4,8,12,32,36,80,84):
                data=bytearray(tree(b"charger"))
                data[at:at+4]=b"\xff"*4
                subprocess.run([exe,"0"],input=data,check=True)

    @unittest.skipUnless(shutil.which("qemu-system-arm"),"QEMU unavailable")
    def test_cold_entry(self):
        # Pass a live DT in r2, just as aboot does. QEMU has no PM8916.
        # The charge-only path must render the neutral screen and leave
        # sentinel bytes across the entire initial pool intact.
        for profile in ("flash","smp"):
            folder=OUT/profile/"alcatel-pixi7"
            if not (folder/"boot.img").exists():
                self.skipTest("Build Pixi release and SMP images first")
            with self.subTest(profile=profile),tempfile.TemporaryDirectory() as tmp:
                work=Path(tmp)
                image=(folder/"boot.img").read_bytes()
                length,entry=struct.unpack_from("<II",image,8)
                tags,page=struct.unpack_from("<II",image,32)
                (work/"kernel").write_bytes(image[page:page+length])
                (work/"fdt").write_bytes(tree(b"charger"))
                (work/"entry").write_bytes(struct.pack("<4I",0xe59f2000,0xe59ff000,tags,entry))
                (work/"splash").write_bytes((folder/"splash.img").read_bytes()[512:])
                render=subprocess.check_output([folder/"render","park","0"])
                slots=(0x40018000,0x40018000+16512,0x40c18000,0x40d00000)
                with (work/"ram").open("w+b") as data:
                    data.truncate(1104<<20)
                    with mmap.mmap(data.fileno(),0) as mem:
                        for slot in slots:
                            mem[slot:slot+4]=b"KEEP"
                        cmd=["qemu-system-arm","-M","virt,memory-backend=ram","-cpu","cortex-a15",
                             "-object","memory-backend-file,id=ram,mem-path=ram,size=1104M,share=on",
                             "-m","1104M","-display","none","-monitor","none","-serial","none"]
                        for name,addr in (("kernel",entry),("fdt",tags),("splash",0x83000000),("entry",0x80000000)):
                            start=",cpu-num=0" if name=="entry" else ""
                            cmd+=["-device",f"loader,file={name},addr={addr:#x},force-raw=on{start}"]
                        guest=subprocess.Popen(cmd,cwd=tmp,stderr=subprocess.PIPE)
                        try:
                            deadline=time.monotonic()+10
                            while mem[0x43000000:0x43000000+len(render)]!=render:
                                if guest.poll() is not None:
                                    self.fail(guest.stderr.read().decode())
                                self.assertLess(time.monotonic(),deadline,"no parked frame")
                                time.sleep(.05)
                            time.sleep(.15)
                            for slot in slots:
                                self.assertEqual(mem[slot:slot+4],b"KEEP")
                        finally:
                            guest.terminate()
                            guest.wait(timeout=4)
                            guest.stderr.close()


if __name__=="__main__":
    unittest.main()
