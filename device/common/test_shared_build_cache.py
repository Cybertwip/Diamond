#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
import argparse
import importlib.util
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import tempfile
import unittest
import zipfile
from unittest import mock

HERE = Path(__file__).resolve().parent


def module(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


android = module(HERE / "build-android-runtime.py", "build_android_runtime")
apt_runtime = module(HERE.parent / "alcatel-9006w/application_runtime.py", "apt_runtime")
apk_builder = module(HERE.parents[1] / "apps/apk-starter/native/build.py", "apk_builder")


class SharedToolchainTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.keyring = self.root / "keyring"
        self.keyring.write_text("public test keyring")
        self.packages = ["ccache", "pkg-config"]
        self.spec = android.bootstrap_spec(self.packages, self.keyring, "default")

    def test_arm_dex_is_mappable_without_changing_shared_inputs_or_signed_apks(self):
        base = self.root / "lib/java/dex"
        jars = [base / "art/core-oj-hostdex.jar", base / "android_translation_layer/api-impl.jar",
                base / "android_translation_layer/ghax.jar"]
        payloads = {"META-INF/MANIFEST.MF": b"Manifest-Version: 1.0\n", "resources/other": b"x" * 321,
                    "classes.dex": b"A" * 61,
                    "classes2.dex": b"B" * 71, "classes10.dex": b"C" * 78}
        for jar in jars:
            jar.parent.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(jar, "w", zipfile.ZIP_DEFLATED) as z:
                for name, data in payloads.items():
                    z.writestr(name, data)
            jar.chmod(0o644)
        cached = self.root / "previous.jar"
        os.link(jars[0], cached)
        apk = jars[1].with_name("framework-res.apk")
        apk.write_bytes(b"keep signed input intact")
        android.align_runtime_dex(self.root)
        with zipfile.ZipFile(cached) as z:
            self.assertEqual(z.getinfo("classes.dex").compress_type, zipfile.ZIP_DEFLATED)
        self.assertEqual(apk.read_bytes(), b"keep signed input intact")
        for jar in jars:
            self.assertEqual(jar.stat().st_mode & 0o777, 0o644)
            with jar.open("rb") as raw, zipfile.ZipFile(raw) as z:
                self.assertEqual(z.namelist(), ["META-INF/MANIFEST.MF", "classes.dex", "classes2.dex",
                                                "classes10.dex", "resources/other"])
                for name, data in payloads.items():
                    info = z.getinfo(name)
                    with z.open(info) as stream:
                        if name.endswith(".dex"):
                            self.assertEqual(info.compress_type, zipfile.ZIP_STORED)
                            self.assertEqual(raw.tell() % 4, 0)
                        else:
                            self.assertEqual(info.compress_type, zipfile.ZIP_DEFLATED)
                        self.assertEqual(stream.read(), data)

    def test_source_changes_keep_guest_but_not_build_output(self):
        guest, workspace = android.toolchain_paths(self.root, self.spec)
        android.prepare_workspace(workspace, self.spec, "old")
        stale = workspace / "native/build.ninja"
        stale.parent.mkdir()
        stale.touch()
        android.prepare_workspace(workspace, self.spec, "old")
        self.assertTrue(stale.is_file())
        android.prepare_workspace(workspace, self.spec, "new")
        self.assertFalse(stale.exists())
        self.assertEqual(list((self.root / "builds").iterdir()), [workspace])
        self.assertEqual(self.spec, android.bootstrap_spec(
            ["pkg-config", "ccache", "ccache"], self.keyring, "default"))
        for new_spec in (
            android.bootstrap_spec(self.packages + ["libvixl-dev"], self.keyring, "default"),
            android.bootstrap_spec(self.packages, self.keyring, "security20261211"),
            dict(self.spec, arch="arm64"),
        ):
            new_guest, new_workspace = android.toolchain_paths(self.root, new_spec)
            self.assertNotEqual(guest, new_guest)
            self.assertEqual(workspace, new_workspace)
            marker = workspace / ".diamond-build-complete"
            marker.touch()
            android.prepare_workspace(new_workspace, new_spec, "new")
            self.assertFalse(marker.exists())
        self.keyring.write_text("new keyring")
        self.assertNotEqual(guest, android.toolchain_paths(
            self.root, android.bootstrap_spec(self.packages, self.keyring, "default"))[0])

    def test_runtime_packages_do_not_reprovision_compiler(self):
        native = android.native_packages()
        with mock.patch.object(android, "RUNTIME_PACKAGES", ["extra-device-package"]):
            self.assertEqual(android.native_packages(), native)
        guest, _ = android.toolchain_paths(self.root, self.spec)
        status = guest / "var/lib/dpkg/status"
        status.parent.mkdir(parents=True)
        (guest / ".diamond-bootstrap.json").write_text(json.dumps(self.spec))
        more = android.bootstrap_spec(self.packages + ["openssl"], self.keyring, "default")
        installed = "".join(f"Package: {pkg}\nArchitecture: armhf\nStatus: install ok installed\n\n"
                            for pkg in more["packages"])
        status.write_text(installed)
        self.assertEqual(android.reusable_spec(self.root, more), self.spec)
        for changed in (dict(more, refresh="new"), dict(more, arch="arm64"),
                        dict(more, keyring_sha256="new")):
            self.assertEqual(android.reusable_spec(self.root, changed), changed)
        status.write_text(installed.replace("install ok installed", "install ok unpacked"))
        self.assertEqual(android.reusable_spec(self.root, more), more)

    def test_unchanged_stages_survive_new_art_and_atl_source_inputs(self):
        status = self.root / "var/lib/dpkg/status"
        status.parent.mkdir(parents=True)
        status.write_text("installed compiler and libraries")
        hashes = {name: name + " source" for name in android.VENDORED}
        first = android.stage_input_ids(self.root, self.spec, hashes)
        new_atl = dict(hashes, android_translation_layer="updated ATL")
        self.assertEqual(first, android.stage_input_ids(self.root, self.spec, new_atl))
        new_art = dict(hashes, art_standalone="updated ART")
        second = android.stage_input_ids(self.root, self.spec, new_art)
        self.assertEqual(first[0], second[0])
        self.assertNotEqual(first[1], second[1])
        status.write_text("a different compiler or libc was installed")
        self.assertTrue(all(x != y for x, y in zip(first, android.stage_input_ids(self.root, self.spec, hashes))))

    @unittest.skipUnless(platform.system() == 'Linux', 'GNU worker utilities required')
    def test_checkpoint_is_copied_across_workspaces_without_mutating_cached_stage(self):
        stage = self.root / "first" / "stage"
        stage.mkdir(parents=True)
        (stage / "libssl.so").write_bytes(b"compiled ssl library")
        (stage / "libssl.so.1").symlink_to("libssl.so")
        snapshot = self.root / "cache" / "base-example"
        receipt = {"wolfssl": "same source and configure flags"}
        apk_builder.save_phase(snapshot, stage, receipt, os.environ.copy())
        restored = self.root / "second" / "stage"
        stamps = restored.parent / "stamps"
        stamps.mkdir(parents=True)
        self.assertFalse(apk_builder.restore_phase(snapshot, restored, stamps, {"wolfssl": "different"}, os.environ.copy()))
        self.assertTrue(apk_builder.restore_phase(snapshot, restored, stamps, receipt, os.environ.copy()))
        self.assertEqual((stamps / "wolfssl").read_text(), receipt["wolfssl"])
        self.assertTrue((restored / "libssl.so.1").is_symlink())
        (restored / "libssl.so").write_bytes(b"mutated staging file")
        self.assertEqual((snapshot / "payload/libssl.so").read_bytes(), b"compiled ssl library")
        self.assertFalse(apk_builder.restore_phase(snapshot, restored, stamps, receipt, os.environ.copy()))

    def wolfssl_inputs(self, tree):
        aux = tree / "build-aux"
        aux.mkdir(exist_ok=True)
        for name in ("ltmain.sh", "missing", "install-sh", "config.guess", "config.sub", "compile", "depcomp"):
            (aux / name).write_text("helper")
        for name in ("configure", "Makefile.in", "config.in"):
            (tree / name).write_text("generated")
        (tree / "configure").chmod(0o755)

    def test_wolfssl_recovers_interrupted_automake_once(self):
        tree = self.root / "wolfssl"
        tree.mkdir()
        self.wolfssl_inputs(tree)
        for name in ("missing", "install-sh", "config.guess", "config.sub"):
            (tree / "build-aux" / name).unlink()
        (tree / "Makefile.in").unlink()
        env = os.environ.copy()
        with mock.patch.object(apk_builder, "run", side_effect=lambda *a, **k: self.wolfssl_inputs(tree)) as run:
            apk_builder.prepare_wolfssl(tree, env)
            apk_builder.prepare_wolfssl(tree, env)
            run.assert_called_once_with(["./autogen.sh"], env, cwd=tree)
        for name in ("build-aux/config.sub", "build-aux/depcomp", "config.in", "configure"):
            with self.subTest(name=name), mock.patch.object(apk_builder, "run") as run:
                self.wolfssl_inputs(tree)
                (tree / name).write_bytes(b"")
                with self.assertRaisesRegex(RuntimeError, "autoreconf incomplete"):
                    apk_builder.prepare_wolfssl(tree, env)
                run.assert_called_once()

    @unittest.skipUnless(platform.system() == "Linux", "GNU worker utilities required")
    def test_android_builder_skips_completed_components_after_source_changes(self):
        source = Path(apk_builder.__file__).parent
        projects = {name: self.root / name for name in android.VENDORED}
        for path in projects.values():
            path.mkdir()
        self.wolfssl_inputs(projects["wolfssl"])
        calls = []
        jobs = str(min(3, len(os.sched_getaffinity(0))))
        real_run = subprocess.run

        def fake_command(command, **kwargs):
            tool = str(command[0])
            cwd = kwargs.get("cwd")
            if tool == "cp":
                return real_run(command, **kwargs)
            if tool == "meson" and command[1] == "setup":
                build_dir, project = map(Path, command[2:4])
                calls.append(project.name)
                if project.name == "android_translation_layer":
                    raise subprocess.CalledProcessError(99, "ATL fixture stops before finishing")
                build_dir.mkdir(parents=True)
                (build_dir / "build.ninja").touch()
            if tool == "meson" and command[1] == "compile":
                self.assertEqual(command[command.index("-j") + 1], jobs)
            if tool == "make" and "install" not in command:
                self.assertIn(f"-j{jobs}", command)
            if tool == "meson" and command[1] == "install":
                stage = Path(command[command.index("--destdir") + 1]) / "opt/diamond-apk/lib"
                stage.mkdir(parents=True, exist_ok=True)
                (stage / (Path(command[3]).name + ".so")).touch()
            if tool == str(projects["wolfssl"] / "configure"):
                calls.append("wolfssl")
            if tool == "make" and cwd == projects["art_standalone"] and "install" not in command:
                calls.append("art_standalone")
            if tool == "bash" and Path(command[1]).name == "build-jvmti-plugin.sh":
                plugin = projects["art_standalone"] / "jvmti-out/libopenjdkjvmti.so"
                plugin.parent.mkdir(exist_ok=True)
                plugin.write_bytes(b"fixture JVMTI plugin")
                (Path(command[-1]) / "lib/art").mkdir(parents=True)
            return subprocess.CompletedProcess(command, 0)

        def attempt(label, art_key):
            calls.clear()
            workspace = self.root / label
            a = argparse.Namespace(source=source, build=workspace / "build",
                                   stage=workspace / "stage", prefix="/opt/diamond-apk",
                                   jdk="/usr/lib/jvm/test", diamond_arm32=True, digitalis=False)
            with mock.patch.dict(os.environ, {
                "DIAMOND_JOBS": "3",
                "DIAMOND_APK_STAGE_CACHE": str(self.root / "stages"),
                "DIAMOND_APK_BASE_KEY": "b" * 64,
                "DIAMOND_APK_ART_KEY": art_key,
            }), mock.patch.object(apk_builder.struct, "calcsize", return_value=4), \
                mock.patch.object(apk_builder.platform, "machine", return_value="armv7l"), \
                mock.patch.object(apk_builder, "wrap", side_effect=lambda _, name: (projects[name], "pinned")), \
                mock.patch.object(apk_builder, "fetch_jar"), \
                mock.patch.object(subprocess, "run", side_effect=fake_command), \
                self.assertRaises(subprocess.CalledProcessError) as stop:
                apk_builder.build(a)
            self.assertEqual(stop.exception.returncode, 99)
            self.assertTrue((a.stage / "opt/diamond-apk/lib/art/libopenjdkjvmti.so").is_file())
            return list(calls)

        self.assertEqual(attempt("first", "a" * 64), [
            "wolfssl", "bionic_translation", "libopensles-standalone",
            "art_standalone", "android_translation_layer",
        ])
        self.assertEqual(attempt("new-art", "c" * 64), [
            "art_standalone", "android_translation_layer",
        ])
        self.assertEqual(attempt("new-atl", "c" * 64), ["android_translation_layer"])

    @unittest.skipUnless(platform.system() == 'Linux', 'GNU worker utilities required')
    def test_reuses_guest_and_runs_real_cache_hooks(self):
        guest, _ = android.toolchain_paths(self.root, self.spec)
        pool = self.root / "pool with spaces" / "archives"
        pool.mkdir(parents=True)
        (pool / "existing.deb").write_bytes(b"cached")
        invocations = []

        def run(args):
            if "mmdebstrap" not in args:
                subprocess.run([str(a) for a in args], check=True)
                return
            self.assertEqual(args[:5], ["unshare", "--mount", "--propagation", "private", "mmdebstrap"])
            invocations.append(args)
            key = Path(next(x.partition("=")[2] for x in args if x.startswith("--keyring=")))
            self.assertNotEqual(key, self.keyring)
            self.assertEqual(key.read_bytes(), self.keyring.read_bytes())
            self.assertEqual(key.stat().st_mode & 0o777, 0o644)
            self.assertEqual(key.parent.stat().st_mode & 0o777, 0o711)
            self.assertEqual(key.parent.parent, Path("/tmp"))
            dest = args[-3]
            def hook(name):
                command = next(item.partition("=")[2] for item in args if item.startswith(name + "="))
                subprocess.run(["sh", "-c", command, "hook", str(dest)], check=True)
            hook("--setup-hook")
            installed = dest / "var/cache/apt/archives"
            self.assertEqual((installed / "existing.deb").read_bytes(), b"cached")
            (installed / "debian-package.deb").write_bytes(b"new")
            hook("--extract-hook")
            self.assertEqual((pool / "debian-package.deb").read_bytes(), b"new")
            hook("--customize-hook")

        with mock.patch.object(android, "run", side_effect=run), \
             mock.patch.object(android.shutil, "which", return_value="/fake/mmdebstrap"):
            android.bootstrap_chroot(guest, self.spec, self.keyring, pool, [])
            android.bootstrap_chroot(guest, self.spec, self.keyring, pool, [])
        self.assertEqual(len(invocations), 1)
        staged_key = next(x.partition("=")[2] for x in invocations[0] if x.startswith("--keyring="))
        self.assertFalse(Path(staged_key).parent.exists())
        self.assertEqual(json.loads((guest / ".diamond-bootstrap.json").read_text()), self.spec)
        self.assertEqual((pool / "debian-package.deb").read_bytes(), b"new")
        self.assertEqual(guest.stat().st_mode & 0o777, 0o755)

    @unittest.skipUnless(platform.system() == 'Linux', 'GNU worker utilities required')
    def test_incomplete_bootstrap_is_not_published(self):
        guest, _ = android.toolchain_paths(self.root, self.spec)
        pool = self.root / "pool/archives"
        partial = guest.parent / ".bootstrap-pending"
        partial.mkdir(parents=True)
        (partial / "abandoned").touch()

        def run(args):
            if "mmdebstrap" in args:
                self.assertEqual(args[-3], partial)
                self.assertFalse((partial / "abandoned").exists())
                (args[-3] / "partial-root").write_text("not bootstrapped")
                raise subprocess.CalledProcessError(1, "mmdebstrap")
            subprocess.run([str(a) for a in args], check=True)

        with mock.patch.object(android, "run", side_effect=run), \
             mock.patch.object(android.shutil, "which", return_value="/fake/mmdebstrap"):
            with self.assertRaises(subprocess.CalledProcessError):
                android.bootstrap_chroot(guest, self.spec, self.keyring, pool, [])
        self.assertFalse(guest.exists())
        self.assertFalse(list(guest.parent.glob(".bootstrap-*")))

    def test_immutable_guest_and_resumable_work_have_private_mounts(self):
        cmd = android.BUILD_COMMAND
        subprocess.run(["sh", "-n", "-c", cmd], check=True)
        self.assertIn('remount,bind,ro "$root"', cmd)
        self.assertIn('mount --bind "$work" "$root/build"', cmd)
        self.assertIn('--userspec="$user"', cmd)
        self.assertIn("CCACHE_COMPILERCHECK=content", cmd)
        self.assertNotIn("meson subprojects download", cmd)
        self.assertIn("--wrap-mode=nodownload", cmd)
        self.assertIn("-Ddownload=false", cmd)

    def test_firmware_depends_on_checked_in_sources_and_jars(self):
        starter = self.root / "apps/apk-starter"
        dep = starter.parent / "example"
        wraps = starter / "native/subprojects"
        jars = starter / "native/jars"
        wraps.mkdir(parents=True)
        jars.mkdir()
        dep.mkdir()
        (wraps / "example.wrap").write_text("[wrap-git]\nrevision=known-rev\n")
        (dep / "meson.build").write_text("pinned source\n")
        jar = jars / "helper.jar"
        jar.write_bytes(b"pinned bytes")
        (starter / "native/tool-jars.txt").write_text(f"helper.jar https://example.invalid/file {android.digest_file(jar)}\n")
        with mock.patch.object(android, "STARTER", starter), mock.patch.object(android, "VENDORED", {"example": "meson.build"}):
            with self.assertRaisesRegex(RuntimeError, "Missing or mismatched apps/example"):
                android.source_id()
            (dep / ".pinned-revision").write_text("known-rev\n")
            first = android.source_id()
            (dep / "meson.build").write_text("updated local source\n")
            self.assertNotEqual(first, android.source_id())
            jar.write_bytes(b"wrong bytes")
            with self.assertRaisesRegex(RuntimeError, "Missing or corrupt vendored build JAR"):
                android.source_id()

    @unittest.skipUnless(platform.system() == 'Linux', 'GNU worker utilities required')
    def test_guest_uses_its_jdk_even_with_runner_java_environment(self):
        tools = self.root / "tools"
        tools.mkdir()
        jdk = self.root / "openjdk-21-armhf"
        (jdk / "bin").mkdir(parents=True)
        (jdk / "include").mkdir()

        def script(path, body):
            path.write_text('#!/bin/sh\nset -eu\n' + body + '\n')
            path.chmod(0o755)

        script(tools / "mount", 'exit 0')
        script(tools / "chroot", 'shift 2; exec "$@"')
        script(jdk / "bin/javac", 'exit 0')
        (tools / "javac").symlink_to(jdk / "bin/javac")
        script(tools / "meson", 'test -z "${JAVA_TOOL_OPTIONS+x}${JDK_JAVA_OPTIONS+x}${CLASSPATH+x}"\n'
               'printf "meson %s %s\\n" "$1" "$JAVA_HOME"\n'
               'printf "arg %s\\n" "$@"')
        workspace = self.root / "build"
        (workspace / "src").mkdir(parents=True)
        # Redirect absolute guest paths into a fixture; run the actual guest
        # shell and env invocation without mounts, root or a compiler build.
        cmd = re.sub(r'(?<![\w$/])/(build|diamond-cache)(?=[/\s\"]|$)',
                     lambda m: str(self.root / m[1]), android.BUILD_COMMAND)
        cmd = cmd.replace('/usr/lib/ccache:/usr/bin:/bin', f'{tools}:/usr/bin:/bin')
        cmd = cmd.replace('/usr/bin/javac', str(tools / "javac"))
        args = ["/bin/sh", "-c", cmd, "worker", "/guest", str(workspace),
                "/cache", "1000:1000", "3", "a" * 64, "b" * 64]
        env = dict(os.environ, PATH=f'{tools}:/usr/bin:/bin',
                   JAVA_HOME="/usr/lib/jvm/temurin-17-jdk-amd64", CLASSPATH="/host/java",
                   JAVA_TOOL_OPTIONS="-invalid-host-option", JDK_JAVA_OPTIONS="-invalid-host-option")
        failure = subprocess.run(args, env=env, capture_output=True, text=True)
        self.assertNotEqual(failure.returncode, 0)
        self.assertIn("Debian ARMhf guest JDK missing", failure.stderr)
        self.assertNotIn("meson", failure.stdout)
        (jdk / "include/jni.h").touch()
        result = subprocess.run(args, env=env, capture_output=True, text=True, check=True)
        self.assertIn(f"arg -Djdk={jdk}\n", result.stdout)
        for step in ("setup", "compile", "install"):
            self.assertIn(f"meson {step} {jdk}\n", result.stdout)


class SharedAptTests(unittest.TestCase):
    def test_verified_selection_skips_resolver_and_refreshes_explicitly(self):
        cache = apt_runtime.debian_cache
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            path = work / "demo_1_i386.deb"
            def fetch():
                path.write_bytes(b"verified")
                return [(path, {"package":"demo", "version":"1", "architecture":"i386",
                                "sha256":cache.digest_file(path)})]
            resolver = mock.Mock(side_effect=fetch)
            def resolve(**overrides):
                opts = dict(arch="i386", packages=["demo=1"], sources=["trixie main"],
                            keyring_sha256="pinned", fetch=resolver)
                return cache.resolve(work, work, **dict(opts, **overrides))
            first = resolve()
            self.assertEqual(resolve(), first)
            resolver.assert_called_once()
            path.unlink()
            self.assertEqual(resolve(), first)
            self.assertEqual(resolver.call_count, 2)
            resolve(keyring_sha256="replacement")
            resolve(sources=["trixie main non-free-firmware"])
            with mock.patch.dict(os.environ, DIAMOND_RUNTIME_REFRESH="refresh-test"):
                resolve()
                resolve()
            self.assertEqual(resolver.call_count, 5)
            path.write_bytes(b"changed")
            with self.assertRaisesRegex(RuntimeError, "authenticated Debian index"):
                resolve()

    def test_staging_reuses_only_completed_unmodified_payloads(self):
        cache = apt_runtime.debian_cache
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            key = ["v1", "firmware"]
            def stage(tree, _):
                (tree / "bin").mkdir()
                (tree / "bin/tool").write_bytes(b"original")
            populate = mock.Mock(side_effect=stage)
            output = root / "cache"
            cache.stage_payload(output, key, populate, root / "first")
            (root / "first/bin/tool").write_bytes(b"modified")
            cache.stage_payload(output, key, populate, root / "second")
            self.assertEqual((root / "second/bin/tool").read_bytes(), b"original")
            populate.assert_called_once()
            with self.assertRaisesRegex(RuntimeError, "interrupted"):
                cache.stage_payload(output, ["v2"], mock.Mock(side_effect=RuntimeError("interrupted")), root/"third")
            self.assertFalse((output / cache.identity(["v2"])).exists())
            (output / cache.identity(key) / "payload/bin/tool").write_bytes(b"changed")
            with self.assertRaisesRegex(RuntimeError, "Damaged staged payload"):
                cache.stage_payload(output, key, populate, root/"fourth")

    @unittest.skipUnless(platform.system() == 'Linux', 'GNU worker utilities required')
    def test_extracted_packages_reused_only_for_the_same_authenticated_set(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            archives = [root / "fixture.deb"]
            records = [{"file": "fixture.deb", "sha256": "a" * 64}]
            dest = [root / name for name in ("first", "second", "changed")]
            for stage in dest:
                stage.mkdir()

            def extract(_, path):
                path.mkdir(parents=True)
                (path / "library").write_bytes(b"signed package payload")
                (path / "library").chmod(0o755)
                os.link(path / "library", path / "versioned")
                (path / "alias").symlink_to("library")

            with mock.patch.object(apt_runtime, "extract_packages", side_effect=extract) as extractor:
                cache = root / "cache"
                apt_runtime.copy_extracted_packages(archives, records, cache, dest[0])
                (dest[0] / "library").write_bytes(b"modified later by the app builder")
                self.assertEqual((dest[0] / "versioned").read_bytes(), b"signed package payload")
                apt_runtime.copy_extracted_packages(archives, records, cache, dest[1])
                self.assertEqual((dest[1] / "library").read_bytes(), b"signed package payload")
                self.assertEqual(extractor.call_count, 1)
                next(cache.glob("*/receipt")).write_text("invalid")
                fallback = root / "fallback"
                apt_runtime.copy_extracted_packages(archives, records, cache, fallback)
                self.assertEqual(extractor.call_count, 2)
                apt_runtime.copy_extracted_packages(archives, [dict(records[0], sha256="b" * 64)], cache, dest[2])
                self.assertEqual(extractor.call_count, 3)
                for tree in [*dest, fallback]:
                    self.assertEqual((tree / "library").stat().st_nlink, 1)
                    self.assertTrue(os.access(tree / "versioned", os.X_OK))
                    self.assertEqual(os.readlink(tree / "alias"), "library")

    @unittest.skipUnless(shutil.which("dpkg-deb"), "Linux APT worker tooling needed")
    def test_private_indices_and_shared_authenticated_archive(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            pool = root / "common"
            tree = root / "package"
            (tree / "DEBIAN").mkdir(parents=True)
            (tree / "DEBIAN/control").write_text(
                "Package: sample\nVersion: 1.0\nArchitecture: armhf\nMaintainer: Test <test@example.com>\n"
                "Description: temporary test package\n")
            binary = root / "sample_1.0_armhf.deb"
            subprocess.run(["dpkg-deb", "--build", str(tree), str(binary)], check=True, capture_output=True)
            digest = apt_runtime.sha256(binary)
            commands, transfers = [], []
            shared_archive = pool / "apt/debian-trixie-armhf/archives" / binary.name

            def run(cmd, **kwargs):
                commands.append(list(cmd))
                if "--simulate" in cmd:
                    return "Inst sample (1.0 Debian:stable [armhf])\n"
                if "show" in cmd:
                    return f"Package: sample\nVersion: 1.0\nArchitecture: armhf\nSHA256: {digest}\n"
                if "--download-only" in cmd and not shared_archive.is_file():
                    shutil.copyfile(binary, shared_archive)
                    transfers.append(shared_archive)
                return ""

            left, right = root / "pixi/runtime", root / "j36/runtime"
            with mock.patch.dict(os.environ, DIAMOND_SHARED_BUILD_CACHE=str(pool)), \
                 mock.patch.object(apt_runtime, "run", side_effect=run):
                paths_a, records_a = apt_runtime.apt_download(left, ["sample"])
                before = len(commands)
                self.assertEqual(apt_runtime.apt_download(left, ["sample"]), (paths_a, records_a))
                self.assertEqual(len(commands), before)
                paths_b, records_b = apt_runtime.apt_download(right, ["sample"])
                self.assertEqual(paths_a, paths_b)
                self.assertEqual(records_a, records_b)
                self.assertEqual(transfers, [shared_archive])
                self.assertTrue((left / "lists").is_dir() and (right / "lists").is_dir())
                for private_root in (left, right):
                    self.assertTrue(any(f"Dir::State::lists={private_root / 'lists'}" in c for c in commands))
                bad = bytearray(shared_archive.read_bytes())
                # A valid deb control member still identifies package/arch, but
                # a changed ar header timestamp changes the signed archive SHA.
                bad[24:36] = b"1720000000  "
                shared_archive.write_bytes(bad)
                with self.assertRaisesRegex(RuntimeError, "does not match its authenticated Debian index"):
                    apt_runtime.apt_download(left, ["sample"])



class BoxRuntimeTests(unittest.TestCase):
    def test_rejects_compiler_for_wrong_userspace(self):
        box = module(HERE / "box_runtime.py", "box_runtime")
        for bits, triple in ((64, "arm-linux-gnueabihf"), (32, "aarch64-linux-gnu"),
                             (64, "aarch64-linux-gnu_ilp32"), (64, "x86_64-linux-gnu")):
            with self.subTest(triple=triple), mock.patch.object(box.subprocess, "check_output", return_value=triple), \
                    self.assertRaisesRegex(RuntimeError, "compiler"):
                box.compiler_identity("cc", bits)

    def test_arm64_build_uses_box32_and_separate_cache(self):
        box = module(HERE / "box_runtime.py", "box_runtime")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            src = root / "apps/box64"
            (src / "src").mkdir(parents=True)
            (src / "CMakeLists.txt").write_text("fixture")
            cache = root / "cache"
            output = root / "image/usr/bin/box64"
            elf = b"\x7fELF\x02\x01\x01" + bytes(9) + b"\x03\x00\xb7\x00" + bytes(44)
            commands = []

            def run(command, check):
                if command[0] == "rsync":
                    shutil.copytree(src, command[-1], dirs_exist_ok=True)
                    return
                commands.append(command)
                if "--build" in command:
                    directory = Path(command[command.index("--build") + 1])
                    self.assertEqual(directory, cache / "arm64-toolchain/build")
                    directory.mkdir(parents=True, exist_ok=True)
                    (directory / "box64").write_bytes(elf)

            with mock.patch.object(box, "REPO", root), \
                    mock.patch.object(box.shutil, "which", return_value="/toolchain/aarch64-linux-gnu-gcc"), \
                    mock.patch.object(box, "compiler_identity", return_value="toolchain"), \
                    mock.patch.object(box.subprocess, "run", side_effect=run):
                for jobs in (12, 4):
                    box.build(cache, output, "cc", jobs, architecture=64)
                self.assertEqual(len(commands), 2)
                configure, compile_cmd = commands
                for flag in ("-DCMAKE_SYSTEM_PROCESSOR=aarch64", "-DARM_DYNAREC=ON", "-DBOX32=ON", "-DNOGIT=ON"):
                    self.assertIn(flag, configure)
                self.assertNotIn("-mfloat-abi=hard", " ".join(configure))
                self.assertEqual(compile_cmd[-4:], ["--target", "box64", "--parallel", "12"])
                self.assertEqual(output.read_bytes(), elf)
                with self.assertRaises(RuntimeError):
                    box.require_elf(output, 32)
                (src / "src/box32.c").write_text("new source")
                box.build(cache, output, "cc", 4, architecture=64)
                self.assertEqual(len(commands), 4)

    def test_two_board_staging_calls_reuse_binary_and_bad_hash_relinks(self):
        box86 = module(HERE / "box_runtime.py", "build_box86")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vendor = root / "apps/box86"
            vendor.mkdir(parents=True)
            (vendor / "CMakeLists.txt").write_text("fixture")
            package = root / "cache"
            # The mock compiler writes a minimal ARMhf ELF header; the real
            # validator, file digest, atomic copies and receipt are exercised.
            expected = b"\x7fELF\x01\x01" + bytes(10) + b"\x02\x00\x28\x00" + bytes(16) + b"\x00\x04\x00\x00" + bytes(12)
            cmake = []

            def run(args, check):
                if args[0] == "rsync":
                    return
                cmake.append(args)
                if "--build" in args:
                    binary = Path(args[args.index("--build") + 1]) / "box86"
                    self.assertFalse(binary.exists(), "a bad cache artifact must not survive relinking")
                    binary.parent.mkdir(parents=True, exist_ok=True)
                    binary.write_bytes(expected)

            pixi = root / "pixi/box86"
            j36 = root / "j36/box86"
            compiler = "/toolchain/bin/arm-linux-gnueabihf-gcc"
            with mock.patch.object(box86, "REPO", root), \
                 mock.patch.object(box86.shutil, "which", return_value=compiler), \
                 mock.patch.object(box86, "compiler_identity", return_value="toolchain"), \
                 mock.patch.object(box86.subprocess, "run", side_effect=run):
                box86.build(package, pixi, compiler, 2)
                box86.build(package, j36, compiler, 2)
                self.assertEqual(len(cmake), 2, "second board must not configure or build")
                self.assertEqual(pixi.read_bytes(), j36.read_bytes())
                binary = package / "armhf-toolchain/build/box86"
                binary.write_bytes(expected + b"altered")
                box86.build(package, j36, compiler, 2)
                self.assertEqual(len(cmake), 4)
                self.assertEqual(j36.read_bytes(), expected)


if __name__ == "__main__":
    unittest.main()
