"""Exercise the actual ARM worker on QEMU virt with PSCI as its reset adapter."""
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

root = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root), str(root/"host")]
import build
import ram64
import memory_map


class Multicore(unittest.TestCase):
    def test_reservations(self):
        for board in (1, 2):
            self.assertEqual(memory_map.pool_bytes(board) - memory_map.pool_bytes(board, True), 131072)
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
            for board, cpus in ((1, 8), (2, 4)):
                with self.subTest(cpus=cpus):
                    image = tmp/"smp.elf"
                    build.run(*build.SYS, "-DBOARD="+str(board), "-DPOOL_MIB=4", "-DRAM64_SMP",
                              "-DSMP_QEMU", "-fpie", "-fvisibility=hidden", "-I",tmp,
                              "-I",build.ROOT/"MVII/flash", "start.S", "secondary.S", "worker.c", "board.c",
                              "smp.c", "startup_job.c", *([build.ROOT/"MVII/flash/mt6592_uart.c"] if board==1
                                                          else [tmp/"stub.c"]),
                              "-Wl,--defsym,BASE=0x40410000", "-Wl,--defsym,POOL_BYTES=4194304",
                              "-Timage.ld","-lgcc","-o",image)
                    build.raw(image)
                    process = ram64.Process(["qemu-system-arm", "-M", "virt", "-smp", str(cpus),
                        "-cpu","cortex-a15","-m","64M","-display","none","-monitor","none","-serial","none",
                        "-semihosting-config","enable=on,target=native", "-kernel",tmp/"loader.elf",
                        "-device",f"loader,file={tmp}/smp.bin,addr=0x40410000,force-raw=on"])
                    node = ram64.Node("virt", process, "qemu")
                    try:
                        self.assertEqual(node.cores,cpus)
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
                            self.assertEqual(list(ram64.decode(node.get(2048,rows))),
                                [sum(a[9*i+j]*b[j] for j in range(9)) for i in range(rows)])
                    finally:
                        node.close()


if __name__ == "__main__":
    unittest.main()
