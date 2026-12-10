import hashlib
import json
from pathlib import Path
import tempfile
import unittest
import zipfile
from image_delta import create_bundle, apply_bundle, plan_files

class DeltaTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.old, self.new, self.bundle, self.out = [self.root/n for n in ('old','new','delta.zip','out')]
        self.old.write_bytes(b'a'*4096+b'b'*4096+b'c'*4096+b'z'*7)
        self.new.write_bytes(b'a'*4096+b'X'*4096+b'Y'*4096+b'z'*7)
    def create(self, board='alcatel-pixi7'):
        return create_bundle(self.new,self.old,self.bundle,board,'apps',4096)
    def test_every_board(self):
        for board in ('alcatel-pixi7','j36-ultra','joinet-j13'):
            self.create(board)
            r=apply_bundle(self.old,self.bundle,self.out,board,'apps')
            self.assertEqual(self.out.read_bytes(),self.new.read_bytes())
            self.assertEqual(r['sha256'],hashlib.sha256(self.new.read_bytes()).hexdigest())
            self.assertEqual(r['changed_bytes'],8192)
            self.assertFalse(r['device_write_performed'])
            self.bundle.unlink(); self.out.unlink()
    def test_bundle_only_changed_blocks(self):
        self.create()
        with zipfile.ZipFile(self.bundle) as z:
            self.assertEqual(set(z.namelist()),{'manifest.json','blocks/000000000001.bin','blocks/000000000002.bin'})
    def test_wrong_board_or_role(self):
        self.create()
        for board,role in [('j36-ultra','apps'),('alcatel-pixi7','splash')]:
            with self.assertRaises(ValueError):apply_bundle(self.old,self.bundle,self.out,board,role)
            self.assertFalse(self.out.exists())
    def test_stale_baseline(self):
        self.create(); self.old.write_bytes(b'x'*self.old.stat().st_size)
        with self.assertRaises(ValueError):apply_bundle(self.old,self.bundle,self.out,'alcatel-pixi7','apps')
        self.assertFalse(self.out.exists())
    def test_corrupt_block(self):
        self.create(); tmp=self.root/'corrupt.zip'
        with zipfile.ZipFile(self.bundle) as source, zipfile.ZipFile(tmp,'w') as target:
            for n in source.namelist():target.writestr(n,b'x'*4096 if n.endswith('000000000001.bin') else source.read(n))
        with self.assertRaises(ValueError):apply_bundle(self.old,tmp,self.out,'alcatel-pixi7','apps')
        self.assertFalse(self.out.exists())
    def test_no_clobber(self):
        self.create();self.out.write_bytes(b'keep')
        with self.assertRaises(ValueError):apply_bundle(self.old,self.bundle,self.out,'alcatel-pixi7','apps')
        self.assertEqual(self.out.read_bytes(),b'keep')
    def test_raw_device_or_symlink_rejected(self):
        link=self.root/'link';link.symlink_to(self.new)
        for source in (Path('/dev/null'), link):
            with self.assertRaises(ValueError):plan_files(source,self.old,'alcatel-pixi7','apps',4096)
    def test_identical(self):
        self.new.write_bytes(self.old.read_bytes());self.create()
        r=apply_bundle(self.old,self.bundle,self.out,'alcatel-pixi7','apps')
        self.assertEqual(r['changed_bytes'],0);self.assertEqual(self.out.read_bytes(),self.old.read_bytes())
