# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Package and launch contracts without opening USB, fbdev, or a block device."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

BOARD = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("tested_application_runtime", BOARD / "application_runtime.py")
runtime = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runtime)
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_apps_mount


class RuntimeLinkTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="diamond-runtime-")
        self.root = Path(self.temp.name) / "root"
        (self.root / "usr/lib").mkdir(parents=True)
        (self.root / "usr/lib/real.so").write_bytes(b"fixture library content")

    def tearDown(self):
        self.temp.cleanup()

    def test_box64_loader_is_staged_separately_from_armhf(self):
        from test_runtime_packaging import elf
        (self.root / "lib").symlink_to("usr/lib")
        armhf = self.root / "usr/lib" / runtime.TRIPLET
        armhf.mkdir()
        (armhf / "libc.so.6").write_bytes(elf())
        native = self.root / runtime.AARCH64_LIB
        def extract(archives, raw):
            lib = raw / runtime.AARCH64_LIB
            lib.mkdir(parents=True)
            (lib / runtime.AARCH64_LOADER).write_bytes(elf("arm64"))
            (lib / "libc.so.6").write_bytes(elf("arm64"))
        with patch.object(runtime, "apt_download", return_value=([], [])) as apt, \
                patch.object(runtime, "extract_packages", side_effect=extract):
            runtime.stage_arm64_libraries(self.root, self.root.parent / "cache")
            self.assertEqual(apt.call_args.kwargs["arch"], "arm64")
        loader = self.root / "lib" / runtime.AARCH64_LOADER
        self.assertEqual(loader.resolve(strict=True), native.resolve() / runtime.AARCH64_LOADER)
        self.assertEqual((armhf / "libc.so.6").read_bytes(), elf())
        self.assertEqual((native / "libc.so.6").read_bytes(), elf("arm64"))

    def test_absolute_distribution_links_become_internal_relative_links(self):
        link = self.root / "usr/lib/libtest.so"
        link.symlink_to("/usr/lib/real.so")
        runtime.normalize_links(self.root)
        self.assertEqual(os.readlink(link), "real.so")
        self.assertEqual(link.read_bytes(), b"fixture library content")

    def test_host_escaping_link_is_rejected(self):
        external = self.root.parent / "external"
        external.write_text("outside runtime")
        (self.root / "usr/lib/link").symlink_to("../../../external")
        with self.assertRaisesRegex(ValueError, "escapes"):
            runtime.normalize_links(self.root)

    def test_identity_changes_when_only_a_symlink_target_changes(self):
        (self.root / "usr/lib/another.so").write_bytes(b"fixture library content")
        link = self.root / "usr/lib/link"
        link.symlink_to("real.so")
        _, before = runtime.runtime_inventory(self.root)
        link.unlink()
        link.symlink_to("another.so")
        _, after = runtime.runtime_inventory(self.root)
        self.assertNotEqual(before, after)

    def test_runtime_identity_rejects_nonascii_paths_before_image_creation(self):
        (self.root / "usr/lib/nonascii-é.so").write_bytes(b"fixture")
        with self.assertRaisesRegex(ValueError, "Unsupported runtime pathname"):
            runtime.runtime_inventory(self.root)

    def test_ca_filename_conversion_preserves_certificate_and_references(self):
        root = self.root
        for directory in ("usr/share/ca-certificates/vendor", "etc/ssl/certs", "opt/diamond"):
            (root / directory).mkdir(parents=True, exist_ok=True)
        certificate = root / "usr/share/ca-certificates/vendor/cert-é.crt"
        data = b"-----BEGIN CERTIFICATE-----\nfixture bytes\n-----END CERTIFICATE-----\n"
        certificate.write_bytes(data)
        reference = root / "etc/ssl/certs/fixture.pem"
        reference.symlink_to(os.path.relpath(certificate, reference.parent))
        config = root / "etc/ca-certificates.conf"
        config.write_text("# policy preserved\n!vendor/cert-é.crt\n")
        runtime.prepare_certificate_bundle(root)
        replacements = list((root / "usr/share/ca-certificates/vendor").glob("diamond-ca-*.crt"))
        self.assertEqual(len(replacements), 1)
        self.assertEqual(replacements[0].read_bytes(), data)
        self.assertEqual(reference.read_bytes(), data)
        self.assertFalse(certificate.exists())
        self.assertEqual(config.read_text(), "# policy preserved\n!vendor/" + replacements[0].name + "\n")
        self.assertEqual((root / "etc/ssl/certs/ca-certificates.crt").read_bytes(), data)
        runtime.prepare_certificate_bundle(root)
        self.assertEqual((root / "etc/ssl/certs/ca-certificates.crt").read_bytes(), data)
        self.assertEqual(reference.read_bytes(), data)
        runtime.runtime_inventory(root)


