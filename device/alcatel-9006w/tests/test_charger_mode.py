# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

INIT = Path(__file__).resolve().parents[1] / 'runtime/init'

class ChargerMode(unittest.TestCase):
    def test_only_explicit_mode_precedes_app_start_and_restores_light(self):
        source = INIT.read_text()
        self.assertLess(source.index('androidboot.mode=charger)'), source.index('# Start the prepared-frame spinner'))
        self.assertLess(source.index('/sbin/diamond-target charger-wait'), source.index('verifying-application-image'))
        self.assertLess(source.index('/sbin/diamond-target charger-wait'), source.index('/sbin/diamond-services start'))
        self.assertNotIn('boot_reasons', source)
        fragment = source[source.index('if [ "$charge_only" = 1 ]; then'):source.index('# The independently supervised USB console')]
        for mode in ('0','1'):
            for result in (0,1):
                with self.subTest(mode=mode,result=result), tempfile.TemporaryDirectory() as d:
                    root=Path(d)
                    (root/'diagnostics').mkdir()
                    light=root/'brightness';light.write_text('8\n')
                    helper=root/'helper'
                    helper.write_text('#!/bin/sh\ncat "$FIXTURE_LIGHT" > "$FIXTURE_SEEN"\nexit "$FIXTURE_RESULT"\n')
                    helper.chmod(0o755)
                    script=fragment.replace('/run/diagnostics',str(root/'diagnostics')).replace('/sys/class/backlight/backlight/brightness',str(light)).replace('/sbin/diamond-target',str(helper))
                    env=dict(os.environ,charge_only=mode,FIXTURE_LIGHT=str(light),FIXTURE_SEEN=str(root/'seen'),FIXTURE_RESULT=str(result))
                    run=subprocess.run(['sh','-c',script],env=env,capture_output=True,text=True,timeout=5)
                    self.assertEqual(run.returncode,0,run.stderr)
                    self.assertEqual(light.read_text(),'8\n')
                    if mode=='1':
                        self.assertEqual((root/'seen').read_text(),'1\n')
                        self.assertEqual((root/'diagnostics/boot-phase').read_text(),'charger-only\n')
                    else:
                        self.assertFalse((root/'seen').exists())
if __name__=='__main__': unittest.main()
