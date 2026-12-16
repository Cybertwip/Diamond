# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Check startup ownership invariants in the two actual rendering paths.
These are source-contract checks, not a substitute for Rust compilation or KMS.
"""
from pathlib import Path
import re
import unittest

BOARD=Path(__file__).resolve().parents[1]
UI=(BOARD.parent/'common/diamond-ui/ui.rs').read_text()
FB=(BOARD.parent/'common/diamond-ui/fbdev.rs').read_text()
OWNER=(BOARD.parent/'j36-ultra/rust/src/bin/dashboard.rs').read_text()
WORKER=(BOARD/'runtime/gpu-render.c').read_text()

class StartupOwnership(unittest.TestCase):
    def test_pending_gpu_never_issues_a_framebuffer_modeset(self):
        present=UI.split('fn present_frame(',1)[1].split('fn accepts_display_input',1)[0]
        pending=present.split('if gpu_starting {',1)[1].split('if let Some(gpu)',1)[0]
        self.assertIn('present_during_gpu_startup',pending)
        self.assertIn('return Ok(())',pending)
        mapped=FB.split('pub fn present_during_gpu_startup(',1)[1].split('pub fn start_landscape_turn',1)[0]
        self.assertNotIn('ioctl(',mapped)
        self.assertIn('self.layout.copy_rgb(',mapped)
        self.assertIn('self.invalidate()',mapped)

    def test_all_live_present_calls_propagate_pending_state(self):
        live=UI.split('fn run_live(',1)[1].split('pub fn run()',1)[0]
        calls=re.findall(r'present_frame\([^;]+?\)\?;',live)
        self.assertEqual(len(calls),4)
        self.assertIn('Instant::now(),false)',calls[0])
        self.assertTrue(all('gpu_pending.is_some())' in c for c in calls[1:]))

    def test_handshake_errors_reap_before_releasing_startup_state(self):
        failure=OWNER.split('if let Err(error) = startup {',1)[1].split('let (frames, incoming)',1)[0]
        self.assertLess(failure.index('drop(channel)'),failure.index('child.try_wait()'))
        self.assertLess(failure.index('child.wait()'),failure.index('return Err(error)'))
        self.assertNotIn('thread::spawn',failure)
        fallback=UI.split('Ok(Err(error))=>{\n                    eprintln!("Diamond dashboard:',1)[1].split('Err(mpsc::TryRecvError::Empty)',1)[0]
        self.assertEqual(fallback.count('framebuffer.invalidate()'),2)
        self.assertEqual(fallback.count('frame_clock.invalidate()'),2)

    def test_precise_startup_stages_and_gl_errors_are_reported(self):
        stages=('vertex-shader-compile','fragment-shader-compile','shader-program-link',
                'font-atlas-transfer','font-atlas-upload','font-atlas-rgba-retry',
                'protocol-version-reply','artwork-transfer','artwork-upload','startup-ready-reply',
                'egl-swap-buffers','kms-page-flip')
        for stage in stages:
            self.assertIn('stage="'+stage+'"',WORKER)
        self.assertIn('glGetProgramInfoLog',WORKER)
        self.assertIn('last_gl_error=error',WORKER)
        self.assertIn('startup_phase(role,"awaiting-first-frame")',WORKER)
        self.assertIn('startup_phase(role,"first-page-flip-completed")',WORKER)
        self.assertIn('released-before-first-frame',WORKER)

if __name__=='__main__': unittest.main()
