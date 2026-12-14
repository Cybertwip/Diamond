"""Exercise the actual ARM worker on QEMU virt with PSCI as its reset adapter."""
import shutil
import subprocess
import struct
import sys
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest.mock import Mock

root = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root), str(root/"host")]
import build
import ram64
import memory_map


class Multicore(unittest.TestCase):
    def test_v1_handshake(self):
        # v1 returns plain storage for an unknown HELLO extension. The
        # solver must probe CPU1 before assigning a default core count.
        for board, cores in ((1, 1), (2, 4)):
            link = Mock()
            link.write.side_effect = len
            replies = []
            for seq in (1, 2):
                payload = bytes(8)
                if seq == 2:
                    payload += struct.pack("<I", cores)
                    if board == 1:
                        payload += struct.pack("<4I", 470, 0, 470, 0)
                header = ram64.HEADER.pack(ram64.MAGIC, seq, 0, 0, ram64.SCRATCH,
                                           board, 0, ram64.CHUNK, ram64.DIM, len(payload)//4, 0)
                crc = zlib.crc32(header+payload)
                replies.extend([header[:-4]+struct.pack("<I",crc),payload])
            link.read.side_effect = replies
            node = ram64.Node("v1",link,"serial")
            self.addCleanup(node.close)
            probes = [ram64.HEADER.unpack(call.args[0])[8] for call in link.write.call_args_list]
            self.assertEqual(probes, [ram64.CPU2,ram64.CPU1])
            self.assertEqual(node.cores,cores)
            self.assertEqual(node.smp["version"],1)
            if board == 1:
                self.assertEqual(node.power["skipped"],470)

    def test_controllers(self):
        with tempfile.TemporaryDirectory() as folder:
            for board in (1,2):
                exe = Path(folder)/str(board)
                build.run("cc", "-std=gnu11", "-Wall", "-Wextra", "-Werror", "-DRAM64_SMP",
                          "-DBOARD="+str(board), "-DPOOL_MIB=1", "-I.", "../tests/smp_platform.c", "-o",exe)
                subprocess.run([exe],check=True)

    def test_reject_inconsistent_masks(self):
        for mask, last in [(0,0),(2,2),(3,4),(17,1)]:
            report = struct.pack("<Q5I4B2I",0,2,0,0,0,0,0,2,2,mask,0,last)
            with self.assertRaises(OSError):
                ram64.cpu_report(2,report)

    def test_reservations(self):
        for board in (1, 2):
            self.assertEqual(memory_map.pool_bytes(board, False) - memory_map.pool_bytes(board), 131072)
            for start, end in memory_map.extension(board, True):
                self.assertTrue(end <= 0x8f000000 or start >= 0x8f020000)

    @unittest.skipUnless(shutil.which("qemu-system-arm") and shutil.which(build.SYS[0]), "ARM tools required")
    def test_parallel(self):
        with tempfile.TemporaryDirectory() as folder:
            tmp = Path(folder)
            build.boot_job(root/"samples/boot-job.json",tmp)
            build.run(*build.SYS, "-DBOARD=0", "-DPOOL_MIB=1", "-Tmonitor.ld",
                      "monitor.c", "-o", tmp/"loader.elf")
            (tmp/"stub.c").write_text("void pixi_latch(void *w){(void)w;}")
            for board, cpus in ((1, 8), (2, 4), (1, 1), (2, 2)):
                with self.subTest(board=board, cpus=cpus):
                    image = tmp/"smp.elf"
                    build.run(*build.SYS, "-DBOARD="+str(board), "-DPOOL_MIB=4", "-DRAM64_SMP",
                              "-DSMP_QEMU", "-fpie", "-fvisibility=hidden", "-I",tmp,
                              "-I",build.ROOT/"MVII/flash", "start.S", "secondary.S", "worker.c", "board.c",
                              "smp.c", "startup_job.c", *([build.ROOT/"MVII/flash/mt6592_uart.c"] if board==1
                                                          else [tmp/"stub.c"]),
                              "-Wl,--defsym,BASE=0x40410000", "-Wl,--defsym,POOL_BYTES=4194304",
                              "-Timage.ld","-lgcc","-o",image)
                    build.raw(image)
                    process = ram64.Process(["qemu-system-arm", "-M", "virt,gic-version=2", "-smp", str(cpus),
                        "-cpu","cortex-a15","-m","64M","-display","none","-monitor","none","-serial","none",
                        "-semihosting-config","enable=on,target=native", "-kernel",tmp/"loader.elf",
                        "-device",f"loader,file={tmp}/smp.bin,addr=0x40410000,force-raw=on"])
                    node = ram64.Node("virt", process, "qemu")
                    try:
                        self.assertEqual(node.cores,cpus,node.smp)
                        self.assertEqual(node.smp["online"], (1<<cpus)-1)
                        self.assertEqual(node.smp["signalled"], (1<<cpus)-2)
                        self.assertEqual(node.smp["released"], (1<<cpus)-2)
                        self.assertEqual(node.smp["code"], 0 if cpus==node.smp["maximum"] else 11)
                        self.assertEqual(len(node.request("hello", k=ram64.CPU1)), 8)
                        for rows in (1, 2, 7, 8, 17, 33, 67):
                            a = [float(i%23-11) for i in range(rows*9)]
                            b = [float(i%7) for i in range(rows*9)]
                            node.put(0,ram64.encode(a))
                            node.put(1024,ram64.encode(b))
                            for op, expected in [("add",[x+y for x,y in zip(a,b)]),
                                                 ("mul",[x*y for x,y in zip(a,b)]),
                                                 ("relu",[max(x,0) for x in a])]:
                                node.request(op,0,1024,2048,rows,9)
                                self.assertEqual(list(ram64.decode(node.get(2048,len(a)))),expected)
                            node.request("matmul",0,1024,2048,rows,1,9)
                            node.request("hello", k=ram64.CPU2)
                            self.assertEqual(node.smp["last"], (1 << min(rows,cpus))-1)
                            self.assertEqual(list(ram64.decode(node.get(2048,rows))),
                                [sum(a[9*i+j]*b[j] for j in range(9)) for i in range(rows)])
                    finally:
                        node.close()


if __name__ == "__main__":
    unittest.main()
