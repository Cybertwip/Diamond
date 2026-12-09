"""Run the actual LK key sampler with a private anonymous register fixture."""
import os
from pathlib import Path
import subprocess
import tempfile

lk = Path(__file__).resolve().parents[1]
with tempfile.TemporaryDirectory(prefix="j36-boot-sampler-") as directory:
    for name, defines in (("graphical", ["-DMVII_J36_LK_JD9365=1"]), ("unsupported", [])):
        binary = Path(directory) / name
        subprocess.run([
            os.environ.get("CC", "cc"), "-std=c11", "-Wall", "-Wextra", "-Werror",
            "-Wno-int-to-pointer-cast", *defines, "-I", str(lk.parent / "flash"),
            str(lk / "splash_keys.c"), str(lk / "tests/boot_sampler.c"), "-o", str(binary),
        ], check=True)
        subprocess.run([str(binary)], check=True)
