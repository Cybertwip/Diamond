"""Host discovery and four USB workers using the firmware CDC packet layer."""
from contextlib import ExitStack
import os
from pathlib import Path
import plistlib
import pty
import socket
import subprocess
import sys
import tempfile
import tty
import unittest
from unittest.mock import patch

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(BASE/"samples"))
import solver
import ram64 as r
import inference


class Discovery(unittest.TestCase):
    def test_preloader_restarts(self):
        tree = ("  | +-o MT65xx Preloader@14110000  <class IOUSBHostDevice, id 0x43, registered>\n"
                '      "idVendor" = 3725\n      "idProduct" = 8192\n'
                "  | +-o QHSUSB__BULK@14300000  <class IOUSBHostDevice, id 0x74, registered>\n"
                '      "idProduct" = 36872\n      "idVendor" = 1478\n')
        brom = tree.replace("MT65xx Preloader","IOUSBHostDevice").replace("8192","3")
        self.assertEqual(next(r.boot_ports(brom)),("MediaTek download mode","14110000","0x43"))
        fleet = r.Fleet()
        with patch.object(r.sys,"platform","darwin"), \
             patch.object(r.subprocess,"check_output",side_effect=[tree,tree,tree.replace("0x43","0x45"),""]), \
             patch.object(r.time,"monotonic",side_effect=[0,2,4,66]):
            for counts in ([1,1],[1,1],[2,1],[]):
                fleet.observe_boots()
                self.assertEqual([x["count"] for x in fleet.recent],counts)
                self.assertFalse(fleet.snapshot())

    def test_mac_registry(self):
        def device(port,board=1,product="RAM64",vid=0x1209):
            callout = {"IOCalloutDevice":port}
            interface = {"IORegistryEntryChildren":[callout]}
            return {"idVendor":vid,"idProduct":board,"USB Product Name":product,
                    "IORegistryEntryChildren":[interface]}
        paths = [f"/dev/cu.usbmodem14{i}01" for i in range(4)]
        devices = [device(path,board) for path,board in zip(paths,[1,1,2,3])]
        devices.extend([device("/dev/cu.other",product="unrelated"),
                        device("/dev/cu.unknown",board=4),device("/dev/cu.wrong",vid=1)])
        with patch.object(r.sys,"platform","darwin"), \
             patch.object(r.subprocess,"check_output",return_value=plistlib.dumps(devices)):
            self.assertEqual(list(r.serial_ports(()).values()),paths)

    def test_same_linux_product(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for i in range(3):
                usb = root/str(i)
                interface = usb/"interface"
                interface.mkdir(parents=True)
                (root/f"ttyACM{i}").symlink_to(interface)
                (usb/"idVendor").write_text("1209\n")
                (usb/"idProduct").write_text("0001\n")
                (usb/"product").write_text("RAM64\n" if i<2 else "other")
            self.assertEqual(sorted(r.linux_acm_ports(root)),["/dev/ttyACM0","/dev/ttyACM1"])


class UsbFleet(unittest.TestCase):
    def check_inference(self, dashboard):
        with tempfile.TemporaryDirectory(dir="/tmp") as temp, ExitStack() as stack:
            path = stack.enter_context(inference.usb_owner(Path(temp)))
            stack.enter_context(inference.listen(path, dashboard))

            def open_job(op=4, m=5, n=2, k=2):
                link = stack.enter_context(socket.socket(socket.AF_UNIX))
                link.settimeout(2)
                link.connect(str(path))
                link.sendall(inference.REQUEST.pack(inference.MAGIC, op, m, n, k))
                return link

            def reply(link):
                return inference.RESPONSE.unpack(inference.read_exact(link, inference.RESPONSE.size))

            for bad in [(13,1,1,0), (4,513,1,1), (4,65,64,64), (5,4,2,1)]:
                self.assertEqual(open_job(*bad).recv(1), b"")
            with dashboard.compute:
                self.assertEqual(reply(open_job()), (b"R6I1",0,0))
            # A short connection must release the fleet and publish nothing.
            aborted = open_job()
            self.assertEqual(reply(aborted), (b"R6I1",4,0))
            aborted.close()
            link = open_job()
            self.assertEqual(reply(link), (b"R6I1",4,0))
            with self.assertRaisesRegex(ValueError, "running"):
                dashboard.start(solver.DEFAULT)
            link.sendall(r.encode([1,2]*5 + [5,6,7,8]))
            self.assertEqual(reply(link), (b"R6I1",4,10))
            self.assertEqual(r.decode(inference.read_exact(link,40)), [19,22]*5)
            self.assertEqual(link.recv(1), b"")
            self.assertEqual(dashboard.state()["inference"], dict(
                jobs=1, active=False, last=dict(op="matmul",workers=4,tiles=4)))
            self.assertIsNone(dashboard.answer)
            self.assertFalse(dashboard.history)

    def test_idle_power(self):
        with tempfile.TemporaryDirectory() as temp:
            binary = Path(temp)/"power"
            subprocess.run([os.getenv("CC","cc"),"-std=gnu11","-O2","-Wall","-Wextra","-Werror",
                            "-DBOARD=1","-DPOOL_MIB=4","-DUSB_DEVICE=1","-DRAM64_POWER_STATS","-DRAM64_SMP",
                            "-Ifirmware","tests/usb_device.c","firmware/worker.c","firmware/usb.c",
                            "-lm","-o",binary],cwd=BASE,check=True)
            for transport in ("serial","native"):
                node=r.Node("power",r.Process([binary]),transport)
                try:
                    self.assertEqual(node.power["checks"],7205)
                    self.assertEqual(node.power["skipped"],2)
                    if transport=="serial":
                        self.assertEqual(node.power["no_input"],1)
                        self.assertEqual(node.power["watchdog_off"],1)
                    else:
                        self.assertNotIn("no_input",node.power)
                    self.assertEqual(node.smp["online"],1)
                finally:
                    node.close()

    def test_j36_interface_handoff(self):
        with tempfile.TemporaryDirectory() as temp:
            binary = Path(temp)/"j36_link"
            subprocess.run([os.getenv("CC","cc"),"-std=gnu11","-O2","-Wall","-Wextra","-Werror",
                            "-DBOARD=1","-DPOOL_MIB=1","-DUSB_DEVICE=1","-DRAM64_PANEL",
                            "-DRAM64_POWER_STATS","-Ifirmware","tests/j36_link.c","firmware/usb.c",
                            "-o",binary],cwd=BASE,check=True)
            subprocess.run([binary],timeout=5,check=True)

    def test_four_workers(self):
        with tempfile.TemporaryDirectory() as temp, ExitStack() as cleanup:
            for board in (1,2,3):
                binary = Path(temp)/str(board)
                subprocess.run([os.getenv("CC","cc"),"-std=gnu11","-O2","-Wall","-Wextra","-Werror",
                                f"-DBOARD={board}","-DPOOL_MIB=4","-DUSB_DEVICE=1","-Ifirmware","tests/usb_device.c",
                                "firmware/worker.c","firmware/usb.c","-lm","-o",binary],
                               cwd=BASE,check=True)
                subprocess.run([binary],stdin=subprocess.DEVNULL,check=True)
            ports = {}
            for board,speed in [(1,"fs"),(1,"hs"),(2,"hs"),(3,"fs")]:
                master,slave = pty.openpty()
                cleanup.callback(os.close,slave)
                cleanup.callback(os.close,master)
                tty.setraw(slave)
                port = os.ttyname(slave)
                proc = subprocess.Popen([Path(temp)/str(board),speed],stdin=master,stdout=master)
                cleanup.callback(proc.wait,3)
                cleanup.callback(proc.terminate)
                ports[port] = port
            cleanup.enter_context(patch.object(r,"serial_ports",return_value=ports))
            fleet = r.Fleet()
            def disconnect():
                ports.clear()
                fleet.refresh()
            cleanup.callback(disconnect)
            fleet.refresh()
            self.assertFalse(fleet.notes,fleet.notes)
            nodes = fleet.snapshot()
            self.assertEqual([node.board for node in nodes],[1,1,2,3])
            dashboard = solver.Solver(fleet)
            labels = [n["name"] for n in dashboard.state()["nodes"]]
            self.assertEqual(labels,["J36 Ultra · 1","J36 Ultra · 2","Alcatel Pixi 7","Joinet J13"])
            for node in nodes:
                values = r.encode(range(r.CHUNK+1))
                node.put(r.SCRATCH,values)
                for words in (5,117,r.CHUNK+1):
                    self.assertEqual(node.get(r.SCRATCH,words),values[:words*4])
            result,counts = r.solve(nodes,"matmul",[1.]*768,[1.]*6,256,2,3)
            self.assertEqual(result,[3.]*512)
            self.assertEqual(counts,dict.fromkeys(ports,1))
            self.check_inference(dashboard)
            missing = nodes[0].key
            del ports[missing]
            fleet.refresh()
            self.assertEqual(fleet.snapshot(),nodes[1:])
            self.assertEqual(dashboard.state()["nodes"][0]["name"],labels[1])
            self.assertEqual(r.solve(fleet.snapshot(),"relu",[-1,2,3],[],3,1)[0],[0,2,3])
            ports[missing] = missing
            fleet.refresh()
            self.assertEqual([n["name"] for n in dashboard.state()["nodes"]],labels)
            self.assertFalse(fleet.notes,fleet.notes)
