"""Math, malformed requests, memory boundaries and attachment tests."""
from contextlib import ExitStack
import csv
import io
import math
import os
from pathlib import Path
import pty
import shutil
import subprocess
import sys
import tempfile
import tty
import unittest
from unittest.mock import patch
import zlib

BASE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(BASE/"host"),str(BASE/"samples")]
import ram64 as r
import solver

def reference(op, row):
    if op == "relu":
        return [max(0,x) for x in row]
    if op == "gelu":
        return [x*.5*(1+math.tanh(math.sqrt(2/math.pi)*(x+.044715*x**3))) for x in row]
    if op == "silu":
        return [x/(1+math.exp(-x)) for x in row]
    if op == "softmax":
        e = [math.exp(x-max(row)) for x in row]
        return [x/sum(e) for x in e]
    mean = sum(row)/len(row) if op == "layernorm" else 0
    norm = math.sqrt(sum((x-mean)**2 for x in row)/len(row)+1.e-5)
    return [(x-mean)/norm for x in row]


class Native(unittest.TestCase):
    mode = "native"

    @classmethod
    def setUpClass(cls):
        cls.nodes = []
        for board in r.BOARDS:
            node = r.Node(board,r.simulator(board,cls.mode),cls.mode)
            cls.addClassCleanup(node.close)
            cls.nodes.append(node)

    def test_rectangular_matmul(self):
        m,k,n = 193,12,5
        a = [(i%15)-5 for i in range(m*k)]
        b = [i%7 for i in range(k*n)]
        progress = []
        result, counts = r.solve(self.nodes,"matmul",a,b,m,n,k,
                                 progress=lambda done,total,key:progress.append(done))
        self.assertEqual(result,[sum(a[i*k+p]*b[p*n+j] for p in range(k))
                                 for i in range(m) for j in range(n)])
        self.assertEqual(set(counts),set(r.BOARDS))
        self.assertEqual(progress,[1,2,3,4])
        self.assertTrue(all(node.stats()["rate"] > 0 for node in self.nodes))

    def test_math(self):
        row = [-20,-1.2,-.5,0,.53,3.25,5]
        rows = [row,list(reversed(row)),[3]*len(row)]
        left = sum(rows,[])
        for op in r.MATH[1:]:
            with self.subTest(op=op):
                b = [1.5]*len(left) if op in ("add","mul") else []
                if op == "add":
                    expected = [x+1.5 for x in left]
                elif op == "mul":
                    expected = [x*1.5 for x in left]
                else:
                    expected = sum([reference(op,x) for x in rows],[])
                result,_ = r.solve(self.nodes,op,left,b,3,len(row))
                for actual,ref in zip(result,expected):
                    self.assertAlmostEqual(actual,ref,delta=2e-5)

    def test_memory(self):
        mem = r.Memory(self.nodes)
        self.assertEqual(mem.ram*4,39<<20)
        self.assertEqual((mem.words-mem.ram)*4,384<<20)
        self.assertEqual(mem.read(mem.words-1,1),bytes(4))
        data = bytes(range(256))*87
        for start,_,_,_ in mem.segments[1:]:
            mem.write(start-19,data)
            self.assertEqual(mem.read(start-19,len(data)//4),data)
        mem.write(mem.words-1,b"abcd")
        self.assertEqual(mem.read(mem.words-1,1),b"abcd")
        with self.assertRaises(ValueError):
            mem.read(mem.words-1,2)
        with self.assertRaises(ValueError):
            mem.write(0,b"bad")
        for node in self.nodes:
            with self.assertRaises(ValueError):
                node.spill("load",0,node.storage//4,1)
            with self.assertRaisesRegex(ValueError,"bounds"):
                node.request("save",out=1,n=2)
            self.assertLessEqual(set(os.listdir(node.link.directory.name)),{"pool.tmp"})
        # The solver may replace its staging area without damaging pooled buffers.
        mem.write(0,b"test")
        r.solve(self.nodes,"relu",[-3],[],1,1)
        self.assertEqual(mem.read(0,1),b"test")

    def test_reject_bad_requests(self):
        node = self.nodes[0]
        node.put(1,b"abcd")
        for op,kwargs,error in [
            ("put",dict(a=0xffffffff,data=b"data"),"bounds"),
            ("get",dict(n=r.CHUNK+1),"length"),
            ("save",dict(b=0xffffffff,out=0xffffffff,n=2),"bounds"),
            ("zero",dict(a=node.words,n=1),"bounds"),
            ("matmul",dict(m=1,n=1,k=0),"shape"),
            ("matmul",dict(m=512,n=512,k=512),"shape"),
            ("add",dict(a=1,b=2,out=1,m=1,n=1),"overlap")]:
            with self.assertRaisesRegex(ValueError,error):
                node.request(op,**kwargs)
        bad = bytearray(r.pack(42,"put",(1,0,0,0,0,0),b"xxxx"))
        bad[-1] ^= 1
        self.assertEqual(node.link.write(bad),len(bad))
        reply = node._read(r.HEADER.size)
        self.assertEqual(r.HEADER.unpack(reply)[3],1)
        self.assertEqual(r.HEADER.unpack(reply)[-1],zlib.crc32(reply[:-4]+bytes(4)))
        self.assertEqual(node.get(1,1),b"abcd")
        node.request("zero",a=1,n=1)
        self.assertEqual(node.get(1,1),bytes(4))

    def test_lost_worker(self):
        first = self.nodes[0]
        try:
            with patch.object(first,"put",side_effect=OSError("unplugged")):
                result,counts = r.solve(self.nodes,"add",[1.]*250,[2.]*250,250,1)
            self.assertEqual(result,[3.]*250)
            self.assertNotIn(first.key,counts)
        finally:
            first.error = ""
        with self.assertRaises(InterruptedError):
            r.solve(self.nodes,"relu",[1],[],1,1,cancelled=lambda:True)

    def test_solver(self):
        fleet = r.Fleet(self.mode)
        fleet.nodes = {node.key:node for node in self.nodes}
        app = solver.Solver(fleet)
        app.start(dict(op="matmul",left=[[1,2],[3,4]],right=[[5,6],[7,8]]))
        app.thread.join(5)
        self.assertFalse(app.running)
        self.assertEqual(app.result(False)["values"],[[19,22],[43,50]])
        rows = list(csv.reader(io.StringIO(app.result(True).decode())))
        self.assertEqual(rows,[["19.0","22.0"],["43.0","50.0"]])
        self.assertEqual(len(app.state()["nodes"]),3)
        for body in (dict(op="relu",left=[[0,1],[1]]),dict(op="unknown"),
                     dict(op="add",left=[[1]],right=[[1,2]]),dict(op="matmul",m=0,n=0,k=0)):
            with self.assertRaises(ValueError):
                solver.problem(body)


@unittest.skipUnless(shutil.which("qemu-system-arm") and (r.OUT/"monitor.bin").exists(),
                     "requires QEMU and an ARM build")
class Arm(Native):
    mode = "qemu"


class Attach(unittest.TestCase):
    def test_serial_hotplug(self):
        # Use a real tty without opening any user USB device.
        with tempfile.TemporaryDirectory() as temp, ExitStack() as cleanup:
            master,slave = pty.openpty()
            cleanup.callback(os.close,slave)
            cleanup.callback(os.close,master)
            tty.setraw(slave)
            port = os.ttyname(slave)
            proc = subprocess.Popen([r.OUT/r.BOARDS[1]/"native"],cwd=temp,stdin=master,stdout=master)
            cleanup.callback(proc.wait,3)
            cleanup.callback(proc.terminate)
            fleet = r.Fleet()
            with patch.object(r,"serial_ports",return_value={port:port}):
                fleet.refresh()
                self.assertFalse(fleet.notes,fleet.notes)
                self.assertEqual([node.board for node in fleet.snapshot()],[2])
                self.assertEqual(r.solve(fleet.snapshot(),"relu",[-1,2],[],1,2)[0],[0,2])
            with patch.object(r,"serial_ports",return_value={}):
                fleet.refresh()
                self.assertFalse(fleet.snapshot())


class Filesystem(unittest.TestCase):
    def test_private_file(self):
        packet = r.pack(11,"save",(0,2,1,0,1,0))
        crc = r.HEADER.unpack(packet)[-1]
        with tempfile.TemporaryDirectory() as directory:
            executable = Path(directory)/"resources"
            subprocess.run([os.getenv("CC","cc"),"-std=gnu11","-Wall","-Wextra","-Werror",
                            "-DBOARD=1","-DPOOL_MIB=1",f"-DTEST_CRC={crc}u","-Ifirmware",
                            "firmware/worker.c","tests/resources.c","-lm","-o",executable],
                           cwd=BASE,check=True)
            subprocess.run([executable],cwd=directory,check=True)
