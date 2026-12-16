# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Build-boundary tests; no compiler download, hardware or ARM execution."""
import contextlib
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest import mock

BOARD = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BOARD))
spec = importlib.util.spec_from_file_location("diamond_ui_builder", BOARD / "build-diamond-ui.py")
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)


FIXTURE_REVISION = "r88.2.17-tests"
PREVIOUS_REVISION = "r22.3.50-compact-icon-pause"


def static_arm(revision=FIXTURE_REVISION):
    data = bytearray(224)
    marker = revision.encode("ascii")
    data[128:128+len(marker)] = marker
    data[:7] = b"\x7fELF\x01\x01\x01"
    struct.pack_into("<HHI", data, 16, 2, 40, 1)
    struct.pack_into("<III", data, 24, 0x10001, 52, 0)
    struct.pack_into("<IHHHH", data, 36, 0x05000400, 52, 32, 1, 0)
    struct.pack_into("<8I", data, 52, 1, 0, 0x10000, 0x10000, len(data), len(data), 5, 4096)
    return bytes(data)


class ELFTests(unittest.TestCase):
    def test_accepts_static_arm_hard_float_only(self):
        self.assertEqual(builder.validate_dashboard_elf(static_arm())["abi"], "EABI5 hard-float")
        for offset, fmt, value in ((18, "<H", 183), (36, "<I", 0x05000200),
                                   (52, "<I", 3), (52, "<I", 2), (24, "<I", 0x90000000),
                                   (68, "<I", 100000), (42, "<H", 16)):
            with self.subTest(offset=offset, value=value):
                data = bytearray(static_arm())
                struct.pack_into(fmt, data, offset, value)
                with self.assertRaises(ValueError):
                    builder.validate_dashboard_elf(bytes(data))


class BuildTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.here = self.root / "device/alcatel-9006w"
        self.here.mkdir(parents=True)
        self.source = self.root / "source.rs"
        self.source.write_text("fn render() {}\n")
        self.ui = self.root / "device/common/diamond-ui/ui.rs"
        self.ui.parent.mkdir(parents=True)
        self.change_revision(FIXTURE_REVISION)
        self.built_revision = FIXTURE_REVISION
        self.output = self.root / "build/dashboard"
        self.stage = self.root / "build/stage"
        for name, value in (("ROOT", self.root), ("HERE", self.here)):
            patch = mock.patch.object(builder, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        patch = mock.patch.object(builder, "input_files", return_value=[self.source, self.ui])
        patch.start()
        self.addCleanup(patch.stop)

    def change_revision(self, revision):
        self.ui.write_text(f'const UI_REVISION: &str = "{revision}";\n')

    def fake_run(self, command, **kwargs):
        if command[-1] == "--version":
            return subprocess.CompletedProcess(command, 0, f"{Path(command[0]).name} 1.85.1 (test)\n", "")
        if command[1] == "fetch":
            self.assertIn("--locked", command)
            self.assertEqual(kwargs["env"]["CARGO_HOME"], str(self.stage / "cargo-home"))
            self.assertIn(builder.TARGET, command)
            return subprocess.CompletedProcess(command, 0)
        if command[1] == "clean":
            self.assertIn("--package", command)
            self.assertIn("diamond-j36", command)
            self.assertIn("--release", command)
            self.assertIn(builder.TARGET, command)
            self.assertIn("--locked", command)
            self.assertIn("--offline", command)
            self.assertEqual(kwargs["env"]["CARGO_TARGET_DIR"], str(self.stage / "cargo-target"))
            return subprocess.CompletedProcess(command, 0)
        self.assertEqual(command[-4:], ["--features", "alcatel-9006w", "--bin", "dashboard"])
        self.assertIn("--locked", command)
        self.assertIn("--offline", command)
        self.assertEqual(kwargs["env"]["CARGO_TARGET_ARMV7_UNKNOWN_LINUX_MUSLEABIHF_LINKER"], "rust-lld")
        self.assertIn("target-feature=+crt-static", kwargs["env"]["CARGO_ENCODED_RUSTFLAGS"])
        artifact = Path(kwargs["env"]["CARGO_TARGET_DIR"]) / builder.TARGET / "release/dashboard"
        artifact.parent.mkdir(parents=True, exist_ok=True)
        artifact.write_bytes(static_arm(self.built_revision))
        return subprocess.CompletedProcess(command, 0)

    def compiler(self):
        return mock.patch.object(builder, "executable", side_effect=lambda value, name: Path("/toolchain") / name)

    def test_build_publishes_verified_binary_and_matching_receipt(self):
        with self.compiler(), mock.patch.object(builder.subprocess, "run", side_effect=self.fake_run), contextlib.redirect_stdout(io.StringIO()):
            report = builder.build_ui(self.output, self.stage)
        self.assertEqual(self.output.read_bytes(), static_arm())
        self.assertEqual(report["sha256"], hashlib.sha256(static_arm()).hexdigest())
        self.assertEqual(report["source_files"][0]["sha256"], builder.sha256(self.source))
        self.assertFalse(report["hardware_tested"])
        self.assertEqual(report["ui_revision"], FIXTURE_REVISION)
        self.assertEqual(json.loads(Path(str(self.output) + ".json").read_text()), report)
        self.assertEqual(self.output.stat().st_mode & 0o777, 0o755)

    def test_changed_rust_marker_passes_without_changing_the_python_builder(self):
        new_revision = "r22.3.50-app-switcher"
        self.change_revision(new_revision)
        self.built_revision = new_revision
        with self.compiler(), mock.patch.object(builder.subprocess, "run", side_effect=self.fake_run):
            report = builder.build_ui(self.output, self.stage)
        self.assertEqual(report["ui_revision"], new_revision)
        self.assertEqual(self.output.read_bytes(), static_arm(new_revision))

    def test_stale_binary_with_previous_revision_is_not_published(self):
        self.change_revision("r22.3.50-app-switcher")
        self.built_revision = PREVIOUS_REVISION
        self.output.parent.mkdir(parents=True)
        self.output.write_bytes(b"previous verified image")
        with self.compiler(), mock.patch.object(builder.subprocess, "run", side_effect=self.fake_run):
            with self.assertRaisesRegex(ValueError, "lacks current UI revision 'r22.3.50-app-switcher'"):
                builder.build_ui(self.output, self.stage)
        self.assertEqual(self.output.read_bytes(), b"previous verified image")
        self.assertFalse(Path(str(self.output) + ".json").exists())
        self.assertFalse((self.stage / "cargo-target" / ".diamond-dashboard-source.sha256").exists())

    def test_missing_or_invalid_rust_marker_stops_before_cargo(self):
        for source in ('// const UI_REVISION: &str = "comment";\n',
                       'const UI_REVISION: &str = "not a marker";\n',
                       'const UI_REVISION: &str = "unicode-ñ";\n',
                       'const UI_REVISION: &str = include_str!("revision.txt");\n',
                       'const UI_REVISION: &str = "one";\nconst UI_REVISION: &str = "two";\n'):
            with self.subTest(source=source):
                self.ui.write_text(source)
                with mock.patch.object(builder.subprocess, "run") as run:
                    with self.assertRaisesRegex(ValueError, "one literal UI_REVISION declaration"):
                        builder.build_ui(self.output, self.stage)
                run.assert_not_called()
                self.assertFalse(self.stage.exists())
                self.assertFalse(self.output.exists())

    def test_content_change_invalidates_package_even_with_old_mtime(self):
        calls = []
        def record(command, **kwargs):
            calls.append(command[1])
            return self.fake_run(command, **kwargs)
        original = self.source.stat()
        stamp = self.stage / "cargo-target" / ".diamond-dashboard-source.sha256"
        with self.compiler(), mock.patch.object(builder.subprocess, "run", side_effect=record):
            first = builder.build_ui(self.output, self.stage)
            self.assertEqual(stamp.read_text().strip(), first["source_sha256"])
            builder.build_ui(self.output, self.stage)
            self.assertEqual(calls.count("clean"), 1)
            self.source.write_text("fn render() { }\n")
            os.utime(self.source, ns=(original.st_atime_ns, original.st_mtime_ns))
            changed = builder.build_ui(self.output, self.stage)
        self.assertEqual(calls.count("clean"), 2)
        self.assertNotEqual(first["source_sha256"], changed["source_sha256"])
        self.assertEqual(stamp.read_text().strip(), changed["source_sha256"])

    def test_failed_rebuild_does_not_certify_new_source(self):
        stamp = self.stage / "cargo-target" / ".diamond-dashboard-source.sha256"
        with self.compiler(), mock.patch.object(builder.subprocess, "run", side_effect=self.fake_run):
            builder.build_ui(self.output, self.stage)
        self.source.write_text("changed source\n")
        def fail(command, **kwargs):
            if command[1] == "build":
                raise subprocess.CalledProcessError(101, command)
            return self.fake_run(command, **kwargs)
        with self.compiler(), mock.patch.object(builder.subprocess, "run", side_effect=fail):
            with self.assertRaises(subprocess.CalledProcessError):
                builder.build_ui(self.output, self.stage)
        self.assertFalse(stamp.exists())
        self.assertEqual(self.output.read_bytes(), static_arm())

    def test_empty_cache_fetches_locked_dependencies_before_offline_build(self):
        calls = []
        def cold_cache(command, **kwargs):
            calls.append(command)
            if command[1] == "fetch" and "--offline" in command:
                return subprocess.CompletedProcess(command, 101)
            return self.fake_run(command, **kwargs)
        with self.compiler(), mock.patch.object(builder.subprocess, "run", side_effect=cold_cache):
            builder.build_ui(self.output, self.stage)
        stages = [c for c in calls if c[1] != "--version"]
        self.assertEqual([c[1] for c in stages], ["fetch", "fetch", "clean", "build"])
        self.assertIn("--offline", stages[0])
        self.assertNotIn("--offline", stages[1])
        self.assertIn("--offline", stages[2])
        self.assertTrue(all("--locked" in c for c in stages))

    def test_failed_fetch_does_not_build_or_publish(self):
        def fail_fetch(command, **kwargs):
            if command[1] == "fetch":
                if kwargs.get("check"):
                    raise subprocess.CalledProcessError(101, command)
                return subprocess.CompletedProcess(command, 101)
            return self.fake_run(command, **kwargs)
        with self.compiler(), mock.patch.object(builder.subprocess, "run", side_effect=fail_fetch) as run:
            with self.assertRaises(subprocess.CalledProcessError):
                builder.build_ui(self.output, self.stage)
        self.assertFalse(self.output.exists())
        self.assertFalse(any(call.args[0][1] == "build" for call in run.call_args_list))

    def test_output_and_metadata_aliases_rejected_before_compiler_or_stage(self):
        for metadata in (False, True):
            with self.subTest(metadata=metadata):
                destination = self.output if not metadata else Path(str(self.output) + ".json")
                destination.parent.mkdir(exist_ok=True)
                os.link(self.source, destination)
                with mock.patch.object(builder.subprocess, "run") as run, self.assertRaises(ValueError):
                    builder.build_ui(self.output, self.stage)
                run.assert_not_called()
                self.assertFalse(self.stage.exists())
                self.assertEqual(self.source.read_text(), "fn render() {}\n")
                destination.unlink()

    def test_firmware_and_source_stages_rejected_even_when_output_is_new(self):
        for stage in (self.root / "firmware/cache", self.root / "device/j36-ultra/rust/cache", self.root):
            with self.subTest(stage=stage), mock.patch.object(builder.subprocess, "run") as run, self.assertRaises(ValueError):
                builder.build_ui(self.output, stage)
            run.assert_not_called()

    def test_changed_source_during_build_preserves_previous_output(self):
        self.output.parent.mkdir()
        self.output.write_bytes(b"previous verified image")
        def compile_and_mutate(command, **kwargs):
            result = self.fake_run(command, **kwargs)
            if "build" in command:
                self.source.write_text("changed while compiling\n")
            return result
        with self.compiler(), mock.patch.object(builder.subprocess, "run", side_effect=compile_and_mutate), self.assertRaisesRegex(ValueError, "changed during"):
            builder.build_ui(self.output, self.stage)
        self.assertEqual(self.output.read_bytes(), b"previous verified image")
        self.assertFalse(Path(str(self.output) + ".json").exists())

    def test_wrong_toolchain_version_never_compiles(self):
        with self.compiler(), mock.patch.object(builder.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "cargo 1.84.0 (old)\n", "")) as run:
            with self.assertRaisesRegex(ValueError, "expected cargo 1.85.1"):
                builder.build_ui(self.output, self.stage)
        self.assertEqual(run.call_count, 1)
        self.assertFalse(self.output.exists())


