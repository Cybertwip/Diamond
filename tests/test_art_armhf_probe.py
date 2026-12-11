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
SUPPORT = PROBE.with_name("asm_support_arm.S")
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
        shutil.copy2(ROOT / "apps/art_standalone" / SUPPORT, self.work / SUPPORT)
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

    @unittest.skipUnless(all(TOOLS), "requires the ARMhf GNU cross toolchain")
    def test_quick_entrypoint_register_saves_work_without_an_implicit_fpu(self):
        gcc, assembler, _, readelf = TOOLS
        (self.work / "asm_defines.h").write_text("")
        leaf = self.work / "quick-vfp.S"
        leaf.write_text('#include "asm_support_arm.S"\n'
                        '.text\n.syntax unified\n.thumb\n'
                        'vpush {s16-s31}\nvpush {d0-d15}\nvldm ip,{s0-s15}\n'
                        'cmp r4,#0\nite eq\nstrdeq r0,[r9]\nvstrne d0,[r9]\n'
                        'vpop {d0-d15}\nvpop {s16-s31}\n')
        for support, expected in ((self.work / SUPPORT, False), (RUNTIME / "arch/arm/asm_support_arm.S", True)):
            assembly = self.work / "quick-vfp.s"
            source = leaf.read_text().replace('"asm_support_arm.S"', f'"{support}"')
            subprocess.run([gcc, "-E", "-x", "assembler-with-cpp", "-I", RUNTIME,
                            "-I", RUNTIME / "arch/arm", "-I", self.work, "-", "-o", assembly],
                           input=source, text=True, check=True)
            obj = self.work / "quick-vfp.o"
            actual = subprocess.run([assembler, "-march=armv7-a", "-o", obj, assembly],
                                    capture_output=True, text=True)
            self.assertEqual(actual.returncode == 0, expected, actual.stderr)
            if expected:
                self.assertIn("Tag_FP_arch: VFPv3-D16", subprocess.check_output([readelf, "-A", obj], text=True))
            else:
                self.assertIn("vpush", actual.stderr)


if __name__ == "__main__":
    unittest.main()
