# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Check the vendored ART changes and ARMhf glibc signal-context ABI."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
ART = ROOT / "apps/art_standalone"
PATCH = ROOT / "apps/apk-starter/build-aux/art-armhf-signal-context.patch"
ARM = Path("art/runtime/arch/arm")
SOURCES = [ARM / "fault_handler_arm.cc", ARM / "instruction_set_features_arm.cc"]
CXX = os.environ.get("DIAMOND_ARMHF_CXX") or shutil.which("arm-linux-gnueabihf-g++")


class ArtArmhfSignalContextTests(unittest.TestCase):
    def test_signal_context_patch_round_trips_exact_vendored_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Path(tmp)
            (tree / ARM).mkdir(parents=True)
            for source in SOURCES:
                shutil.copy2(ART / source, tree / source)
            for option in ("-R", "-N"):
                subprocess.run(["patch", "-p1", option, "--batch", "-i", PATCH],
                               cwd=tree, check=True, capture_output=True)
            for source in SOURCES:
                self.assertEqual((tree / source).read_bytes(), (ART / source).read_bytes())

    @unittest.skipUnless(CXX, "requires an ARMhf GNU C++ cross compiler")
    def test_production_context_access_compiles_with_armhf_headers(self):
        accesses = []
        for source in SOURCES:
            accesses += re.findall(
                r"(?m)^[ \t]*(auto\* uc = [^\n]+\n[ \t]*auto\* sc = [^\n]+)",
                (ART / source).read_text(),
            )
        self.assertEqual(len(accesses), 5)
        snippets = ["#include <signal.h>", "#include <sys/ucontext.h>",
                    "#if !defined(__arm__) || !defined(__ARM_PCS_VFP)",
                    "#error Expected the ARM hard-float ABI", "#endif"]
        for i, access in enumerate(accesses):
            name = "data" if "(data)" in access else "context"
            snippets.append(f"void signal_context_{i}(void* {name}) {{\n{access}\n"
                            "  sc->arm_r0 = 0; sc->arm_pc += 4; sc->arm_sp -= 4;\n"
                            "  sc->arm_lr = sc->arm_pc;\n}")
        subprocess.run([CXX, "-std=gnu++17", "-fsyntax-only", "-x", "c++", "-"],
                       input="\n".join(snippets), text=True, check=True)


if __name__ == "__main__":
    unittest.main()
