#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Exercise production DRM presentation/cleanup against a deterministic driver.

Only the external DRM/GBM/EGL boundaries are mocked. The event waits, framebuffer
ownership, final cleanup block and vertex shader come directly from gpu-render.c.
This verifies ordering and failure semantics without claiming hardware coverage.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

HERE = Path(__file__).resolve().parent


def function(source: str, name: str) -> str:
    """Extract a complete C function while ignoring braces in comments/strings."""
    match = re.search(r"^static [^\n]+\b" + re.escape(name) + r"\([^\n]*\)\s*\{", source, re.M)
    if match is None:
        raise ValueError(f"missing production function {name}")
    start = match.start()
    pos = source.index("{", match.start())
    depth = 0
    token = re.compile(r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|[{}]', re.S)
    for item in token.finditer(source, pos):
        if item.group() == "{":
            depth += 1
        elif item.group() == "}":
            depth -= 1
            if not depth:
                return source[start:item.end()] + "\n"
    raise ValueError(f"unterminated production function {name}")


class GpuRender(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cc = os.environ.get("CC") or shutil.which("cc")
        if not cc:
            raise unittest.SkipTest("a native C compiler is required")
        cls.source = (HERE / "gpu-render.c").read_text()
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.work = Path(cls.temp.name)
        production = re.search(r"enum \{ ATLAS_SIDE=[^\n]+", cls.source).group() + "\n"
        production += re.search(r"struct scanout \{[^\n]+", cls.source).group() + "\n"
        production += "static int flip_complete, flip_pending;\n"
        for name in ("hardware_renderer", "close_framebuffer", "closefb_supported",
                     "close_scanout", "destroy_scanout", "flipped",
                     "finish_flip_until", "page_flip_until", "page_flip",
                     "restore_framebuffer", "preserve_scanouts"):
            production += function(cls.source, name)
        (cls.work / "gpu-production.h").write_text(production)
        # This is the actual production cleanup, including ordering before BO
        # release, EGL/GBM destruction, DRM fd close and owner-lock release.
        (cls.work / "gpu-cleanup.h").write_text(cls.source[cls.source.index("\nout:"):])
        shader = re.search(r'shader\(GL_VERTEX_SHADER,("(?:\\.|[^"\\])*")\)', cls.source)
        glsl = json.loads(shader.group(1))
        body = glsl[glsl.index("void main()") + len("void main()") :]
        # The vector-only GLSL body is valid C with the fixture's vec4 macro.
        (cls.work / "gpu-vertex.h").write_text("static void vertex_shader(void) " + body + "\n")
        cls.executable = cls.work / "gpu-test"
        result = subprocess.run([cc, "-std=c11", "-Wall", "-Wextra", "-Werror",
                                 "-Wno-unused-parameter", "-I", str(cls.work),
                                 str(HERE / "tests/gpu_render_harness.c"), "-lm",
                                 "-o", str(cls.executable)], capture_output=True, text=True)
        if result.returncode:
            raise RuntimeError(result.stderr)

    def case(self, name):
        result = subprocess.run([str(self.executable), name], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_renderer_accepts_supported_adreno_and_rejects_software(self):
        self.case("renderers")

    def test_closefb_support_probe_does_not_modify_a_valid_framebuffer(self):
        self.case("closefb-support")

    def test_page_flip_reports_success_only_after_completion(self):
        self.case("flip-complete")

    def test_rejected_first_flip_does_not_trigger_restoration(self):
        self.case("flip-rejected")

    def test_timed_out_flip_keeps_callback_valid_for_later_restoration(self):
        self.case("late-completion")

    def test_interrupted_poll_retries_without_resubmitting_frame(self):
        self.case("poll-interrupted")

    def test_device_error_or_event_error_does_not_resubmit_frame(self):
        for name in ("poll-hangup", "event-error"):
            with self.subTest(name=name):
                self.case(name)

    def test_restore_waits_share_one_deadline(self):
        self.case("restore-deadline")

    def test_restore_page_flip_avoids_modeset_and_preserves_release_order(self):
        self.case("restore-normal")

    def test_renderer_failure_with_restored_fb0_returns_safe_failure(self):
        self.case("restore-after-error")

    def test_emergency_restore_success_allows_safe_cleanup(self):
        self.case("restore-emergency")

    def test_both_restore_failures_close_front_and_pending_before_release(self):
        self.case("restore-both-fail")

    def test_closefb_rejection_is_bounded_and_never_claims_preservation(self):
        self.case("preservation-failed")

    def test_closefb_interruption_retries_and_missing_owner_is_safe(self):
        for name in ("closefb-interrupted", "closefb-missing"):
            with self.subTest(name=name):
                self.case(name)

    def test_duplicate_bo_is_closed_once_and_absent_bo_is_allowed(self):
        self.case("closefb-unique")

    def test_actual_shader_matches_both_landscape_coordinate_transforms(self):
        self.assertIn('rotation==90?1:3', self.source)
        self.case("rotation")

    def test_uncertain_cleanup_never_uses_plane_disabling_rmfb(self):
        self.assertNotIn("drmModeRmFB(", self.source)
        self.assertIn("closefb_supported(fd)", self.source)
        self.assertLess(self.source.index("closefb_supported(fd)"),
                        self.source.index("gbm_surface_create("))


if __name__ == "__main__":
    unittest.main()
