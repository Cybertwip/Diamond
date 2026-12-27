#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Check ARMhf JNI types and, with DIAMOND_ARMHF_ATL, the packaged native code."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

ATL = Path(__file__).resolve().parents[2] / "apps/android_translation_layer"
JNI = ATL / "src/api-impl-jni"


class AndroidJniTests(unittest.TestCase):
    def test_entry_points_declare_the_jni_calling_convention(self):
        methods = re.compile(r"^(?:JNIEXPORT\s+)?(?:j\w+|void)\s+(?:JNICALL\s+)?Java_\w+\(", re.M)
        for source in JNI.rglob("*.c"):
            for match in methods.finditer(source.read_text()):
                self.assertIn("JNICALL", match.group(), str(source))
        meson = (ATL / "meson.build").read_text()
        self.assertIn("['-include', dir_base / 'src/api-impl-jni/atl_jni_arm.h']", meson)
        self.assertEqual(meson.count("c_args: arm_jni_args +"), 2)

    def test_jdk_function_table_keeps_host_abi(self):
        clang = shutil.which("clang")
        javac = shutil.which("javac")
        java_home = os.environ.get("JAVA_HOME") or (Path(javac).resolve().parents[1] if javac else "")
        include = Path(java_home) / "include"
        platform = next(include.glob("*/jni_md.h"), None)
        if not clang or not platform:
            self.skipTest("requires clang and a JDK pointed to by JAVA_HOME")
        # Use the actual generated prototypes on a cross target without a sysroot.
        source = """
            #include "generated_headers/android_graphics_Paint.h"
            #include "generated_headers/android_widget_TextView.h"
            typedef jfloat __attribute__((pcs("aapcs"))) get_size(JNIEnv *, jclass, jlong);
            typedef void __attribute__((pcs("aapcs"))) set_size(JNIEnv *, jobject, jfloat);
            typedef void set_field(JNIEnv *, jobject, jfieldID, jfloat);
            #define CHECK(fn, type) _Static_assert(__builtin_types_compatible_p(__typeof__(fn), type), #fn)
            CHECK(Java_android_graphics_Paint_native_1get_1text_1size, get_size);
            CHECK(Java_android_widget_TextView_native_1setTextSize, set_size);
            CHECK((*(JNIEnv *)0)->SetFloatField, set_field *);
        """
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "stdio.h").write_text("typedef struct _IO_FILE FILE;\n")
            subprocess.run([clang, "--target=armv7a-linux-gnueabihf", "-mfloat-abi=hard", "-mfpu=neon",
                            "-ffreestanding", "-I", tmp, "-I", include, "-I", platform.parent,
                            "-I", JNI, "-include", JNI / "atl_jni_arm.h", "-x", "c", "-fsyntax-only", "-"],
                           input=source, text=True, check=True)

    @unittest.skipUnless(os.environ.get("DIAMOND_ARMHF_ATL"), "requires the built ARMhf libtranslation_layer_main.so")
    def test_guest_float_argument_and_return_in_packaged_library(self):
        # Paint's tiny getter and setter transfer a float with no external
        # calls or arithmetic. In the broken binary they just load/store s0.
        tool = os.environ.get("LLVM_OBJDUMP", "llvm-objdump")
        for action, expected in (("set", r"\[sp[\],]"), ("get", r"\br0\b")):
            name = f"Java_android_graphics_Paint_native_1{action}_1letter_1spacing"
            code = subprocess.check_output([tool, "-d", "--triple=thumbv7a-linux-gnueabihf",
                                            "--no-show-raw-insn", "--disassemble-symbols=" + name,
                                            os.environ["DIAMOND_ARMHF_ATL"]], text=True)
            self.assertIn("<" + name + ">:", code)
            self.assertRegex(code, expected)


if __name__ == "__main__":
    unittest.main()
