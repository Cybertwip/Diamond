# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Exercise release selection, signing and draft publication without GitHub I/O."""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / ".github/scripts"))
import monthly_firmware as monthly
sys.path.pop(0)

REF = "refs/heads/master"
SHA = "8" * 40
TAG = "diamond-2027.01"
CUTOFF = datetime(2027, 1, 26, tzinfo=timezone.utc)


def push(day, revision, number=1, ref=REF):
    return {"ref": ref, "after": revision, "before": "1" * 40,
            "id": number, "timestamp": day + "Z"}


class MonthlySelection(unittest.TestCase):
    @patch.object(subprocess, "run")
    def test_use_server_ref_timestamps_and_final_default_branch_head(self, run):
        events = [push("2027-01-25T23:59:59", SHA, number=5),
                  push("2027-01-25T23:59:59", "6" * 40, number=4),
                  push("2027-01-25T23:59:59", "7" * 40, number=6, ref="refs/heads/other"),
                  push("2027-01-26T00:00:00", "9" * 40, number=7)]
        run.return_value.returncode = 1
        selected = monthly.cutoff_revision(CUTOFF, REF, events, "diamond-2026.12")
        self.assertEqual(selected, SHA)
        self.assertEqual(run.call_args_list[0].args[0], ["git", "merge-base", "--is-ancestor", SHA, "HEAD"])
        self.assertIn("refs/tags/diamond-2026.12^{commit}", run.call_args.args[0])

    @patch.object(subprocess, "run")
    def test_bootstrap_includes_previous_cooldown_and_skips_unchanged_sources(self, run):
        events = [push("2026-12-25T23:59:59", "2" * 40)]
        self.assertIsNone(monthly.cutoff_revision(CUTOFF, REF, events, None))
        run.assert_not_called()
        events.append(push("2026-12-26T00:00:00", SHA))
        run.return_value.returncode = 1
        self.assertEqual(monthly.cutoff_revision(CUTOFF, REF, events, None), SHA)
        self.assertIn(events[-1]["before"], run.call_args.args[0])
        run.return_value.returncode = 0
        self.assertIsNone(monthly.cutoff_revision(CUTOFF, REF, events, "diamond-2026.11"))

    def test_path_filter_ignores_docs_and_covers_apps_board_and_tool_code(self):
        with tempfile.TemporaryDirectory() as temp:
            subprocess.run(["git", "init", "-q", temp], check=True)
            def git(*args, data=b""):
                return subprocess.check_output(["git", "-C", temp, *args], input=data).decode().strip()
            empty = git("mktree")
            for name in ("README.md", "device/README.md", "tests/test.py", "apps/main.py",
                         "device/common/update_package.py", "tools/main.go", "Makefile"):
                path = Path(temp) / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("change\n")
                git("read-tree", "--empty")
                git("add", name)
                changed = git("diff", "--cached", "--name-only", empty, "--", *monthly.SOURCES)
                self.assertEqual(changed, "" if name.endswith(".md") or name.startswith("tests/") else name)

    @patch.object(monthly, "api")
    def test_published_tag_stops_rebuild_even_on_reruns(self, api):
        api.side_effect = [{"created_at": "2027-01-27T12:00:00Z"}, [{"tag_name": TAG, "draft": False}]]
        with patch.dict(os.environ, GITHUB_RUN_ID="42"):
            monthly.plan()
        self.assertEqual(api.call_count, 2)

    def test_scheduled_release_uses_the_cutoff_sha_for_every_build(self):
        nightly = (ROOT / ".github/workflows/nightly-firmware.yml").read_text()
        workflow = (ROOT / ".github/workflows/monthly-firmware.yml").read_text()
        revision = "$" + "{{ inputs.source_sha || github.sha }}"
        self.assertEqual(nightly.count("ref: " + revision), 2)
        self.assertEqual(nightly.count("source_sha: " + revision), 6)
        for board, bits in (("j36-ultra", 32), ("alcatel-pixi7", 32), ("alcatel-pixi7", 64)):
            job = nightly.split(f"\n  {board}-arm{bits}:\n")[1].split("\n\n")[0]
            self.assertIn(f"needs: apps-arm{bits}", job)
            self.assertIn("uses: ./.github/workflows/firmware-board.yml", job)
            self.assertIn("source_sha: " + revision, job)
            self.assertIn("board: " + board, job)
            self.assertIn(f"bits: {bits}", job)
        for component in ("apps", "board"):
            called = (ROOT / f".github/workflows/firmware-{component}.yml").read_text()
            self.assertIn("ref: " + "$" + "{{ inputs.source_sha }}", called)
        j13 = nightly.split("\n  joinet-j13-arm32:\n")[1].split("\n\n")[0]
        self.assertIn("needs: [joinet-j13-inputs, apps-arm32]", j13)
        self.assertIn("board: joinet-j13", j13)
        self.assertIn("bits: 32", j13)
        self.assertNotIn("J13_STOCK_URL", nightly + workflow)
        self.assertIn("uses: ./.github/workflows/nightly-firmware.yml", workflow)
        self.assertIn("26-28 * *", workflow)
        self.assertNotIn("workflow_dispatch:", workflow)
        self.assertIn("github.repository == 'cybertwip/Diamond'", workflow)
        self.assertIn("needs.firmware.result == 'success'", workflow)
        self.assertEqual(workflow.count("contents: write"), 1)


