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
    @unittest.skipUnless((flash.RELEASE/"j36-ultra/boot.img").exists(),"run make release first")
    def test_j36_lk_pairing(self):
        board = "j36-ultra"
        source = flash.RELEASE / board
        boot = flash.checked_image(board, source)
        info = json.loads((source/"image.json").read_text())
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for offset in (64, 2048+8, 2560+44, 2560+64):
                with self.subTest(offset=offset):
                    broken = bytearray(boot)
                    broken[offset] ^= 1
                    (folder/"boot.img").write_bytes(broken)
                    # Even a consistent manifest cannot make incompatible
                    # MTK headers, startup arguments or worker markers valid.
                    manifest = dict(info, boot_sha256=flash.sha(broken),
                                    sha256=flash.sha(broken[2560:2560+info["bytes"]]))
                    (folder/"image.json").write_text(json.dumps(manifest))
                    with self.assertRaisesRegex(ValueError,"RAM64 LK|USB parking"):
                        flash.checked_image(board, folder)

    @unittest.skipUnless(all((flash.RELEASE/name/"boot.img").exists() for name in flash.BOARDS)
                         and (flash.RELEASE/"j36-ultra/ram64-lk.img").exists(),"run make release first")
    def test_release_publishes_the_j36_pair_together(self):
        board = "j36-ultra"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            package = root / "boards"
            with patch.object(build.layout, "BOARDS", package):
                lk = flash.RELEASE/board/"ram64-lk.img"
                build.publish_boards(flash.RELEASE, lk)
                self.assertEqual(flash.checked_lk(package/board), lk.read_bytes())
                self.assertEqual({file.name for file in (package/board).iterdir()},
                                 {"ram64-lk.img", "image.json", "boot.img"})
                # A failed replacement must retain the previous complete pair.
                broken = root / "wrong.img"
                broken.write_bytes(b"truncated")
                with self.assertRaisesRegex(ValueError, "Truncated J36 LK"):
                    build.publish_boards(flash.RELEASE, broken)
                self.assertEqual(flash.checked_lk(package/board), lk.read_bytes())
                self.assertEqual(flash.checked_image(board, package/board),
                                 (flash.RELEASE/board/"boot.img").read_bytes())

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
            for file in ("boot.img","image.json"):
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
            for file in ("boot.img","image.json"):
                shutil.copyfile(flash.RELEASE/board/file,folder/file)
            flash.checked_image(board,folder)
            manifest = folder/"image.json"
            info = json.loads(manifest.read_text())
            info["extra_ranges"][-1][1] += 65536
            manifest.write_text(json.dumps(info))
            with self.assertRaisesRegex(ValueError,"mismatch"):
                flash.checked_image(board,folder)

    def test_default_never_writes(self):
        with patch.object(flash,"checked_image",return_value=b"test") as check, \
             patch.object(flash,"diamond_boot",return_value=b"backup"), \
             patch.object(flash.subprocess,"run") as run:
            flash.install("j36-ultra")
            check.assert_called_once_with("j36-ultra",flash.RELEASE/"j36-ultra")
            run.assert_called_once()
            self.assertIn("--dry-run",run.call_args.args[0])
            run.reset_mock()
            with patch("builtins.input",return_value="wrong"),self.assertRaises(ValueError):
                flash.install("j36-ultra",write=True)
            run.assert_called_once()
            self.assertIn("--dry-run",run.call_args.args[0])

    def test_boot_writes_request_verification(self):
        for board in ("j36-ultra", "alcatel-pixi7"):
            with self.subTest(board=board), patch.object(flash,"checked_image",return_value=b"test"), \
                 patch.object(flash,"diamond_boot",return_value=b"backup"), \
                 patch("builtins.input",return_value=board), patch.object(flash.subprocess,"run") as run:
                flash.install(board,write=True)
                self.assertNotIn("--dry-run",run.call_args.args[0])
                self.assertIn("--verify",run.call_args.args[0])
        with patch("recovery.check_backups"), patch("recovery.verified_file"), patch("recovery.Recovery") as peer:
            flash.install("joinet-j13",write=True,restore=True)
            self.assertTrue(peer.return_value.install.call_args.kwargs["verify"])

    def test_smp_alias_uses_the_same_release(self):
        for board in ("j36-ultra", "alcatel-pixi7"):
            with patch.object(flash,"checked_image",return_value=b"test") as check, \
                 patch.object(flash,"diamond_boot",return_value=b"backup"), \
                 patch.object(flash.subprocess,"run") as run:
                flash.install(board,smp=True)
                check.assert_called_once_with(board,flash.RELEASE/board)
                self.assertIn("--dry-run",run.call_args.args[0])

    @unittest.skipUnless((flash.RELEASE/"j36-ultra/boot.img").exists(),"run make release first")
    def test_stale_cpu_and_parking_profiles_are_rejected(self):
        for board,cores,marker in (("j36-ultra",8,68),("alcatel-pixi7",4,64)):
            with self.subTest(board=board), tempfile.TemporaryDirectory() as tmp:
                folder=Path(tmp)
                for name in ("boot.img","image.json"):
                    shutil.copyfile(flash.RELEASE/board/name,folder/name)
                manifest=folder/"image.json"
                info=json.loads(manifest.read_text())
                self.assertEqual(info["max_cores"],cores)
                for key,value in (("max_cores",1),("smp_version",1),("charge_park","old")):
                    manifest.write_text(json.dumps({**info,key:value}))
                    with self.assertRaises(ValueError):
                        flash.checked_image(board,folder)
                manifest.write_text(json.dumps(info))
                worker=folder/"boot.img"
                marker += 2048 + (512 if board=="j36-ultra" else 0)
                payload=bytearray(worker.read_bytes())
                payload[marker:marker+4]=b"OLD!"
                worker.write_bytes(payload)
                with self.assertRaisesRegex(ValueError,"multicore"):
                    flash.checked_image(board,folder)