class ArchiveKeyringTests(unittest.TestCase):
    def test_scoped_public_keyring_matches_recorded_package_provenance(self):
        keyring, receipt = runtime.archive_keyring()
        self.assertEqual(runtime.sha256(keyring), receipt["keyring_sha256"])
        self.assertEqual(receipt["package"], "debian-archive-keyring")
        self.assertTrue(receipt["package_url"].startswith("https://deb.debian.org/debian/pool/"))
        self.assertTrue(receipt["public_key_fingerprints"])

    def test_changed_keyring_is_rejected_before_apt_runs(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            (folder / "keys").mkdir()
            (folder / "keys/debian-archive-keyring.gpg").write_bytes(b"changed trust anchor")
            with patch.object(runtime, "HERE", folder):
                with self.assertRaisesRegex(RuntimeError, "missing or changed"):
                    runtime.archive_keyring()


class SupervisedSystemBusTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.path = self.root / "usr/share/dbus-1/system.conf"
        self.path.parent.mkdir(parents=True)
        self.original = '''<busconfig><type>system</type><user>messagebus</user>
          <auth>EXTERNAL</auth><listen>unix:path=/run/dbus/system_bus_socket</listen>
          <standard_system_servicedirs/>
          <servicehelper>/usr/lib/dbus-1.0/dbus-daemon-launch-helper</servicehelper>
          <policy context="default"><deny own="*"/><deny send_type="method_call"/></policy>
          <includedir>system.d</includedir><includedir>/etc/dbus-1/system.d</includedir>
        </busconfig>'''
        self.path.write_text(self.original)

    def test_nosuid_runtime_uses_supervised_services_and_preserves_authorization(self):
        before = runtime.ET.fromstring(self.original)
        runtime.configure_supervised_system_bus(self.root)
        after = runtime.ET.fromstring(self.path.read_text())
        self.assertEqual(after.findall("servicehelper"), [])
        self.assertEqual(after.findall("standard_system_servicedirs"), [])
        for tag in ("type", "user", "auth", "listen", "policy", "includedir"):
            self.assertEqual([runtime.ET.tostring(node) for node in before.findall(tag)],
                             [runtime.ET.tostring(node) for node in after.findall(tag)])
        first = self.path.read_bytes()
        runtime.configure_supervised_system_bus(self.root)
        self.assertEqual(self.path.read_bytes(), first)

    def test_unexpected_identity_authentication_or_network_listener_fails_build(self):
        for original, changed in (("messagebus", "root"), ("EXTERNAL", "ANONYMOUS"),
                                  ("unix:path=/run/dbus/system_bus_socket", "tcp:host=localhost,port=0")):
            with self.subTest(changed=changed):
                self.path.write_text(self.original.replace(original, changed))
                with self.assertRaises(RuntimeError):
                    runtime.configure_supervised_system_bus(self.root)


class RuntimeMountLinkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # This fixture also needs the native helper when run in isolation.
        test_apps_mount.AppsMountTests.setUpClass()
        cls.addClassCleanup(test_apps_mount.AppsMountTests.doClassCleanups)

    def setUp(self):
        self.fixture = test_apps_mount.AppsMountTests()
        self.fixture.setUp()
        self.root = self.fixture.image
        (self.root / "opt/diamond/runtime/usr/lib").mkdir(parents=True)
        (self.root / "opt/diamond/runtime/usr/lib/real.so").write_text("real fixture library\n")
        self.link = self.root / "opt/diamond/runtime/usr/lib/alias.so"
        self.link.symlink_to("real.so")

    def tearDown(self):
        self.fixture.tearDown()

    def pin(self):
        (self.root / "etc/diamond-apps.links").write_text(
            f"{self.link.relative_to(self.root)}\t{os.readlink(self.link)}\n")
        # A symlink's content is never itself a regular-file manifest entry.
        manifest = self.root / "etc/diamond-apps.sha256"
        import hashlib
        text = "".join(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.relative_to(self.root)}\n"
                       for p in sorted(self.root.rglob("*")) if p.is_file() and not p.is_symlink() and p != manifest)
        self.fixture.rebuild_manifest(text)

    def test_exact_internal_link_inventory_is_accepted(self):
        self.pin()
        result = self.fixture.run_helper()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_unlisted_link_is_rejected(self):
        self.pin()
        (self.link.parent / "extra.so").symlink_to("real.so")
        result = self.fixture.run_helper()
        self.fixture.assert_failed_after_readonly_mount(result)
        self.assertIn("diamond-target: Apps tree contains an unsupported link: opt/diamond/runtime/usr/lib/extra.so", result.stdout)

    def test_changed_link_inventory_is_rejected_before_binding(self):
        self.pin()
        (self.root / "etc/diamond-apps.links").write_text("")
        result = self.fixture.run_helper()
        self.fixture.assert_failed_after_readonly_mount(result)
        self.assertIn("link inventory hash", result.stdout)

    def test_pinned_link_cannot_leave_private_runtime(self):
        self.link.unlink()
        self.link.symlink_to("../../../bin/dashboard")
        self.pin()
        result = self.fixture.run_helper()
        self.fixture.assert_failed_after_readonly_mount(result)
        self.assertIn("diamond-target: Apps tree contains an escaping link: opt/diamond/runtime/usr/lib/alias.so", result.stdout)


class SupervisorPlanTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(prefix="diamond-supervisor-test-")
        cls.binary = Path(cls.temporary.name) / "supervisor"
        compiler = shutil.which("gcc")
        if not compiler:
            raise unittest.SkipTest("Host gcc is needed for command contract checks")
        subprocess.run([compiler, "-Wall", "-Wextra", "-Werror", "-std=c11",
                        str(BOARD / "runtime/app-supervisor.c"), "-o", str(cls.binary)], check=True)
        harness = Path(cls.temporary.name) / "storage.c"
        harness.write_text('#define main supervisor_main\n#include ' + json.dumps(str(BOARD / "runtime/app-supervisor.c")) +
                           '\n#undef main\nint main(int argc, char **argv) { return argc == 2 && storage_ready(argv[1], geteuid()) ? 0 : 1; }\n')
        cls.storage = Path(cls.temporary.name) / "storage"
        subprocess.run([compiler, "-Wall", "-Wextra", "-Werror", "-std=c11",
                        str(harness), "-o", str(cls.storage)], check=True)
        readiness = Path(cls.temporary.name) / "readiness.c"
        readiness.write_text('#define main supervisor_main\n#include ' + json.dumps(str(BOARD / "runtime/app-supervisor.c")) + r'''
#undef main
int main(int argc, char **argv) {
    if (argc != 2) return 2;
    if (!strcmp(argv[1], "parse")) {
        unsigned value = 99;
        if (!display_reply("0\n", 2, &value) || value != 0 ||
            !display_reply("65535\n", 6, &value) || value != 65535) return 1;
        const char *invalid[] = {"", "0", "-1\n", "65536\n", "0\n1\n", "x\n", "0\r\n", "9999999999\n"};
        for (unsigned i = 0; i < sizeof invalid / sizeof invalid[0]; i++)
            if (display_reply(invalid[i], strlen(invalid[i]), &value)) return 1;
        return 0;
    }
    if (!strcmp(argv[1], "bus-parse")) {
        const char valid[] = SESSION_BUS_ADDRESS ",guid=0123456789abcdef0123456789ABCDEF\n";
        if (!bus_reply(valid, sizeof valid - 1)) return 1;
        const char *invalid[] = {
            "", SESSION_BUS_ADDRESS, SESSION_BUS_ADDRESS "\n",
            "unix:path=/tmp/other,guid=0123456789abcdef0123456789abcdef\n",
            SESSION_BUS_ADDRESS ",guid=0123456789abcdef0123456789abcdeg\n",
            SESSION_BUS_ADDRESS ",guid=0123456789abcdef0123456789abcdef\r\n",
            SESSION_BUS_ADDRESS ",guid=0123456789abcdef0123456789abcdef\nextra\n"
        };
        for (unsigned i = 0; i < sizeof invalid / sizeof invalid[0]; i++)
            if (bus_reply(invalid[i], strlen(invalid[i]))) return 1;
        for (size_t i = 0; i < sizeof valid - 1; i++)
            if (bus_reply(valid, i)) return 1;
        return 0;
    }
    if (!strcmp(argv[1], "bus-exit")) {
        int pipes[2];
        if (pipe2(pipes, O_CLOEXEC | O_NONBLOCK)) return 2;
        pid_t peers[3];
        for (int i = 0; i < 3; i++) {
            peers[i] = fork();
            if (peers[i] < 0) return 2;
            if (!peers[i]) { usleep(i == 0 ? 40000 : 500000); _exit(i == 0 ? 42 : 0); }
        }
        uint64_t started = now_ms();
        bool ready = wait_session_bus(pipes[0], peers[0], peers[1], peers[2]);
        for (int i = 0; i < 3; i++) { kill(peers[i], SIGTERM); waitpid(peers[i], NULL, 0); }
        close(pipes[0]); close(pipes[1]);
        return ready || now_ms() - started > 2000 || !strstr(failure, "session bus exited with status 42");
    }
    if (!strcmp(argv[1], "exit")) {
        int pipes[2];
        if (pipe2(pipes, O_CLOEXEC | O_NONBLOCK)) return 2;
        pid_t pid = fork();
        if (pid < 0) return 2;
        if (!pid) { usleep(40000); _exit(42); }
        uint64_t started = now_ms();
        bool ready = wait_display(pipes[0], pid);
        close(pipes[0]); close(pipes[1]);
        return ready || now_ms() - started > 2000 || !strstr(failure, "status 42");
    }
    if (!strcmp(argv[1], "escape")) {
        unsigned char data[1000]; memset(data, 27, sizeof data); outer_pid = 123;
        kmsg_fragment(STDOUT_FILENO, "test", data, sizeof data);
        return 0;
    }
    return 2;
}
''')
        cls.readiness = Path(cls.temporary.name) / "readiness"
        subprocess.run([compiler, "-Wall", "-Wextra", "-Werror", "-std=c11",
                        str(readiness), "-o", str(cls.readiness)], check=True)
        nodes = Path(cls.temporary.name) / "nodes.c"
        nodes.write_text('#define main supervisor_main\n'
                         '#define lstat fixture_lstat\n#define mknod fixture_mknod\n'
                         '#define chown fixture_chown\n#define chmod fixture_chmod\n#include ' +
                         json.dumps(str(BOARD / "runtime/app-supervisor.c")) + r'''
#undef main
#undef lstat
#undef mknod
#undef chown
#undef chmod
static int created, ownership, permissions, source_kind;
static unsigned source_minor = 3;
static mode_t source_permissions;
int fixture_lstat(const char *path, struct stat *st) {
    if (strcmp(path, "/dev/null")) { errno = ENOENT; return -1; }
    memset(st, 0, sizeof *st);
    st->st_mode = source_kind | source_permissions;
    st->st_rdev = makedev(1, source_minor);
    return 0;
}
int fixture_mknod(const char *path, mode_t mode, dev_t device) {
    if (strcmp(path, RUNTIME "/dev/null") || mode != (S_IFCHR | 0666) || device != makedev(1, 3)) return -1;
    created++; return 0;
}
int fixture_chown(const char *path, uid_t user, gid_t group) {
    if (strcmp(path, RUNTIME "/dev/null") || user || group) return -1;
    ownership++; return 0;
}
int fixture_chmod(const char *path, mode_t mode) {
    if (strcmp(path, RUNTIME "/dev/null") || mode != 0666) return -1;
    permissions++; return 0;
}
int main(void) {
    source_kind = S_IFCHR;
    // Coldplug may change the source to 0660 or 0600. Private application
    // nodes must still receive 0666, independent of source permissions/umask.
    mode_t modes[] = {0666, 0660, 0600};
    for (unsigned i = 0; i < sizeof modes / sizeof modes[0]; i++) {
        created = ownership = permissions = 0; source_permissions = modes[i];
        if (private_basic_device("null", 1, 3) || created != 1 || ownership != 1 || permissions != 1) return 1;
    }
    created = 0; source_minor = 5;
    if (private_basic_device("null", 1, 3) != -1 || errno != ENODEV || created) return 1;
    source_minor = 3; source_kind = S_IFREG;
    if (private_basic_device("null", 1, 3) != -1 || errno != ENODEV || created) return 1;
    source_kind = S_IFLNK;
    if (private_basic_device("null", 1, 3) != -1 || errno != ENODEV || created) return 1;
    return 0;
}
''')
        cls.nodes = Path(cls.temporary.name) / "nodes"
        subprocess.run([compiler, "-Wall", "-Wextra", "-Werror", "-std=c11",
                        str(nodes), "-o", str(cls.nodes)], check=True)
        udev = Path(cls.temporary.name) / "udev.c"
        udev.write_text('#define main supervisor_main\n#define access fixture_access\n#define mount fixture_mount\n#include ' +
                        json.dumps(str(BOARD / "runtime/app-supervisor.c")) + r'''
#undef main
#undef access
#undef mount
static const char *const expected[] = {
    RUNTIME "/usr/lib/udev/rules.d", RUNTIME "/etc/udev/rules.d",
    RUNTIME "/usr/local/lib/udev/rules.d", RUNTIME "/run/udev/rules.d"
};
static int mounted, denied = -1;
int fixture_access(const char *path, int mode) {
    if (mode != F_OK) return -1;
    for (unsigned i = 0; i < sizeof expected / sizeof expected[0]; i++)
        if (!strcmp(path, expected[i])) return 0;
    return -1;
}
int fixture_mount(const char *source, const char *target, const char *type, unsigned long flags, const void *data) {
    if (mounted >= 8 || strcmp(target, expected[mounted / 2]) || type || data) return -1;
    if (mounted % 2 == 0) {
        if (!source || strcmp(source, "/run/diamond-services/udev-rules") || flags != (MS_BIND | MS_REC)) return -1;
    } else {
        if (source || flags != (MS_BIND | MS_REMOUNT | MS_RDONLY | MS_NOSUID | MS_NODEV)) return -1;
    }
    if (mounted++ == denied) { errno = EPERM; return -1; }
    return 0;
}
int main(void) {
    if (modem_udev_rules() || mounted != 8) return 1;
    mounted = 0; denied = 3;
    if (modem_udev_rules() != -1 || mounted != 4) return 1;
    return 0;
}
''')
        cls.udev = Path(cls.temporary.name) / "udev"
        subprocess.run([compiler, "-Wall", "-Wextra", "-Werror", "-std=c11",
                        str(udev), "-o", str(cls.udev)], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def command(self, *arguments):
        return subprocess.run([str(self.binary), "--plan", *arguments], text=True, capture_output=True)

    def test_external_apps_and_native_service_clients_have_distinct_uids(self):
        for name, uid in (("xbox", 65534), ("phone", 1000), ("network", 1000), ("alice", 1000)):
            result = self.command("launch", name, "--width", "1024", "--height", "522")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(f"uid={uid}", result.stdout)

    def test_camera_has_an_unprivileged_plan_and_no_arbitrary_file_argument(self):
        plan = self.command("launch", "camera", "--width", "1024", "--height", "552")
        self.assertEqual(plan.returncode, 0, plan.stderr)
        self.assertIn("app=camera", plan.stdout)
        self.assertIn("uid=65534", plan.stdout)
        bad = self.command("launch", "camera", "/storage/Device/anything", "--width", "1024", "--height", "552")
        self.assertNotEqual(bad.returncode, 0)

    def test_neogeo_and_books_accept_no_files_or_installers(self):
        size = ["--width", "1024", "--height", "552"]
        for app in ("neogeo", "books"):
            plan = self.command("launch", app, *size)
            self.assertEqual(plan.returncode, 0, plan.stderr)
            self.assertIn("uid=65534", plan.stdout)
            for path in ("/storage/Device/title.cti", "/storage/SD/books/title.pdf"):
                self.assertNotEqual(self.command("launch", app, path, *size).returncode, 0)
        game = self.command("launch", "neogeo", "--game", "new-game", *size)
        self.assertEqual(game.returncode, 0, game.stderr)
        for invalid in ("", "../other", "/bin/app", "neogeo", "file.cti", "-option", "x"*64):
            self.assertNotEqual(self.command("launch", "neogeo", "--game", invalid, *size).returncode, 0)

    def test_retired_firefox_is_not_launchable(self):
        for name in ("browser", "firefox", "firefox-esr"):
            self.assertNotEqual(self.command("launch", name, "--width", "1024", "--height", "522").returncode, 0)

    def test_xserver_display_number_parser_rejects_partial_and_invalid_protocol(self):
        self.assertEqual(subprocess.run([str(self.readiness), "parse"]).returncode, 0)

    def test_session_bus_requires_complete_private_address_and_guid(self):
        self.assertEqual(subprocess.run([str(self.readiness), "bus-parse"]).returncode, 0)

    def test_session_bus_exit_is_reported_before_startup_timeout(self):
        result = subprocess.run([str(self.readiness), "bus-exit"], capture_output=True, text=True, timeout=3)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_private_basic_devices_do_not_inherit_mdev_permissions_or_wrong_identity(self):
        self.assertEqual(subprocess.run([str(self.nodes)]).returncode, 0)

    def test_exited_xserver_is_reaped_and_reported_without_waiting_for_startup_timeout(self):
        result = subprocess.run([str(self.readiness), "exit"], capture_output=True, text=True, timeout=3)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Xvfb exited with status 42", result.stderr)

    def test_failed_launch_kmsg_excerpt_is_bounded_and_escapes_terminal_controls(self):
        result = subprocess.run([str(self.readiness), "escape"], capture_output=True, check=True)
        self.assertLess(len(result.stdout), 800)
        self.assertEqual(result.stdout.count(b"\\x1b"), 160)
        self.assertNotIn(b"\x1b", result.stdout)
        self.assertEqual(result.stdout.count(b"\n"), 1)

    def test_unknown_app_and_nonlandscape_dimensions_are_rejected(self):
        for args in (("launch", "sh", "--width", "1024", "--height", "522"),
                     ("launch", "xbox", "--width", "522", "--height", "1024"),
                     ("launch", "xbox", "--width", "1024", "--height", "0"),
                     ("launch", "xbox", "--width", "1024", "--width", "1024", "--height", "522")):
            self.assertNotEqual(self.command(*args).returncode, 0)

    def test_media_games_require_selected_file_but_xbox_cannot_take_executable(self):
        for name in ("media", "games"):
            self.assertNotEqual(self.command("launch", name, "--width", "1024", "--height", "522").returncode, 0)
            self.assertEqual(self.command("launch", name, "/storage/Device/selected", "--width", "1024", "--height", "522").returncode, 0)
        self.assertNotEqual(self.command("launch", "xbox", "/bin/sh", "--width", "1024", "--height", "522").returncode, 0)

    def test_service_whitelist_cannot_become_an_arbitrary_python_runner(self):
        self.assertEqual(self.command("service", "diamond-services").returncode, 0)
        self.assertNotEqual(self.command("service", "python3", "-c", "pass").returncode, 0)
        self.assertNotEqual(self.command("service", "diamond-services", "--other").returncode, 0)

    def test_polkit_authority_has_fixed_unprivileged_identity_and_no_arbitrary_flags(self):
        result = self.command("service", "polkitd")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("binary=/usr/lib/polkit-1/polkitd uid=103", result.stdout)
        self.assertNotEqual(self.command("service", "polkitd", "--replace").returncode, 0)
        self.assertEqual(self.command("service", "dbus-send", "--system").returncode, 0)
        self.assertIn("polkitd", runtime.RUNTIME_PACKAGES)
        self.assertIn("dbus-bin", runtime.RUNTIME_PACKAGES)
        self.assertIn("usr/lib/polkit-1/polkitd", runtime.REQUIRED_ELF)
        self.assertIn("usr/bin/dbus-send", runtime.REQUIRED_ELF)

    def test_modem_udevd_has_fixed_arguments_and_masks_every_rule_directory(self):
        result = self.command("service", "systemd-udevd")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("binary=/usr/lib/systemd/systemd-udevd uid=0", result.stdout)
        self.assertNotEqual(self.command("service", "systemd-udevd", "--daemon").returncode, 0)
        self.assertEqual(self.command("service", "udevadm", "info", "--query=property").returncode, 0)
        self.assertEqual(subprocess.run([str(self.udev)]).returncode, 0)
        self.assertIn("udev", runtime.RUNTIME_PACKAGES)
        self.assertIn("usr/lib/systemd/systemd-udevd", runtime.REQUIRED_ELF)
        self.assertIn("usr/bin/udevadm", runtime.REQUIRED_ELF)

    def test_audio_watcher_and_controls_keep_fixed_argument_contract(self):
        for action in ("start", "watch", "up", "down", "mute", "status"):
            self.assertEqual(self.command("service", "diamond-audio", action).returncode, 0)
        for args in ((), ("--help",), ("watch", "extra"), ("-c", "pass")):
            self.assertNotEqual(self.command("service", "diamond-audio", *args).returncode, 0)

    def test_foreground_launch_requires_committed_regular_storage_marker(self):
        marker = Path(self.temporary.name) / "storage-kind"
        def check(value):
            marker.write_bytes(value)
            marker.chmod(0o644)
            return subprocess.run([str(self.storage), str(marker)]).returncode
        for value in (b"ram\n", b"emmc\n"):
            self.assertEqual(check(value), 0)
        for value in (b"unavailable\n", b"", b"ram", b"emmc\nother\n"):
            self.assertNotEqual(check(value), 0)
        check(b"ram\n")
        marker.chmod(0o666)
        self.assertNotEqual(subprocess.run([str(self.storage), str(marker)]).returncode, 0)
        marker.unlink()
        self.assertNotEqual(subprocess.run([str(self.storage), str(marker)]).returncode, 0)
        target = marker.with_suffix(".target")
        target.write_bytes(b"ram\n")
        marker.symlink_to(target)
        self.assertNotEqual(subprocess.run([str(self.storage), str(marker)]).returncode, 0)


if __name__ == "__main__":
    unittest.main()
