# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

INIT = Path(__file__).resolve().parents[1] / 'runtime/init'

class ChargerMode(unittest.TestCase):
    def test_bootloader_modes_and_override_order(self):
        source = INIT.read_text()
        fragment = source[source.index("bootloader_charger=0"):source.index("# Start the prepared-frame spinner")]
        fragment = fragment.replace("$(cat /proc/cmdline)", "$CMDLINE")
        fragment = fragment.replace("$(cat /etc/diamond-usb-stack 2>/dev/null)", "$STACK")
        fragment = fragment.replace("/sbin/diamond-target", "/bin/sh")
        for cmdline, stack, expected in (
            ("androidboot.mode=charging", "configfs", "1"),
            ("androidboot.mode=chargerlogo", "configfs", "1"),
            ("androidboot.mode=charger", "configfs", "1"),
            ("diamond.charge_only=off androidboot.mode=charger", "configfs", "0"),
            ("androidboot.mode=charging diamond.charge_only=0", "configfs", "0"),
            ("androidboot.mode=normal", "configfs", "0"),
            ("androidboot.mode=charger diamond.root=/external", "configfs", "0"),
            ("androidboot.mode=charger", "legacy", "0"),
        ):
            with self.subTest(cmdline=cmdline, stack=stack):
                result = subprocess.check_output(["sh", "-c", fragment + 'echo "$charge_only"'],
                                                 env={"CMDLINE": cmdline, "STACK": stack}, text=True)
                self.assertEqual(result.strip(), expected)

    def test_only_explicit_mode_precedes_app_start_and_restores_light(self):
        source = INIT.read_text()
        self.assertLess(source.index('androidboot.mode=charger)'), source.index('# Start the prepared-frame spinner'))
        self.assertLess(source.index('/sbin/diamond-target charger-wait'), source.index('boot_phase activating-application-image'))
        self.assertLess(source.index('/sbin/diamond-target charger-wait'), source.index('/sbin/diamond-services start'))
        self.assertNotIn('boot_reasons', source)
        phase = source[source.index('boot_phase() {'):source.index('boot_phase initializing-device-nodes')]
        fragment = phase + source[source.index('# Stock Android has a charger class'):source.index('# The independently supervised USB console')]
        for mode in ('0','1'):
            for result in (0,1):
                with self.subTest(mode=mode,result=result), tempfile.TemporaryDirectory() as d:
                    root=Path(d)
                    (root/'diagnostics').mkdir()
                    (root/'uptime').write_text('1.0 0.0\n')
                    marker = root/'diamond-charge-park'
                    if mode == '1':
                        marker.write_text('active\n')
                    light=root/'brightness';light.write_text('8\n')
                    helper=root/'helper'
                    helper.write_text('#!/bin/sh\n[ -f "$FIXTURE_MARKER" ] || exit 2\ncat "$FIXTURE_LIGHT" > "$FIXTURE_SEEN"\nexit "$FIXTURE_RESULT"\n')
                    helper.chmod(0o755)
                    script=fragment.replace('/run/',str(root)+'/').replace('/proc/uptime', str(root/'uptime')).replace('/sys/class/backlight/backlight/brightness',str(light)).replace('/sbin/diamond-target',str(helper))
                    env=dict(os.environ,charge_only=mode,FIXTURE_LIGHT=str(light),FIXTURE_MARKER=str(marker),FIXTURE_SEEN=str(root/'seen'),FIXTURE_RESULT=str(result))
                    run=subprocess.run(['sh','-c',script],env=env,capture_output=True,text=True,timeout=5)
                    self.assertEqual(run.returncode,0,run.stderr)
                    self.assertEqual(light.read_text(),'8\n')
                    self.assertFalse(marker.exists())
                    if mode=='1':
                        self.assertEqual((root/'seen').read_text(),'5\n')
                        self.assertEqual((root/'diagnostics/boot-phase').read_text(),'charger-only\n')
                    else:
                        self.assertFalse((root/'seen').exists())
if __name__=='__main__': unittest.main()
