#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
import gzip
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'applications'))
import modem_diagnostics as md


class SysmonTests(unittest.TestCase):
    def test_missing_driver(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            channel = root / 'devices' / 'remoteproc1:smd-edge.sys_mon.-1.-1'
            channel.mkdir(parents=True)
            self.assertEqual(md.sysmon_status(root), {
                'driver_registered': False,
                'channels': [{'processor': 'remoteproc1', 'driver_bound': False}]})

    def test_bound_and_unbound_channels(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            driver = root / 'drivers' / 'qcom_sysmon'
            driver.mkdir(parents=True)
            other = root / 'drivers' / 'other'
            other.mkdir()
            for n in range(3):
                channel = root / 'devices' / f'remoteproc{n}:smd-edge.sys_mon.-1.-1'
                channel.mkdir(parents=True)
                if n < 2:
                    (channel / 'driver').symlink_to(driver if n == 0 else other)
            (root / 'devices' / 'unrecognized-sys_mon').mkdir()
            self.assertEqual(md.sysmon_status(root), {
                'driver_registered': True,
                'channels': [{'processor': 'remoteproc0', 'driver_bound': True},
                             {'processor': 'remoteproc1', 'driver_bound': False},
                             {'processor': 'remoteproc2', 'driver_bound': False}]})

    def test_config_report(self):
        with tempfile.TemporaryDirectory() as temp:
            p = Path(temp) / 'config.gz'
            with gzip.open(p, 'wt') as f:
                f.write('CONFIG_QCOM_SYSMON=y\nCONFIG_QCOM_CLK_SMD_RPM=y\n# CONFIG_DEBUG_FS is not set\n')
            options = md.kernel_config(p)['options']
            self.assertEqual(options['QCOM_SYSMON'], 'y')
            self.assertEqual(options['QCOM_CLK_SMD_RPM'], 'y')
            self.assertEqual(options['DEBUG_FS'], 'n')
            self.assertEqual(options['QCOM_SMSM'], 'not-reported')


if __name__ == '__main__':
    unittest.main()
