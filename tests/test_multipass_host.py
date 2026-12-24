#!/usr/bin/env python3
"""Model daemon/VM states without running macOS or privileged commands."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('diamond_test_multipass_host', ROOT / 'device/common/multipass_host.py')
host = importlib.util.module_from_spec(spec)
spec.loader.exec_module(host)
HAS_TERMINAL = host._has_terminal
CLI = '/installed/multipass'
VM = 'diamond'


def response(states=None, error='', code=0):
    stdout = json.dumps({'errors': [], 'list': [{'name': name, 'state': state} for name, state in (states or {}).items()]})
    return subprocess.CompletedProcess([], code, stdout if not error else '', error)


class MultipassStartupTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.list_responses = [response({VM: 'Running'})]
        self.launchd = subprocess.CompletedProcess([], 1, '', 'Could not find service')
        self.action_status = 0
        self.catalog = subprocess.CompletedProcess([], 0, '', '')
        self.images = []
        self.guest = []
        self.vm_actions = []
        plist = Mock()
        plist.__str__ = Mock(return_value='/Library/LaunchDaemons/com.canonical.multipassd.plist')
        plist.is_file.return_value = True
        plist.is_symlink.return_value = False
        plist.stat.return_value = SimpleNamespace(st_uid=0, st_mode=0o100644)
        self.plist = plist
        patches = [patch.dict(os.environ, {'PATH': '/test/bin'}, clear=True),
                   patch.object(host.shutil, 'which', return_value=CLI),
                   patch.object(host, 'DAEMON_PLIST', plist),
                   patch.object(host.os, 'geteuid', return_value=1000),
                   patch.object(host, '_has_terminal', return_value=True),
                   patch.object(host.time, 'sleep'),
                   patch.object(host.subprocess, 'run', side_effect=self.process)]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)

    def process(self, command, **options):
        self.calls.append((command, options))
        if command[1:4] == ['list', '--format', 'json']:
            if not self.list_responses:
                self.fail('Unexpected unbounded service/VM poll')
            result = self.list_responses.pop(0)
            if isinstance(result, BaseException):
                raise result
            return result
        if command[:3] == ['/bin/launchctl', 'print', host.DAEMON_JOB]:
            return self.launchd
        if command[1:2] == ['wait-ready']:
            return self.catalog
        if command[1:2] == ['find']:
            if not self.images:
                self.fail('Unexpected image catalog poll')
            return self.images.pop(0)
        if command[1:2] == ['exec']:
            return self.guest.pop(0) if self.guest else response()
        if command[1] in ('launch', 'start') and self.vm_actions:
            return self.vm_actions.pop(0)
        return subprocess.CompletedProcess(command, self.action_status, '', '')

    def commands(self):
        return [command for command, _ in self.calls]

    def actions(self):
        return [c for c in self.commands() if c[0] == '/usr/bin/sudo' or c[1:2] in (['launch'], ['start'])]

    def test_running_daemon_and_vm_require_no_privileged_or_start_action(self):
        host.ensure_vm(VM, 16)
        self.assertEqual(self.commands(), [[CLI, 'list', '--format', 'json'], [CLI, 'exec', VM, '--', 'true']])

    def test_unloaded_daemon_is_loaded_with_native_sudo_then_existing_vm_reused(self):
        self.list_responses = [response(error='cannot connect to daemon', code=1), response({VM: 'Running'})]
        host.ensure_vm(VM, 8)
        self.assertEqual(self.actions(), [['/usr/bin/sudo', '/bin/launchctl', 'load', '-w', str(self.plist)]])
        options = next(opts for command, opts in self.calls if command[0] == '/usr/bin/sudo')
        self.assertEqual(options, {})  # terminal streams inherited; no password interception

    def test_loaded_stopped_daemon_is_kickstarted_without_forcing_restart(self):
        self.list_responses = [response(error='connection refused', code=1), response({VM: 'Running'})]
        self.launchd = subprocess.CompletedProcess([], 0, 'state = waiting\n', '')
        host.ensure_vm(VM, 8)
        self.assertEqual(self.actions(), [['/usr/bin/sudo', '/bin/launchctl', 'kickstart', host.DAEMON_JOB]])

    def test_running_daemon_is_waited_for_without_restart(self):
        self.list_responses = [response(error='connection refused', code=1), response({VM: 'Running'})]
        self.launchd = subprocess.CompletedProcess([], 0, '  state = running\n  pid = 123\n', '')
        host.ensure_vm(VM, 8)
        self.assertEqual(self.actions(), [])

    def test_authentication_failure_is_not_treated_as_missing_vm(self):
        for error in ('Please authenticate with a passphrase', 'Permission denied', 'unauthorized client'):
            with self.subTest(error=error):
                self.calls.clear()
                self.list_responses = [response(error=error, code=1)]
                with self.assertRaisesRegex(ValueError, 'authentication failed'):
                    host.ensure_vm(VM, 8)
                self.assertEqual(self.actions(), [])
                self.assertEqual(len(self.calls), 1)

    def test_remote_endpoint_failure_does_not_start_unrelated_local_service(self):
        self.list_responses = [response(error='connection refused', code=1)]
        with patch.dict(os.environ, {'MULTIPASS_SERVER_ADDRESS': 'remote.example:51001'}):
            with self.assertRaisesRegex(ValueError, 'local service was not changed'):
                host.ensure_vm(VM, 8)
        self.assertEqual(len(self.calls), 1)

    def test_malformed_listing_never_launches_a_vm(self):
        for text in ('', '{}', '{"list": [], "errors": ["backend unavailable"]}',
                     '{"list": [{"name": "diamond"}]}', '{"list": 7}'):
            with self.subTest(text=text):
                self.calls.clear()
                self.list_responses = [subprocess.CompletedProcess([], 0, text, '')]
                with self.assertRaisesRegex(ValueError, 'invalid instance list'):
                    host.ensure_vm(VM, 8)
                self.assertEqual(self.actions(), [])

    def test_only_successful_missing_lookup_launches_selected_vm(self):
        self.list_responses = [response({'another-vm': 'Running'}), response(), response({VM: 'Running'})]
        host.ensure_vm(VM, 16)
        self.assertEqual(self.actions(), [[CLI, 'launch', '24.04', '--name', VM, '--cpus', '12', '--memory', '8G', '--disk', '40G']])
        self.assertIn([CLI, 'wait-ready', '--timeout', '30'], self.commands())

    def test_old_client_waits_for_the_release_image_before_launch(self):
        self.list_responses = [response(), response(), response({VM: 'Running'})]
        self.catalog = subprocess.CompletedProcess([], 1, '', "Unknown command or alias 'wait-ready'")
        self.images = [response(error='cannot connect to the multipass socket', code=1),
                       subprocess.CompletedProcess([], 0, '{"images":{"daily:24.04":{}}}', ''),
                       subprocess.CompletedProcess([], 0, '{"images":{"24.04":{"os":"Ubuntu"}}}', '')]
        host.ensure_vm(VM, 3)
        self.assertEqual(self.commands().count([CLI, 'find', '24.04', '--format', 'json']), 3)
        self.assertEqual(self.actions()[0][self.actions()[0].index('--cpus') + 1], '3')

    def test_instance_appearing_during_catalog_startup_is_reused(self):
        self.list_responses = [response(), response({VM: 'Stopped'}), response({VM: 'Running'})]
        host.ensure_vm(VM, 8)
        self.assertEqual(self.actions(), [[CLI, 'start', VM]])

    def test_unavailable_catalog_times_out_without_launch(self):
        self.list_responses = [response()]
        self.catalog = response(error='image catalog is initializing', code=1)
        with patch.object(host.time, 'monotonic', side_effect=[0, 0, host.SERVICE_WAIT_SECONDS + 1]):
            with self.assertRaisesRegex(ValueError, 'image initialization timed out'):
                host.ensure_vm(VM, 8)
        self.assertEqual(self.actions(), [])

    def test_running_vm_must_accept_commands_before_deadline(self):
        self.guest = [response(error='SSH not ready', code=1)]
        with patch.object(host.time, 'monotonic', side_effect=[0, host.VM_WAIT_SECONDS + 1]):
            with self.assertRaisesRegex(ValueError, 'did not accept commands'):
                host.ensure_vm(VM, 8)
        self.assertEqual(self.actions(), [])

    def test_launch_socket_loss_waits_for_service_and_reuses_vm(self):
        lost = response(error='launch failed: cannot connect to the multipass socket', code=1)
        self.list_responses = [response(), response(), lost, lost, response({VM: 'Starting'}),
                               lost, response({VM: 'Running'})]
        self.vm_actions = [lost]
        self.guest = [response(error='SSH not ready', code=1), response()]
        host.ensure_vm(VM, 8)
        self.assertEqual([cmd[1] for cmd in self.actions()], ['launch'])
        self.assertEqual(self.commands().count([CLI, 'exec', VM, '--', 'true']), 2)

    def test_launch_socket_loss_retries_once_only_after_confirmed_absence(self):
        lost = response(error='launch failed: cannot connect to the multipass socket', code=1)
        self.list_responses = [response(), response(), lost, response(), response(), response({VM: 'Running'})]
        self.vm_actions = [lost, response()]
        host.ensure_vm(VM, 8)
        self.assertEqual([cmd[1] for cmd in self.actions()], ['launch', 'launch'])
        self.assertEqual([cmd[1] for cmd in self.commands()],
                         ['list', 'wait-ready', 'list', 'launch', 'list', 'list',
                          'wait-ready', 'list', 'launch', 'list', 'exec'])

    def test_persistent_socket_failure_cannot_loop_launch(self):
        lost = response(error='cannot connect to the multipass socket', code=1)
        self.list_responses = [response()] * 5
        self.vm_actions = [lost, lost]
        with self.assertRaisesRegex(ValueError, 'cannot connect'):
            host.ensure_vm(VM, 8)
        self.assertEqual([cmd[1] for cmd in self.actions()], ['launch', 'launch'])

    def test_start_never_turns_into_launch_after_socket_loss(self):
        lost = response(error='cannot connect to the multipass socket', code=1)
        self.list_responses = [response({VM: 'Stopped'}), lost, response()]
        self.vm_actions = [lost]
        with self.assertRaisesRegex(ValueError, 'cannot connect'):
            host.ensure_vm(VM, 8)
        self.assertEqual(self.actions(), [[CLI, 'start', VM]])

    def test_non_transient_launch_error_is_preserved(self):
        self.list_responses = [response()] * 3
        self.vm_actions = [response(error='not enough disk space', code=1)]
        with self.assertRaisesRegex(ValueError, 'not enough disk space'):
            host.ensure_vm(VM, 8)
        self.assertEqual(len(self.actions()), 1)

    def test_catalog_failure_is_not_ignored_and_does_not_launch(self):
        self.list_responses = [response()]
        self.catalog = subprocess.CompletedProcess([], 1, '', 'image information initialization failed')
        with self.assertRaisesRegex(ValueError, 'image initialization failed'):
            host.ensure_vm(VM, 8)
        self.assertEqual(self.actions(), [])

    def test_stopped_or_suspended_vm_is_started_once(self):
        for state in ('Stopped', 'Suspended'):
            with self.subTest(state=state):
                self.calls.clear()
                self.list_responses = [response({VM: state}), response({VM: 'Starting'}), response({VM: 'Running'})]
                host.ensure_vm(VM, 8)
                self.assertEqual(self.actions(), [[CLI, 'start', VM]])

    def test_suspending_vm_is_resumed_after_transition_finishes(self):
        self.list_responses = [response({VM: 'Suspending'}), response({VM: 'Suspended'}), response({VM: 'Running'})]
        host.ensure_vm(VM, 8)
        self.assertEqual(self.actions(), [[CLI, 'start', VM]])

    def test_starting_vm_is_only_waited_for(self):
        self.list_responses = [response({VM: 'Starting'}), response({VM: 'Running'})]
        host.ensure_vm(VM, 8)
        self.assertEqual(self.actions(), [])

    def test_unknown_during_daemon_start_settles_without_second_start(self):
        self.list_responses = [response(error='connection refused', code=1), response({VM: 'Unknown'}),
                               response({VM: 'Unknown'}), response({VM: 'Running'})]
        host.ensure_vm(VM, 8)
        self.assertEqual(self.actions(), [['/usr/bin/sudo', '/bin/launchctl', 'load', '-w', str(self.plist)]])
        self.assertEqual(self.commands()[-1], [CLI, 'exec', VM, '--', 'true'])

    def test_unknown_can_resolve_to_stopped_before_start(self):
        self.list_responses = [response({VM: 'Unknown'}), response({VM: 'Stopped'}),
                               response({VM: 'Unknown'}), response({VM: 'Running'})]
        host.ensure_vm(VM, 8)
        self.assertEqual(self.actions(), [[CLI, 'start', VM]])

    def test_unknown_does_not_authorize_replacement_or_wait_forever(self):
        self.list_responses = [response({VM: 'Unknown'}), response()]
        with self.assertRaisesRegex(ValueError, 'not recreated'):
            host.ensure_vm(VM, 8)
        self.list_responses = [response({VM: 'Unknown'})]
        with patch.object(host.time, 'monotonic', side_effect=[0, host.VM_WAIT_SECONDS + 1]):
            with self.assertRaisesRegex(ValueError, 'still Unknown.*preserved'):
                host.ensure_vm(VM, 8)
        self.assertEqual(self.actions(), [])

    def test_unusual_vm_states_are_preserved(self):
        for state in ('Deleted', 'Unavailable', 'Delayed Shutdown'):
            with self.subTest(state=state):
                self.calls.clear()
                self.list_responses = [response({VM: state})]
                with self.assertRaisesRegex(ValueError, 'was preserved'):
                    host.ensure_vm(VM, 8)
                self.assertEqual(self.actions(), [])

    def test_disappeared_vm_is_not_recreated(self):
        self.list_responses = [response({VM: 'Starting'}), response()]
        with self.assertRaisesRegex(ValueError, 'not recreated'):
            host.ensure_vm(VM, 8)
        self.assertEqual(self.actions(), [])

    def test_service_probe_timeout_can_recover_without_unbounded_wait(self):
        self.list_responses = [subprocess.TimeoutExpired([CLI], 5), response({VM: 'Running'})]
        host.ensure_vm(VM, 8)
        self.assertEqual(len(self.actions()), 1)

    def test_noninteractive_start_uses_sudo_n(self):
        self.list_responses = [response(error='connection refused', code=1), response({VM: 'Running'})]
        with patch.object(host, '_has_terminal', return_value=False):
            host.ensure_vm(VM, 8)
        self.assertEqual(self.actions()[0][:3], ['/usr/bin/sudo', '-n', '/bin/launchctl'])

    def test_sudo_failure_preserves_original_vm_without_fallback_root_client(self):
        self.list_responses = [response(error='connection refused', code=1)]
        self.action_status = 1
        with self.assertRaisesRegex(ValueError, 'interactive Mac Terminal'):
            host.ensure_vm(VM, 8)
        self.assertEqual(len(self.actions()), 1)
        self.assertIn('/bin/launchctl', self.actions()[0])

    def test_untrusted_or_missing_plist_is_not_elevated(self):
        for missing, owner, mode in ((True, 0, 0o100644), (False, 1000, 0o100644), (False, 0, 0o100666)):
            with self.subTest(missing=missing, owner=owner):
                self.calls.clear()
                self.list_responses = [response(error='connection refused', code=1)]
                self.plist.is_file.return_value = not missing
                self.plist.stat.return_value = SimpleNamespace(st_uid=owner, st_mode=mode)
                with self.assertRaises(ValueError):
                    host.ensure_vm(VM, 8)
                self.assertEqual(self.actions(), [])

    def test_running_daemon_timeout_does_not_force_restart(self):
        self.list_responses = [response(error='connection refused', code=1), response(error='connection refused', code=1)]
        self.launchd = subprocess.CompletedProcess([], 0, 'state = running\n', '')
        with patch.object(host.time, 'monotonic', side_effect=[0, host.SERVICE_WAIT_SECONDS + 1]):
            with self.assertRaisesRegex(ValueError, 'did not become ready'):
                host.ensure_vm(VM, 8)
        self.assertEqual(self.actions(), [])

    def test_vm_wait_timeout_does_not_restart(self):
        self.list_responses = [response({VM: 'Starting'})]
        with patch.object(host.time, 'monotonic', side_effect=[0, host.VM_WAIT_SECONDS + 1]):
            with self.assertRaisesRegex(ValueError, 'did not become ready'):
                host.ensure_vm(VM, 8)
        self.assertEqual(self.actions(), [])

    def test_parallel_make_can_prompt_through_controlling_terminal(self):
        # Test the real function, bypassing the default per-test terminal mock.
        with patch.object(host.sys.stdin, 'isatty', return_value=False), \
             patch.object(host.os, 'open', return_value=91) as opening, \
             patch.object(host.os, 'isatty', return_value=True), \
             patch.object(host.os, 'close') as closing:
            self.assertTrue(HAS_TERMINAL())
            opening.assert_called_once_with('/dev/tty', os.O_RDWR | os.O_NOCTTY)
            closing.assert_called_once_with(91)


if __name__ == '__main__':
    unittest.main()
