"""Verify the packaged ART probe patch and ARM instruction encoding."""
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / "apps/art_standalone/art/runtime"
PROBE = Path("art/runtime/arch/arm/instruction_set_features_assembly_tests.S")
APK = ROOT / "apps/apk-starter"
PATCH = APK / "build-aux/art-armhf-vfp-probe.patch"
TOOLS = tuple(shutil.which(f"arm-linux-gnueabihf-{name}") for name in ("gcc", "as", "objcopy", "readelf"))


class ArtArmhfProbe(unittest.TestCase):
    def setUp(self):
        self.addCleanup((temporary := tempfile.TemporaryDirectory()).cleanup)
        self.work = Path(temporary.name)
        self.packaged = self.work / PROBE
        self.packaged.parent.mkdir(parents=True)
        shutil.copy2(ROOT / "apps/art_standalone" / PROBE, self.packaged)
        subprocess.run(["patch", "-p1", "-R", "--batch", "-i", PATCH],
                       cwd=self.work, check=True, capture_output=True)

    def test_packaged_patch_matches_vendored_source_and_can_be_reapplied(self):
        spec = importlib.util.spec_from_file_location("starter_build", APK / "native/build.py")
        builder = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(builder)
        for _ in range(2):
            builder.apply_patch(self.work, PATCH, "-p1", os.environ.copy())
        self.assertEqual(self.packaged.read_bytes(), (ROOT / "apps/art_standalone" / PROBE).read_bytes())
        self.assertEqual(self.packaged.read_bytes().count(b".fpu vfpv3-d16"), 1)

    @unittest.skipUnless(all(TOOLS), "requires the ARMhf GNU cross toolchain")
    def test_without_implicit_fpu_executes_same_probe_instructions(self):
        gcc, assembler, objcopy, readelf = TOOLS
        # The assembly uses no generated offsets. Its transitive support
        # header includes this file, which the full ART build generates.
        (self.work / "asm_defines.h").write_text("")
        before = self.work / "before.s"
        after = self.work / "after.s"
        reference = self.work / "reference.o"
        output = self.work / "fixed.o"
        for source, target in ((self.packaged, before), (ROOT / "apps/art_standalone" / PROBE, after)):
            subprocess.run([gcc, "-E", "-x", "assembler-with-cpp", "-I", RUNTIME,
                            "-I", RUNTIME / "arch/arm", "-I", self.work, source, "-o", target], check=True)
        failed = subprocess.run([assembler, "-march=armv7-a", "-o", output, before],
                                capture_output=True, text=True)
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn("vmov", failed.stderr)
        subprocess.run([assembler, "-march=armv7-a", "-mfpu=vfpv3-d16", "-o", reference, before], check=True)
        subprocess.run([assembler, "-march=armv7-a", "-o", output, after], check=True)
        for obj in (reference, output):
            subprocess.run([objcopy, "--dump-section", f".text={obj.with_suffix('.bin')}", obj], check=True)
        self.assertEqual(reference.with_suffix(".bin").read_bytes(), output.with_suffix(".bin").read_bytes())
        attrs = subprocess.check_output([readelf, "-A", output], text=True)
        self.assertIn("Tag_CPU_arch: v7", attrs)
        self.assertIn("Tag_FP_arch: VFPv3-D16", attrs)


if __name__ == "__main__":
    unittest.main()
