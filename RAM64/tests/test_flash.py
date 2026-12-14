"""Offline checks for the installer. No device discovery."""
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import flash
import build


class Install(unittest.TestCase):
    def test_job_range(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            job = folder/"job.json"
            job.write_text(json.dumps(dict(left=[[-511]*32],right=[[511]]*32)))
            self.assertEqual(build.boot_job(job,folder),[[-511*511*32]])
            for matrix in ([[512]], [[1.5]], [[]], [[2],[1,2]]):
                job.write_text(json.dumps(dict(left=matrix,right=[[1]])))
                with self.assertRaises(ValueError):
                    build.boot_job(job,folder)

    @unittest.skipUnless((flash.RELEASE/"joinet-j13/boot.img").exists(),"run make release first")
    def test_wrong_board_and_corruption(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for file in ("boot.img","worker.bin","image.json"):
                shutil.copyfile(flash.RELEASE/"joinet-j13"/file,folder/file)
            with self.assertRaises(ValueError):
                flash.checked_image("alcatel-pixi7",folder)
            image = folder/"boot.img"
            image.write_bytes(image.read_bytes()[:-1])
            with self.assertRaises(ValueError):
                flash.checked_image("joinet-j13",folder)

    @unittest.skipUnless((flash.RELEASE/"alcatel-pixi7/boot.img").exists(),"run make release first")
    def test_mismatched_pool_manifest(self):
        board = "alcatel-pixi7"
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for file in ("boot.img","worker.bin","image.json"):
                shutil.copyfile(flash.RELEASE/board/file,folder/file)
            flash.checked_image(board,folder)
            manifest = folder/"image.json"
            info = json.loads(manifest.read_text())
            info["extra_ranges"][-1][1] += 65536
            manifest.write_text(json.dumps(info))
            with self.assertRaisesRegex(ValueError,"mismatch"):
                flash.checked_image(board,folder)

    def test_default_never_writes(self):
        with patch.object(flash,"checked_image",return_value=b"test"), \
             patch.object(flash,"diamond_boot",return_value=b"backup"), \
             patch.object(flash.subprocess,"run") as run:
            flash.install("j36-ultra")
            run.assert_called_once()
            self.assertIn("--dry-run",run.call_args.args[0])
            run.reset_mock()
            with patch("builtins.input",return_value="wrong"),self.assertRaises(ValueError):
                flash.install("j36-ultra",write=True)
            run.assert_called_once()
            self.assertIn("--dry-run",run.call_args.args[0])
