"""No live network or hardware. Send simulated replies through the bundled lwIP."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import build
import panel


class Dhcp(unittest.TestCase):
    def test_ethernet(self):
        archive = panel.SRC / "lwip.zip"
        self.assertEqual(hashlib.sha256(archive.read_bytes()).hexdigest(),
                         "ba7916ba6759cfff75e2a0a46602912cfa1059b7488e3548261ef5661fbb5e13")
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            with zipfile.ZipFile(archive) as source:
                source.extractall(out)
            exe = out / "test"
            args = ["-DBOARD=1", "-I", panel.SRC, "-I", panel.MVII / "wifi",
                    "-I", out / "src/include", ROOT / "tests/dhcp.c",
                    panel.SRC / "network.c", panel.SRC / "discovery.c",
                    *sorted((out / "src").rglob("*.c")), "-o", exe]
            if shutil.which("qemu-system-arm") and shutil.which(build.SYS[0]):
                build.run(*build.SYS, "-Os", "-mno-unaligned-access", "-mgeneral-regs-only",
                          "-fno-tree-loop-distribute-patterns", "-Wl,-e,_start", "-Ttext=0x40400000",
                          *args, panel.SRC / "strings.c", "-lgcc")
                result = subprocess.run(["qemu-system-arm", "-M", "virt", "-cpu", "cortex-a7",
                    "-m", "32M", "-display", "none", "-monitor", "none", "-serial", "none",
                    "-semihosting-config", "enable=on,target=native", "-kernel", exe], timeout=12)
                self.assertEqual(result.returncode, 0, "ARM exception" if result.returncode == 255
                                 else f"dhcp.c check failed on line {result.returncode}")
            else:
                subprocess.run([os.environ.get("CC", "cc"), "-std=gnu11", "-O2",
                                "-DLWIP_DONT_PROVIDE_BYTEORDER_FUNCTIONS=1", *args], check=True)
                subprocess.run([exe], check=True, timeout=12)


if __name__ == "__main__":
    unittest.main()