@unittest.skipUnless(shutil.which(monthly.split_ctw.openssl()), "OpenSSL required")
class MonthlyArtifacts(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.artifacts, self.output = self.root / "download", self.root / "assets"
        self.artifacts.mkdir()
        self.common = self.root / "device/common"
        self.common.mkdir(parents=True)
        for name in ("update_package.py", "release_package.py", "split_ctw.py", "ctw_contents.py", "ctw_components.py"):
            shutil.copyfile(monthly.COMMON / name, self.common / name)
        self.public = self.root / "device/j36-ultra/resources/update-public.pem"
        self.public.parent.mkdir(parents=True)
        self.key = self.root / "temporary.pem"
        openssl = monthly.split_ctw.openssl()
        subprocess.run([openssl, "genpkey", "-algorithm", "Ed25519", "-out", self.key], check=True)
        subprocess.run([openssl, "pkey", "-in", self.key, "-pubout", "-out", self.public], check=True)
        self.keys = dict(key=self.key, public_key=self.public)

    def fixtures(self):
        ctw = monthly.split_ctw
        stock = b"test-recovery"
        device = self.root / "device/joinet-j13/device.json"
        device.parent.mkdir()
        device.write_text(json.dumps({"boot": {"stock_boot_sha256": hashlib.sha256(stock).hexdigest()}}))
        for bits, components in monthly.COMPONENTS.items():
            for component in components:
                if component == "apps":
                    source = self.artifacts / f"apps-arm{bits}"
                    source.mkdir()
                    image = source / "apps.img"
                    image.write_bytes(ctw.PART.pack(b"DMAPP003", bits, 2) + bytes(2048))
                    shared = monthly.release_package.file_record(source, "apps.img")
                    ctw.publish_apps(image, source / "update", bits, 2, **self.keys)
                else:
                    source = self.artifacts / f"boot-{component}-arm{bits}"
                    source.mkdir()
                    image = source / "boot.img"
                    image.write_bytes(b"ANDROID!" + component.encode())
                    ctw.publish_boot(image, source / "update.ctw", bits, component, 1, **self.keys)
                    (source / "release.json").write_text(json.dumps(
                        {"board": component, "images": {"apps": shared}}))
                    for name in monthly.BOARD_FILES[component]:
                        (source / name).write_bytes(stock if name == "stock-boot.img" else b"fixture")
                monthly.release_package.write_checksums(source)
        for platform in monthly.PLATFORMS:
            bundle = self.artifacts / f"tools-{platform}"
            bundle.mkdir()
            names = ("flash.exe", "diamond-debug.py", "libusb-1.0.dll") if platform == "windows" else (
                "flash", "diamond-debug")
            for name in names:
                (bundle / name).write_bytes(b"tool")
            for name in (*monthly.STREAM_FILES[platform], "README.md"):
                path = self.artifacts / f"stream-{platform}" / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"stream")

    def sign_checksums(self):
        subprocess.run(["bash", ROOT / ".github/scripts/sign-firmware-update.sh", "checksums", self.output],
                       check=True, cwd=self.root, env=dict(os.environ, DIAMOND_UPDATE_KEY=self.key.read_text(),
                                                          RUNNER_TEMP=str(self.root)))

    def component_fixture(self, bits, *, version=2, slug="books", component_arch=None, repeated=False):
        ctw, app = monthly.split_ctw, monthly.ctw_components
        source = self.artifacts / f"apps-arm{bits}"
        update = source / "update"
        if not (update / "full").exists():
            update.rename(source / "full")
            update.mkdir()
            (source / "full").rename(update / "full")
            (update / ctw.CONTENTS_FILE).write_text(ctw.CONTENTS_TITLE + "\n")
        folder = update / slug
        folder.mkdir()
        arch = component_arch or bits
        name = f"opt/diamond/runtime/apps/{slug}".encode()
        size = 3 * ctw.BLOCK + 9 if repeated else 17
        record = app.RECORD.pack(app.FILE, len(name), 0o755, size) + name
        hashes, unique = [], {}
        for block in app._blocks([record, bytes(size)]):
            digest = hashlib.sha256(block).digest()
            part = ctw.PART.pack(ctw.PART_MAGIC, arch, version) + block
            (folder / (digest.hex() + ".ctw")).write_bytes(part)
            hashes.append(digest)
            unique[digest] = part
        body = app.HEADER.pack(app.MAGIC, arch, version, size + len(record), ctw.BLOCK, 1, slug.encode())
        body += b"".join(hashes)
        signed = body + ctw._signature(body, **self.keys)
        (folder / app.MANIFEST).write_bytes(signed)
        monthly.release_package.write_checksums(source)
        return signed + b"".join(unique.values())

    def test_per_app_packs_and_signed_inventory(self):
        self.fixtures()
        expected = {
            "diamond-arm-app-books.ctwpack": self.component_fixture(32, repeated=True),
            "diamond-arm-app-windows.ctwpack": self.component_fixture(32, slug="windows"),
            "diamond-arm-app-system-runtime.ctwpack": self.component_fixture(32, slug="system-runtime"),
            "diamond-arm-app-launcher-runtime.ctwpack": self.component_fixture(32, slug="launcher-runtime"),
            "diamond-arm-app-windows-runtime.ctwpack": self.component_fixture(32, slug="windows-runtime"),
            "diamond-arm64-app-books.ctwpack": self.component_fixture(64),
            "diamond-arm64-app-system-runtime.ctwpack": self.component_fixture(64, slug="system-runtime"),
        }
        with patch.object(monthly, "COMMON", self.common):
            monthly.package(self.artifacts, self.output)
        self.sign_checksums()
        listed = (self.output / "SHA256SUMS").read_text().splitlines()
        self.assertEqual(len(listed), 18 + len(expected))
        for name, content in expected.items():
            self.assertEqual((self.output / name).read_bytes(), content)
            self.assertIn(f"{hashlib.sha256(content).hexdigest()}  {name}", listed)
        for bits, arch in ((32, "arm"), (64, "arm64")):
            full = self.artifacts / f"apps-arm{bits}/update/full"
            index = (full / "apps.ctw").read_bytes()
            part = next(p for p in full.glob("*.ctw") if p.name != "apps.ctw")
            self.assertEqual((self.output / f"diamond-{arch}-apps.ctwpack").read_bytes(),
                             index + part.read_bytes())
        with patch.object(monthly, "MAX_ASSETS", len(listed) + 1), self.assertRaisesRegex(ValueError, "Too many"):
            list(monthly.files(self.output))
        for slug in ("unknown--slug", "usr-bin", "arm-linux-gnueabihf-libraries"):
            asset = self.output / f"diamond-arm-app-{slug}.ctwpack"
            asset.write_bytes(b"bad")
            with self.assertRaisesRegex(ValueError, "Unexpected release asset"):
                list(monthly.files(self.output))
            asset.unlink()
        (self.output / "diamond-arm64-app-system-runtime.ctwpack").unlink()
        with self.assertRaisesRegex(ValueError, "Missing system-runtime"):
            list(monthly.files(self.output))

    def test_release_requires_app_dependencies_and_rejects_raw_components(self):
        self.fixtures()
        source = self.artifacts / "apps-arm32"
        self.component_fixture(32, slug="windows")
        for dependency in monthly.ctw_components.RUNTIMES:
            with self.assertRaisesRegex(ValueError, f"Missing {dependency}"):
                monthly.apps_inputs(source)
            self.component_fixture(32, slug=dependency)
        monthly.apps_inputs(source)
        self.component_fixture(32, slug="usr-bin")
        with self.assertRaisesRegex(ValueError, "Unexpected entry"):
            monthly.apps_inputs(source)

    def test_component_pack_rejects_mismatched_or_damaged_parts(self):
        self.fixtures()
        self.component_fixture(32, slug="books", version=3)
        self.component_fixture(32, slug="system-runtime", component_arch=64)
        self.component_fixture(32, slug="music")
        self.component_fixture(32, slug="usr-bin")
        source = self.artifacts / "apps-arm32"
        broken = next((source / "update/music").glob("?" * 64 + ".ctw"))
        broken.write_bytes(broken.read_bytes() + b"extra")
        for slug in ("books", "system-runtime", "music", "usr-bin", "../bad"):
            with self.subTest(slug=slug):
                dest = self.root / "output.ctwpack"
                result = subprocess.run([sys.executable, self.common / "update_package.py", "pack", source,
                                         "32", "app-" + slug, dest], capture_output=True, text=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("ValueError", result.stderr)
                self.assertFalse(dest.exists())

    @unittest.skipUnless(shutil.which("sha256sum"), "sha256sum required")
    def test_boot_signing_accepts_flat_and_full_indexes(self):
        self.fixtures()
        board = self.artifacts / "boot-j36-ultra-arm32"
        (board / "ctw-version.txt").write_text("2\n")
        monthly.release_package.write_checksums(board)
        shutil.copytree(self.artifacts / "apps-arm32", self.root / "apps")
        for layout in ("legacy", "full"):
            if layout == "full":
                update = self.root / "apps/update"
                update.rename(self.root / "full")
                update.mkdir()
                (self.root / "full").rename(update / "full")
            with self.subTest(layout=layout):
                subprocess.run(["bash", ROOT / ".github/scripts/sign-firmware-update.sh",
                                "boot", board, "32", "j36-ultra"], check=True, cwd=self.root,
                               env=dict(os.environ, DIAMOND_UPDATE_KEY=self.key.read_text(), RUNNER_TEMP=str(self.root)))

    def test_real_packs_and_portable_layout(self):
        self.fixtures()
        with patch.object(monthly, "COMMON", self.common):
            monthly.package(self.artifacts, self.output)
        self.sign_checksums()
        self.assertEqual(len(list(monthly.files(self.output))), 18)
        packs = {p.name for p in self.output.glob("*.ctwpack")}
        self.assertEqual(packs, {"diamond-arm-apps.ctwpack", "diamond-arm64-apps.ctwpack",
                                 "diamond-arm-alcatel-pixi7.ctwpack", "diamond-arm64-alcatel-pixi7.ctwpack",
                                 "diamond-arm-j36-ultra.ctwpack", "diamond-arm-joinet-j13.ctwpack"})
        for arch in ("arm", "arm64"):
            with zipfile.ZipFile(self.output / f"diamond-{arch}-apps.zip") as archive:
                self.assertEqual(archive.namelist(), [f"{arch}/apps.img", f"{arch}/apps.img.sha256"])
                digest = hashlib.sha256(archive.read(f"{arch}/apps.img")).hexdigest()
                self.assertEqual(archive.read(f"{arch}/apps.img.sha256"), f"{digest}  apps.img\n".encode())
        with zipfile.ZipFile(self.output / "diamond-arm-joinet-j13.zip") as archive:
            self.assertIn("arm/joinet-j13/splash.img", archive.namelist())
        with zipfile.ZipFile(self.output / "diamond-tools-linux.zip") as archive:
            self.assertTrue((archive.getinfo("tools/linux/flash").external_attr >> 16) & 0o111)
        for platform in monthly.PLATFORMS:
            with zipfile.ZipFile(self.output / f"diamond-stream-{platform}.zip") as archive:
                for name in monthly.STREAM_FILES[platform]:
                    info = archive.getinfo(f"stream/{platform}/{name}")
                    if name.endswith("diamond-stream"):
                        self.assertTrue((info.external_attr >> 16) & 0o111)
        with patch.object(monthly, "LIMIT", 10), self.assertRaisesRegex(ValueError, "2 GiB"):
            list(monthly.files(self.output))

    def test_missing_stream_icon_prevents_packaging(self):
        self.fixtures()
        (self.artifacts / "stream-macos/Diamond Stream.app/Contents/Resources/Diamond.icns").unlink()
        with patch.object(monthly, "COMMON", self.common), self.assertRaisesRegex(ValueError, "macos stream"):
            monthly.package(self.artifacts, self.output)
        self.assertFalse((self.output / "SHA256SUMS").exists())

    def test_unsigned_input_prevents_packaging(self):
        self.fixtures()
        source = self.artifacts / "apps-arm32"
        (source / "update/apps.ctw").unlink()
        with self.assertRaises(ValueError):
            monthly.package(self.artifacts, self.output)
        self.assertFalse((self.output / "SHA256SUMS").exists())

    def test_mismatched_board_and_apps_artifacts_prevent_packaging(self):
        self.fixtures()
        source = self.artifacts / "boot-alcatel-pixi7-arm32"
        receipt = source / "release.json"
        changed = json.loads(receipt.read_text())
        changed["images"]["apps"]["sha256"] = "a" * 64
        receipt.write_text(json.dumps(changed))
        monthly.release_package.write_checksums(source)
        with patch.object(monthly, "COMMON", self.common), self.assertRaisesRegex(ValueError, "shared apps"):
            monthly.package(self.artifacts, self.output)
        self.assertFalse((self.output / "SHA256SUMS").exists())

    def test_retry_draft_only_after_all_remote_assets_match(self):
        self.fixtures()
        with patch.object(monthly, "COMMON", self.common):
            monthly.package(self.artifacts, self.output)
        self.sign_checksums()
        complete = [{"name": p.name, "size": p.stat().st_size, "state": "uploaded",
                     "digest": "sha256:" + monthly.release_package.sha256(p)} for p in self.output.iterdir()]
        draft = {"id": 89, "draft": True, "target_commitish": SHA, "tag_name": TAG,
                 "name": "Diamond 2027.01"}
        run = subprocess.run
        def fake_upload(command, **kwargs):
            if command[0] == "gh":
                self.assertEqual(command[1:4], ["release", "upload", TAG])
                return
            return run(command, **kwargs)
        with patch.object(monthly.split_ctw, "PUBLIC_KEY", self.public), \
                patch.object(monthly, "api") as api, patch.object(subprocess, "run", fake_upload):
            api.side_effect = [[], [], draft, complete[:-1]]
            with self.assertRaisesRegex(ValueError, "remains a draft"):
                monthly.publish(self.output, TAG, SHA)
            self.assertEqual(api.call_args_list[2].kwargs["method"], "POST")
            api.reset_mock()
            api.side_effect = [[draft], [], complete, {}]
            monthly.publish(self.output, TAG, SHA)
            self.assertEqual(api.call_args.kwargs["method"], "PATCH")
            self.assertFalse(api.call_args.kwargs["body"]["draft"])
            api.reset_mock()
            api.side_effect = [[dict(draft, draft=False)]]
            monthly.publish(self.output, TAG, SHA)
            self.assertEqual(api.call_count, 1)


if __name__ == "__main__":
    unittest.main()
