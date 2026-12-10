import contextlib
import importlib.util
import io
import json
from pathlib import Path
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch
from test_j13_diagnostic_deployment import j13

spec = importlib.util.spec_from_file_location('adfu_probe', Path(__file__).resolve().parents[1] / 'device/joinet-j13/adfu-probe.py')
adfu = importlib.util.module_from_spec(spec)
spec.loader.exec_module(adfu)

class DescriptorList(list):
    def __init__(self, children, **fields):
        super().__init__(children)
        self.__dict__.update(fields)

    def __getattr__(self, name):
        # A descriptor-only probe must never call a state-changing operation.
        raise AssertionError('unexpected descriptor access: ' + name)


def device(*, address=0x82, packet=512, protocol=255, extra=False):
    intf = DescriptorList([NS(bEndpointAddress=0x01,bmAttributes=2,wMaxPacketSize=512),
                           NS(bEndpointAddress=address,bmAttributes=2,wMaxPacketSize=packet)],
                          bInterfaceNumber=0,bAlternateSetting=0,bInterfaceClass=255,
                          bInterfaceSubClass=255,bInterfaceProtocol=protocol)
    cfg=DescriptorList([intf]+([intf] if extra else []), bConfigurationValue=1)
    return DescriptorList([cfg], idVendor=0x10d6,idProduct=0x10d6,bNumConfigurations=1)

class Tests(unittest.TestCase):
    def run_main(self, devices, args=None):
        out,err=io.StringIO(),io.StringIO()
        def find(**kw):
            self.assertEqual(kw, {'find_all':True,'idVendor':0x10d6,'idProduct':0x10d6})
            return iter(devices)
        with contextlib.redirect_stdout(out),contextlib.redirect_stderr(err):
            rc=adfu.main(args or [],find=find)
        return rc,out.getvalue(),err.getvalue()

    def test_matching_descriptors_not_flash_authority(self):
        rc,out,_=self.run_main([device()]); self.assertEqual(rc,0)
        report=json.loads(out); self.assertTrue(report['descriptor_match'])
        for k in ('board_identity_verified','recovery_protocol_verified','physical_offsets_verified','partition_access_supported','flash_enabled','reboot_supported'):
            self.assertFalse(report[k])
    def test_wrong_endpoint(self):
        rc,out,_=self.run_main([device(address=0x83)]);self.assertEqual(rc,2);self.assertFalse(json.loads(out)['descriptor_match'])
    def test_wrong_packet(self): self.assertEqual(self.run_main([device(packet=64)])[0],2)
    def test_wrong_protocol(self): self.assertEqual(self.run_main([device(protocol=0)])[0],2)
    def test_extra_interface(self): self.assertEqual(self.run_main([device(extra=True)])[0],2)
    def test_absent(self):
        rc,out,err=self.run_main([]);self.assertEqual(rc,1);self.assertEqual(out,'');self.assertIn('Volume Up',err)
    def test_ambiguous(self):
        rc,out,err=self.run_main([device(),device()]);self.assertEqual(rc,1);self.assertEqual(out,'');self.assertIn('Multiple',err)
    def test_wait(self):
        ticks=[0.0]; attempts=[]
        def find(**kw):
            attempts.append(kw);return [] if len(attempts)==1 else [device()]
        def sleep(n):ticks[0]+=n
        self.assertTrue(adfu.probe(find,1,now=lambda:ticks[0],sleep=sleep)['descriptor_match']);self.assertEqual(len(attempts),2)
    def test_wait_timeout(self):
        ticks=[0.0]
        def sleep(n): ticks[0]+=n
        with self.assertRaises(adfu.ProbeError):adfu.probe(lambda **kw:[],1,now=lambda:ticks[0],sleep=sleep)
        self.assertEqual(ticks[0],1)
    def test_reject_reboot_flag(self):
        with contextlib.redirect_stderr(io.StringIO()),self.assertRaises(SystemExit):adfu.main(['--reboot'],find=lambda **kw:self.fail('unexpected USB query'))
    def test_native_partition_refused(self):
        with patch.object(j13,'invoke',side_effect=AssertionError('unexpected ADB access')),contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(j13.main(['partition','list','--transport','adfu']),1)
    def test_native_dump_refused(self):
        with patch.object(j13,'invoke',side_effect=AssertionError('unexpected ADB access')),contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(j13.main(['partition','dump','actc','--output','not-created.img','--transport','adfu','--yes']),1)

if __name__=='__main__':unittest.main()
