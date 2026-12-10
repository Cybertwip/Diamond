import contextlib
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from test_j13_diagnostic_deployment import j13

class FakePartition:
    def __init__(self, ro=True):self.ro=ro;self.calls=[]
    def __call__(self,*args,**kwargs):
        self.calls.append(args)
        if args[:2]==('shell','getprop'):return j13.EXPECTED[args[2]]
        if args[:2]!=('shell','cat'):raise AssertionError(args)
        p=args[2]
        if p=='/proc/sys/kernel/osrelease':return '3.4.0+'
        if p=='/proc/partitions':return '93 16 1 actc\n93 24 2 actd\n93 56 1 acth\n'
        if p=='/proc/mounts':return '/dev/block/actc /system ext4 '+('ro' if self.ro else 'rw')+',noatime 0 0\n/dev/block/actd /data ext4 rw 0 0\n/dev/block/acth /system/vendor/app vfat ro 0 0\n'
        if p.endswith('/size'):return '4' if '/actd/' in p else '2'
        raise j13.DeploymentError('Attribute absent')

class PartitionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.out=Path(self.tmp.name)/'backup.img'
        self.p=patch.object(j13,'BACKUP_VOLUMES',{'actc':('/system','ext4',1),'acth':('/system/vendor/app','vfat',1)});self.p.start();self.addCleanup(self.p.stop)
    def reader(self,device,size,out):
        self.assertIn(device,('/dev/block/actc','/dev/block/acth'));out.write_bytes(b'a'*size)
    def test_inventory(self):
        rows=j13.partition_inventory(FakePartition())['volumes']
        self.assertEqual([r['name'] for r in rows],['actc','actd','acth'])
        self.assertEqual([r['backup_supported'] for r in rows],[True,False,True])
        self.assertTrue(all(r['physical_offset_bytes'] is None for r in rows))
    def test_backup(self):
        result=j13.dump_partition(FakePartition(),self.reader,'actc',self.out,yes=True)
        self.assertEqual(self.out.stat().st_size,1024);self.assertFalse(result['flash_authorized']);self.assertTrue(self.out.with_suffix('.img.json').exists())
    def test_sensitive_or_unknown_volumes_rejected(self):
        for name in ['acta','actb','actd','acte','actg','/dev/block/actc']:
            with self.assertRaises(j13.DeploymentError):j13.dump_partition(FakePartition(),self.reader,name,self.out,yes=True)
    def test_writable_mount_rejected(self):
        with self.assertRaises(j13.DeploymentError):j13.dump_partition(FakePartition(False),self.reader,'actc',self.out,yes=True)
        self.assertFalse(self.out.exists())
    def test_short_read(self):
        with self.assertRaises(j13.DeploymentError):j13.dump_partition(FakePartition(),lambda d,n,p:p.write_bytes(b'bad'),'actc',self.out,yes=True)
        self.assertFalse(self.out.exists())
    def test_no_overwrite(self):
        self.out.write_bytes(b'keep')
        with self.assertRaises(j13.DeploymentError):j13.dump_partition(FakePartition(),self.reader,'actc',self.out,yes=True)
        self.assertEqual(self.out.read_bytes(),b'keep')
    def test_layout_changes(self):
        fake=FakePartition()
        def mutate(d,n,p):self.reader(d,n,p);fake.ro=False
        with self.assertRaises(j13.DeploymentError):j13.dump_partition(fake,mutate,'actc',self.out,yes=True)
        self.assertFalse(self.out.exists())