class BootstrapTests(unittest.TestCase):
    def test_supported_native_hosts_have_pinned_arm_target(self):
        for system, machine, host in (("Darwin", "arm64", "aarch64-apple-darwin"),
                                      ("Darwin", "x86_64", "x86_64-apple-darwin"),
                                      ("Linux", "aarch64", "aarch64-unknown-linux-gnu"),
                                      ("Linux", "x86_64", "x86_64-unknown-linux-gnu")):
            with self.subTest(host=host), mock.patch.object(builder.platform, "system", return_value=system), mock.patch.object(builder.platform, "machine", return_value=machine):
                self.assertEqual(builder.host_triple(), host)
                records = builder.components(host)
                self.assertEqual(len(records), 4)
                self.assertTrue(all(len(record["sha256"]) == 64 for record in records))
                self.assertEqual(records[-1]["sha256"], builder.ARM_STD_HASH)
                self.assertIn(builder.TARGET, records[-1]["url"])

    def test_wrong_download_hash_is_never_installed_or_cached(self):
        with tempfile.TemporaryDirectory() as name:
            directory = Path(name)
            record = {"filename": "component.tar.xz", "url": "https://example.invalid/archive", "sha256": "0" * 64}
            with mock.patch.object(builder.urllib.request, "urlopen", return_value=io.BytesIO(b"corrupt download")), contextlib.redirect_stdout(io.StringIO()):
                with self.assertRaisesRegex(ValueError, "SHA256 mismatch"):
                    builder.download_component(record, directory)
            self.assertEqual(list(directory.iterdir()), [])

    def test_archive_paths_cannot_escape_stage(self):
        with tempfile.TemporaryDirectory() as name:
            directory = Path(name)
            archive = directory / "component.tar.xz"
            with tarfile.open(archive, "w:xz") as destination:
                member = tarfile.TarInfo("component/../../escaped")
                member.size = 4
                destination.addfile(member, io.BytesIO(b"test"))
            with self.assertRaisesRegex(ValueError, "outside its package"):
                builder.extract_component(archive, directory / "unpack")
            self.assertFalse((directory / "unpack").exists())

    def test_unrecognized_toolchain_directory_is_preserved(self):
        with tempfile.TemporaryDirectory() as name:
            stage = Path(name)
            host = "x86_64-unknown-linux-gnu"
            prefix = stage / "toolchain" / f"rust-{builder.VERSION}-{host}"
            prefix.mkdir(parents=True)
            marker = prefix / "user-data"
            marker.write_text("preserve me")
            with mock.patch.object(builder, "host_triple", return_value=host), mock.patch.object(builder, "download_component") as download:
                with self.assertRaisesRegex(ValueError, "unrecognized/incomplete"):
                    builder.prepare_toolchain(stage)
            download.assert_not_called()
            self.assertEqual(marker.read_text(), "preserve me")


if __name__ == "__main__":
    unittest.main()
