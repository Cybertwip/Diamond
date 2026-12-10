import tempfile
import unittest
from pathlib import Path
from image_manifest import image_manifest, compare

class ImageManifestTest(unittest.TestCase):
    def test_identical_and_adjacent(self):
        with tempfile.TemporaryDirectory() as root:
            a,b = Path(root)/'a',Path(root)/'b'
            a.write_bytes(b'a'*4096*4+b'x'*13)
            b.write_bytes(b'a'*4096+b'b'*8192+b'a'*4096+b'y'*13)
            x,y=image_manifest(a,4096),image_manifest(b,4096)
            self.assertEqual(compare(x,x,8192)['changed_bytes'],0)
            p=compare(y,x,8192)
            self.assertEqual(p['changed_bytes'],8192+13)
            self.assertEqual([(r['image_offset'],r['bytes']) for r in p['ranges']],[(4096,8192),(16384,13)])
            data=bytearray(a.read_bytes())
            for r in p['ranges']:
                at,n=r['image_offset'],r['bytes'];data[at:at+n]=b.read_bytes()[at:at+n]
            self.assertEqual(data,b.read_bytes())
    def test_group_limit(self):
        with tempfile.TemporaryDirectory() as root:
            a,b=Path(root)/'a',Path(root)/'b'
            a.write_bytes(b'a'*12288);b.write_bytes(b'b'*12288)
            self.assertEqual(len(compare(image_manifest(a,4096),image_manifest(b,4096),4096)['ranges']),3)
    def test_invalid_sizes(self):
        with tempfile.TemporaryDirectory() as root:
            a,b=Path(root)/'a',Path(root)/'b'
            a.write_bytes(b'a'*4096);b.write_bytes(b'b'*4097)
            with self.assertRaises(ValueError):compare(image_manifest(a),image_manifest(b))
            with self.assertRaises(ValueError):image_manifest(a,5000)
            with self.assertRaises(ValueError):image_manifest(Path('/dev/null'))

    def test_plan_is_offset_stable_and_deterministic(self):
        with tempfile.TemporaryDirectory() as root:
            a,b = Path(root)/'a',Path(root)/'b'
            a.write_bytes(b'a'*4096+b'b'*4096+b'c'*4096+b'd'*4096)
            b.write_bytes(b'z'*4096+b'b'*4096+b'q'*4096+b'd'*4096)
            x,y=image_manifest(a,4096),image_manifest(b,4096)
            p=compare(y,x,16384)
            self.assertEqual(p,compare(y,x,16384))
            self.assertEqual(p['range_count'],2)
            self.assertEqual(p['changed_blocks'],2)
            self.assertEqual(p['ranges'][1]['image_offset'],8192)
            self.assertEqual(p['ranges'][1]['expected_previous_sha256_blocks'],[x['chunks'][2]])
            self.assertEqual(p['ranges'][1]['sha256_blocks'],[y['chunks'][2]])
            self.assertTrue(p['planning_only'])

    def test_no_manifest_commit_on_partial_update(self):
        from image_manifest import verified_manifest
        with tempfile.TemporaryDirectory() as root:
            a,b=Path(root)/'a',Path(root)/'b'
            a.write_bytes(b'a'*4096+b'b'*4096)
            b.write_bytes(b'a'*4096+b'c'*4096)
            x,y=image_manifest(a,4096),image_manifest(b,4096)
            with self.assertRaises(ValueError):verified_manifest(x,y)
            self.assertEqual(verified_manifest(x,x)['manifest'],x)

    def test_reject_malformed_manifest(self):
        with tempfile.TemporaryDirectory() as root:
            a=Path(root)/'a';a.write_bytes(b'a'*4096)
            x=image_manifest(a,4096)
            for bad in (dict(x,chunks=[]),dict(x,sha256='oops'),dict(x,bytes=0),dict(x,block_bytes=3)):
                with self.assertRaises(ValueError):compare(x,bad,4096)

    def test_board_labels_are_neutral_and_bound_to_digest(self):
        from image_manifest import BOARDS
        with tempfile.TemporaryDirectory() as root:
            a,b=Path(root)/'a',Path(root)/'b'
            a.write_bytes(b'a'*8192); b.write_bytes(b'b'*4096+b'a'*4096)
            x,y=image_manifest(a,4096),image_manifest(b,4096)
            plans=[compare(y,x,4096,board=board,role='apps') for board in sorted(BOARDS)]
            for plan in plans:
                self.assertEqual(plan['ranges'],plans[0]['ranges'])
                self.assertTrue(plan['planning_only'])
                self.assertFalse(plan['target_verified'])
                self.assertEqual(plan['image_role'],'apps')
            self.assertEqual(len({p['plan_sha256'] for p in plans}),len(BOARDS))
            self.assertEqual(compare(y,x,4096,board='alcatel-9006w',role='apps')['board'],'alcatel-pixi7')
            for opts in ({'board':'j36-ultra'}, {'role':'apps'}, {'board':'unknown','role':'apps'}, {'board':'j36-ultra','role':'unknown'}):
                with self.assertRaises(ValueError): compare(y,x,4096,**opts)
