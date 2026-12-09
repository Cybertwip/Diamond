"""Run the production BROM reset transaction with simulated hardware accesses.

The current function body is extracted from park_charge.c rather than copied
into a test implementation. Its ARM DSB statements alone are replaced with a
barrier recorder; existing MMIO/delay/service helpers resolve to host fixtures.
"""
import os
from pathlib import Path
import re
import subprocess
import tempfile

lk = Path(__file__).resolve().parents[1]
source = (lk / "park_charge.c").read_text()
function = re.search(r"^int lk_reboot_to_brom\(void\)\n\{.*?^\}", source,
                     flags=re.MULTILINE | re.DOTALL)
if function is None:
    raise SystemExit("production BROM reset function could not be located")
body = function.group()
barrier = '__asm__ volatile("dsb sy" ::: "memory");'
if body.count(barrier) != 4:
    raise SystemExit("review host barrier coverage for the changed production function")
body = body.replace(barrier, "host_barrier();")
if "__asm__" in body:
    raise SystemExit("production function contains an unmodeled ARM instruction")

with tempfile.TemporaryDirectory(prefix="j36-brom-reset-") as directory:
    work = Path(directory)
    (work / "brom_reset_function.inc").write_text(body + "\n")
    binary = work / "brom-reset"
    subprocess.run(
        [os.environ.get("CC", "cc"), "-std=c11", "-Wall", "-Wextra", "-Werror",
         "-I", str(work), "-I", str(lk.parents[1] / "device/j36-ultra/linux"),
         str(lk / "tests/brom_reset.c"), "-o", str(binary)], check=True)
    subprocess.run([str(binary)], check=True)
