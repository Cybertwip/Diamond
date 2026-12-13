# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Regression guards for the actual renderer lifecycle and protocol source.
These checks are not a substitute for compiling both ARM dashboard binaries.
"""
from pathlib import Path
import json
import unittest

ROOT = Path(__file__).resolve().parents[1]
UI = (ROOT / 'device/alcatel-9006w/diamond-ui/ui.rs').read_text()
RUST = (ROOT / 'device/j36-ultra/rust/src/bin/dashboard.rs').read_text()
ADRENO = (ROOT / 'device/alcatel-9006w/runtime/gpu-render.c').read_text()
MALI = (ROOT / 'device/j36-ultra/tools/mali-render.c').read_text()

class GpuAppLifecycle(unittest.TestCase):
    def test_app_session_does_not_retire_adreno_or_block_startup(self):
        live = UI.split('fn run_live(', 1)[1]
        self.assertNotIn('if app.session.is_some()&&screen.gpu.is_some()', live)
        start = live.split('if gpu_enabled&&!gpu_attempted', 1)[1].split('gpu_attempted=true;', 1)[0]
        self.assertNotIn('app.session.is_none()', start)
        accept = live.split('Ok(Ok(gpu))=>{', 1)[1].split('screen.gpu=Some(gpu)', 1)[0]
        self.assertNotIn('app.session.is_none()', accept)
        self.assertIn('!screen.gpu_scanout_unconfirmed', start)

    def test_app_surface_precedes_overlay_and_has_frame_local_lifetime(self):
        render = UI.split('fn render(', 1)[1].split('fn ', 1)[0]
        self.assertLess(render.index('gpu.begin_alcatel_frame()'), render.index('gpu.app_surface('))
        self.assertLess(render.index('gpu.app_surface('), render.index('if app.gamepad.visible'))
        self.assertLess(render.index('gpu.app_surface('), render.index('view::status_bar('))
        self.assertIn('surface:std::mem::take(&mut self.app_texture)', RUST)
        self.assertIn('vertices:std::mem::take(&mut self.vertices)', RUST)

    def test_wire_protocol_versions_and_dropped_frame_handling(self):
        self.assertIn('Self::spawn(command,10)', RUST)
        self.assertIn('reply(10)', ADRENO)
        self.assertIn('Self::spawn(command, 11)', RUST)
        self.assertIn('putchar(11)', MALI)
        self.assertIn('protocol == 11 && status[0] == 2', RUST)
        self.assertIn('putchar(2)', MALI)
        self.assertIn('errno != EWOULDBLOCK && errno != EAGAIN && errno != EINTR', MALI)

    def test_texture_bounds_and_no_stale_sampling(self):
        self.assertIn('n&=UINT32_C(0x7fffffff)', ADRENO)
        self.assertIn('dimensions[0]>(uint32_t)width || dimensions[1]>(uint32_t)height', ADRENO)
        self.assertIn('vertices[(size_t)i*10+7]>=4.0f && !has_app', ADRENO)
        self.assertIn('texture2D(app_surface,vec2(tex.x-4.0,tex.y)).bgr', ADRENO)
        self.assertIn('glTexSubImage2D', ADRENO)

    def test_mali_exclusive_handoff_and_retry(self):
        handoff = RUST.split('let runner_pending =', 1)[1].split('if let Some((game,args))', 1)[0]
        self.assertIn('gpu_released && screen.gpu.is_none() && gpu_pending.is_none()', handoff)
        self.assertIn('screen.gpu_failed=false;\n            gpu_retry=frame+Duration::from_secs(10);', RUST)
        self.assertIn('screen.gpu = Some(gpu); gpu_retry=frame;', RUST)

    def test_j13_reference_is_not_flash_authorization(self):
        path=ROOT/'device/joinet-j13/references/powkiddy-x70.json'
        record=json.loads(path.read_text())
        self.assertEqual(record['target_board'], 'joinet-j13')
        self.assertFalse(record['compatibility']['flash_allowed'])
        self.assertFalse(record['firmware']['binary_inspected'])
        self.assertIsNone(record['firmware']['sha256'])

if __name__ == '__main__':
    unittest.main()
