# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
import contextlib
import gzip
import hashlib
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from test_j13_diagnostic_deployment import j13


class KernelInfoTests(unittest.TestCase):
    def adb(self, *args):
        if args == ('devices',):
            return 'serial1\tdevice'
        self.assertEqual(args[:3], ('-s', 'serial1', 'shell'))
        if args[3] == 'getprop':
            return j13.EXPECTED.get(args[4], '')
        if args[3] == 'cat':
            return {
                '/proc/sys/kernel/osrelease': '3.4.0+',
                '/proc/version': 'Linux version 3.4.0+',
                '/proc/cpuinfo': 'CPU part : 0xc05\nCPU part : 0xc05\nSerial : private-id',
            }[args[4]]
        self.assertTrue(args[3].startswith(('getevent -lp', 'for attr ', 'for pos ', 'df ', 'if command -v fbset',
                                            'while read name', 'ls /system/')))
        return 'ABS_MT_POSITION_X : min 0, max 1023' if args[3].startswith('getevent') else ''

    def test_inventory_and_config(self):
        data = b'CONFIG_ARM=y\nCONFIG_ARCH_LEOPARD=y\n'
        result = subprocess.CompletedProcess([], 0, gzip.compress(data))
        with tempfile.TemporaryDirectory() as temp, patch.object(j13, 'invoke', self.adb), \
                patch.object(subprocess, 'run', return_value=result) as run, \
                contextlib.redirect_stdout(io.StringIO()) as output:
            path = Path(temp) / 'stock.config'
            self.assertEqual(j13.main(['kernel-info', '--config-output', str(path)]), 0)
            self.assertEqual(path.read_bytes(), data)
            run.assert_called_once_with(['adb', '-s', 'serial1', 'exec-out', 'cat', '/proc/config.gz'],
                                        capture_output=True, timeout=30)
            report = json.loads(output.getvalue())
            self.assertNotIn('private-id', output.getvalue())
            self.assertEqual(report['cpu']['cpu part'], ['0xc05'])
            self.assertIn('1023', report['input_axes'][0])
            self.assertEqual(report['kernel_config_sha256'], hashlib.sha256(data).hexdigest())

    def test_config_unavailable_does_not_create_empty_output(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(j13, 'invoke', self.adb), \
                patch.object(subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, b'cat: unavailable')), \
                contextlib.redirect_stdout(io.StringIO()) as output, contextlib.redirect_stderr(io.StringIO()):
            path = Path(temp) / 'stock.config'
            self.assertEqual(j13.main(['kernel-info', '--config-output', str(path)]), 0)
            self.assertFalse(path.exists())
            self.assertIsNone(json.loads(output.getvalue())['kernel_config_sha256'])

    def test_corrupt_or_wrong_architecture_config(self):
        for raw in (b'\x1f\x8b', gzip.compress(b'CONFIG_ARM64=y\n')):
            with patch.object(subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, raw)):
                with self.assertRaises(j13.DeploymentError):
                    j13.stock_config('serial1')

    def test_wrong_board_stops_before_reading_proc(self):
        with patch.object(j13, 'invoke', side_effect=['serial1\tdevice', 'other board']), \
                patch.object(subprocess, 'run') as run, contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(j13.main(['kernel-info']), 1)
            run.assert_not_called()

    def test_capture_preserves_existing_directory_and_rejects_bad_boot(self):
        pulls = []

        def call(*args):
            if args[0] != 'pull':
                return self.adb('-s', 'serial1', *args)
            pulls.append(args[1])
            Path(args[2]).write_bytes(b'bad transfer')

        with tempfile.TemporaryDirectory() as temp:
            destination = Path(temp) / 'stock'
            with self.assertRaisesRegex(j13.DeploymentError, 'Stock boot image differs'):
                j13.capture_stock(call, destination)
            self.assertEqual(pulls, ['/misc/boot.img'])
            self.assertFalse(destination.exists())
            destination.mkdir()
            (destination / 'keep').write_text('original')
            with self.assertRaisesRegex(j13.DeploymentError, 'preserved'):
                j13.capture_stock(call, destination)
            self.assertEqual(pulls, ['/misc/boot.img'])
            self.assertEqual((destination / 'keep').read_text(), 'original')
