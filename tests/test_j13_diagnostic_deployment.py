import contextlib
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

path = Path(__file__).resolve().parents[1] / 'device/joinet-j13/deploy-diagnostic.py'
spec = importlib.util.spec_from_file_location('j13_deploy', path)
j13 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(j13)

class FakeADB:
    def __init__(self, *, mismatch=False, corrupt=False, status_error=False):
        self.calls = []
        self.remote = {}
        self.directories = set()
        self.mismatch = mismatch
        self.corrupt = corrupt
        self.status_error = status_error
    def __call__(self, *args, **kwargs):
        self.calls.append(args)
        if args[:2] == ('shell', 'getprop'):
            return 'wrong' if self.mismatch else j13.EXPECTED[args[2]]
        if args[:2] == ('shell', 'cat'):
            return '3.4.0+'
        if args[0] == 'push':
            self.remote[args[2]] = Path(args[1]).read_bytes()
        elif args[0] == 'pull':
            Path(args[2]).write_bytes(self.remote[args[1]] + (b'bad' if self.corrupt else b''))
        elif args[:2] == ('shell', 'test'):
            if args[2] == '-d' and args[3] not in self.directories:
                raise j13.DeploymentError('directory missing')
            if args[2] == '-f' and args[3] not in self.remote:
                raise j13.DeploymentError('file missing')
        elif args[:2] == ('shell', 'mkdir'):
            if args[2] in self.directories:
                raise j13.DeploymentError('directory exists')
            self.directories.add(args[2])
        elif args[:2] == ('shell', 'chmod'):
            pass
        elif args[0] == 'shell' and args[1].endswith('/busybox'):
            return 'armv7l'
        elif args[0] == 'shell' and args[1].endswith('/diamond-target'):
            return json.dumps({'board':'joinet-j13', 'kernel':'3.4.0+', 'flash_enabled':self.status_error})
        elif args != ('reboot',):
            raise AssertionError(args)
        return ''

class DeployTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.stage = Path(self.tmp.name)
        elf = bytearray(64)
        elf[:6] = b'\x7fELF\x01\x01'
        elf[18:20] = b'\x28\x00'
        for name in ('busybox','diamond-target'):
            (self.stage/name).write_bytes(elf)
        self.sha_patch = patch.object(j13, 'BUSYBOX_SHA', hashlib.sha256(elf).hexdigest())
        self.sha_patch.start()
        self.addCleanup(self.sha_patch.stop)
        self.output = contextlib.redirect_stdout(io.StringIO())
        self.output.__enter__()
        self.addCleanup(self.output.__exit__, None, None, None)
    def test_select_single(self):
        self.assertEqual(j13.choose_serial('List of devices attached\nA123\tdevice',None),'A123')
    def test_select_multiple(self):
        with self.assertRaises(j13.DeploymentError): j13.choose_serial('a device\nb device',None)
        self.assertEqual(j13.choose_serial('a device\nb device','b'),'b')
    def test_unauthorized(self):
        with self.assertRaises(j13.DeploymentError): j13.choose_serial('a unauthorized','a')
    def test_identity_mismatch_no_write(self):
        a = FakeADB(mismatch=True)
        with self.assertRaises(j13.DeploymentError): j13.deploy(a,self.stage,yes=True,reboot=True)
        self.assertTrue(all(c[:2] == ('shell','getprop') for c in a.calls))
    def test_dry_run_never_writes(self):
        a=FakeADB(); j13.deploy(a,self.stage,yes=True,reboot=True,dry_run=True)
        self.assertTrue(all(c[0]=='shell' and c[1] in ('getprop','cat') for c in a.calls))
    def test_refuse_confirmation(self):
        a=FakeADB()
        with self.assertRaises(j13.DeploymentError): j13.deploy(a,self.stage,confirm=lambda _: 'no')
        self.assertFalse(any(c[:2]==('shell','mkdir') for c in a.calls))
    def test_reboot_only_after_success(self):
        a=FakeADB(); remote=j13.deploy(a,self.stage,yes=True,reboot=True)
        self.assertTrue(remote.startswith('/data/local/tmp/diamond-j13-'))
        self.assertEqual(a.calls[-1],('reboot',))
        self.assertEqual(sum(c[0]=='pull' for c in a.calls),2)
    def test_identical_second_deploy_no_push(self):
        a=FakeADB(); first=j13.deploy(a,self.stage,yes=True)
        a.calls.clear(); second=j13.deploy(a,self.stage,yes=True)
        self.assertEqual(first,second)
        self.assertEqual(sum(c[0]=='pull' for c in a.calls),2)
        self.assertFalse(any(c[0]=='push' for c in a.calls))
    def test_corrupt_cached_file_requires_fresh_directory(self):
        a=FakeADB(); first=j13.deploy(a,self.stage,yes=True)
        a.remote[first+'/busybox']=b'bad'
        a.calls.clear(); second=j13.deploy(a,self.stage,yes=True)
        self.assertNotEqual(first,second)
        self.assertEqual(a.remote[first+'/busybox'],b'bad')
        self.assertEqual(sum(c[0]=='push' for c in a.calls),2)
    def test_default_no_reboot(self):
        a=FakeADB(); j13.deploy(a,self.stage,yes=True)
        self.assertNotIn(('reboot',),a.calls)
    def test_corrupt_readback_no_execution(self):
        a=FakeADB(corrupt=True)
        with self.assertRaises(j13.DeploymentError): j13.deploy(a,self.stage,yes=True,reboot=True)
        self.assertFalse(any(c[0]=='reboot' or (c[0]=='shell' and c[1].startswith('/data/local/tmp/')) for c in a.calls))
    def test_invalid_status_no_reboot(self):
        a=FakeADB(status_error=True)
        with self.assertRaises(j13.DeploymentError): j13.deploy(a,self.stage,yes=True,reboot=True)
        self.assertNotIn(('reboot',),a.calls)
    def test_bad_local_elf(self):
        (self.stage/'diamond-target').write_bytes(b'bad')
        a=FakeADB()
        with self.assertRaises(j13.DeploymentError): j13.deploy(a,self.stage,yes=True)
        self.assertFalse(any(c[0]=='push' for c in a.calls))
    def test_firmware_role_rejected_without_adb(self):
        with patch.object(j13,'invoke') as invoke, contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as e: j13.main(['diamond','--yes','--reboot'])
            self.assertEqual(e.exception.code,2)
            invoke.assert_not_called()

if __name__=='__main__': unittest.main()
