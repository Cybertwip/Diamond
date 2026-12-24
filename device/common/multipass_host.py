#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Start the installed macOS Multipass service and selected build VM on demand."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time

DAEMON_PLIST = Path('/Library/LaunchDaemons/com.canonical.multipassd.plist')
DAEMON_JOB = 'system/com.canonical.multipassd'
INSTALLED_CLI = Path('/Library/Application Support/com.canonical.multipass/bin/multipass')
VM_IMAGE = '24.04'
SERVICE_WAIT_SECONDS = 180
VM_WAIT_SECONDS = 300
PROBE_TIMEOUT = 5


def _detail(result):
    return ((result.stderr or '').strip() or (result.stdout or '').strip())[-3000:]


def _authentication_error(result):
    detail = _detail(result).lower()
    return any(word in detail for word in ('permission denied', 'access denied', 'unauthenticated',
                                          'not authenticated', 'authenticate', 'passphrase',
                                          'authorization', 'unauthoriz'))


def _connection_error(result):
    detail = _detail(result).lower()
    return any(word in detail for word in ('cannot connect', 'failed to connect', 'connection refused',
                                           'connection reset', 'socket closed', 'transport is closing'))


def _probe(command, timeout=PROBE_TIMEOUT):
    try:
        return subprocess.run(command, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(command, 124, '', 'Multipass connection probe timed out')


def _instances(result):
    if result.returncode:
        raise ValueError('Multipass service is unavailable: ' + _detail(result))
    try:
        data = json.loads(result.stdout)
        if not isinstance(data, dict) or data.get('errors') or not isinstance(data.get('list'), list):
            raise ValueError('missing instance list or server error')
        instances = {}
        for item in data['list']:
            if (not isinstance(item, dict) or not isinstance(item.get('name'), str)
                    or not isinstance(item.get('state'), str) or item['name'] in instances):
                raise ValueError('invalid or duplicate instance entry')
            instances[item['name']] = item['state']
        return instances
    except (ValueError, TypeError) as exc:
        raise ValueError('Multipass returned an invalid instance list; no VM was created') from exc


def _wait_for_service(cli, timeout=SERVICE_WAIT_SECONDS):
    deadline = time.monotonic() + timeout
    waiting = False
    while True:
        result = _probe([cli, 'list', '--format', 'json'])
        if result.returncode == 0:
            return _instances(result)
        if _authentication_error(result):
            raise ValueError('Multipass client authentication failed: ' + _detail(result)
                             + '. Authenticate this user with Multipass; running the build as root is not a fix.')
        if time.monotonic() >= deadline:
            raise ValueError('Multipass did not become ready. ' + _detail(result)
                             + '. Check /Library/Logs/Multipass/multipassd.log; the runner did not restart a running daemon.')
        if not waiting:
            print(f'Waiting for the Multipass service (up to {timeout:.0f}s)...', flush=True)
            waiting = True
        time.sleep(2)


def _start_service_command(arguments):
    # Use the installed system service only. Do not elevate the CLI/build,
    # install a project-supplied plist, collect passwords or change sudo policy.
    command = ['/bin/launchctl', *arguments]
    if os.geteuid() != 0:
        command = ['/usr/bin/sudo', *([] if _has_terminal() else ['-n']), *command]
        print('Starting the installed Multipass service. macOS may ask for your sudo password.', flush=True)
    result = subprocess.run(command)
    if result.returncode:
        raise ValueError('Could not start the installed Multipass service. Run this make command in an interactive '
                         'Mac Terminal and allow sudo when prompted; the build was not elevated.')


def _has_terminal():
    # GNU make may redirect a parallel recipe's stdin while a controlling
    # terminal is still available. sudo prompts through that terminal itself.
    if sys.stdin.isatty():
        return True
    try:
        descriptor = os.open('/dev/tty', os.O_RDWR | os.O_NOCTTY)
    except OSError:
        return False
    try:
        return os.isatty(descriptor)
    finally:
        os.close(descriptor)


def ensure_service():
    cli = shutil.which('multipass')
    if not cli and INSTALLED_CLI.is_file() and os.access(INSTALLED_CLI, os.X_OK):
        cli = str(INSTALLED_CLI)
        os.environ['PATH'] = str(INSTALLED_CLI.parent) + os.pathsep + os.environ.get('PATH', '')
    if not cli:
        raise ValueError('Multipass is not installed. Install it once with `brew install --cask multipass`; '
                         'subsequent make commands start it automatically.')
    result = _probe([cli, 'list', '--format', 'json'])
    if result.returncode == 0:
        return cli, _instances(result)
    if _authentication_error(result):
        raise ValueError('Multipass client authentication failed: ' + _detail(result)
                         + '. Authenticate this user with Multipass; no service or VM was changed.')
    if os.environ.get('MULTIPASS_SERVER_ADDRESS'):
        raise ValueError('The configured MULTIPASS_SERVER_ADDRESS is unavailable: ' + _detail(result)
                         + '. The local service was not changed for a remote endpoint.')
    if not DAEMON_PLIST.is_file():
        raise ValueError('The installed Multipass system service is missing: ' + str(DAEMON_PLIST)
                         + '. Repair the Multipass installation; no replacement service was installed.')
    installed = DAEMON_PLIST.stat()
    if DAEMON_PLIST.is_symlink() or installed.st_uid != 0 or installed.st_mode & 0o022:
        raise ValueError('The installed Multipass service definition must be a root-owned, non-writable regular plist: '
                         + str(DAEMON_PLIST))
    loaded = _probe(['/bin/launchctl', 'print', DAEMON_JOB])
    running = loaded.returncode == 0 and bool(re.search(r'^\s*(?:state = running|pid = [1-9][0-9]*)\s*$',
                                                       loaded.stdout or '', re.M))
    if not running:
        if loaded.returncode == 0:
            _start_service_command(['kickstart', DAEMON_JOB])
        else:
            # Canonical's macOS installer uses load -w. It also clears a
            # disabled-service override, without unloading any running job.
            _start_service_command(['load', '-w', str(DAEMON_PLIST)])
    return cli, _wait_for_service(cli)


def _run(command, timeout):
    print('+ ' + ' '.join(map(str, command)), flush=True)
    try:
        result = subprocess.run(command, stderr=subprocess.PIPE, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise ValueError('Multipass startup timed out; the existing VM was preserved') from exc
    if result.stderr:
        print(result.stderr.rstrip(), file=sys.stderr, flush=True)
    return result


def _wait_for_catalog(cli):
    # A working list RPC does not imply that the image catalog is initialized.
    # On clients without wait-ready, query the exact release we will launch.
    print(f'Waiting for Multipass to initialize the Ubuntu {VM_IMAGE} image catalog...', flush=True)
    deadline = time.monotonic() + SERVICE_WAIT_SECONDS
    command = [cli, 'wait-ready', '--timeout', '30']
    while True:
        result = _probe(command, timeout=35)
        detail = _detail(result)
        if _authentication_error(result):
            raise ValueError('Multipass client authentication failed: ' + detail)
        if command[1] == 'wait-ready' and result.returncode and 'wait-ready' in detail and any(
                token in detail.lower() for token in ('unknown command', 'unrecognized command',
                                                       'not a valid command', 'invalid command')):
            command = [cli, 'find', VM_IMAGE, '--format', 'json']
            continue
        if not result.returncode:
            if command[1] == 'wait-ready':
                return
            try:
                catalog = json.loads(result.stdout)
                if not isinstance(catalog, dict) or catalog.get('errors') or not isinstance(catalog.get('images'), dict):
                    raise ValueError('missing image list or server error')
            except (ValueError, TypeError) as exc:
                raise ValueError('Multipass returned an invalid image catalog; no VM was created') from exc
            if VM_IMAGE in catalog['images']:
                return
            detail = f'Ubuntu {VM_IMAGE} is not yet available'
        elif not (_connection_error(result) or result.returncode == 124 or any(
                word in detail.lower() for word in ('timed out', 'timeout', 'not ready', 'initializing',
                                                    'initialising', 'unable to find an image'))):
            raise ValueError('Multipass image initialization failed: ' + detail)
        if time.monotonic() >= deadline:
            raise ValueError('Multipass image initialization timed out: ' + detail)
        time.sleep(2)


def ensure_vm(name, jobs):
    cli, states = ensure_service()
    state = states.get(name)
    deadline = time.monotonic() + VM_WAIT_SECONDS
    started = False
    observed = state is not None
    retried = False
    waiting_for_state = False
    while True:
        if state == 'Running':
            # The daemon can report Running before SSH accepts transfers.
            print(f'Waiting for Multipass VM {name} to accept commands...', flush=True)
            while True:
                guest = _probe([cli, 'exec', name, '--', 'true'])
                if guest.returncode == 0:
                    print(f'Using running Multipass VM {name}.', flush=True)
                    return
                if _authentication_error(guest):
                    raise ValueError('Multipass client authentication failed: ' + _detail(guest))
                if time.monotonic() >= deadline:
                    raise ValueError(f'Multipass VM {name} did not accept commands: ' + _detail(guest))
                time.sleep(2)
        command = None
        if state is None:
            if observed or started:
                raise ValueError(f'Multipass VM {name} disappeared during startup; it was not recreated')
            _wait_for_catalog(cli)
            # A daemon that was still initializing, or another client, may
            # have populated the instance list while we waited for images.
            state = _wait_for_service(cli).get(name)
            if state is not None:
                observed = True
                deadline = time.monotonic() + VM_WAIT_SECONDS
                continue
            command = [cli, 'launch', VM_IMAGE, '--name', name, '--cpus', str(min(12, jobs)),
                       '--memory', '8G', '--disk', '40G']
        elif state in ('Stopped', 'Suspended'):
            if not started:
                command = [cli, 'start', name]
        elif state == 'Unknown':
            # On macOS the list RPC can come up while QEMU is still restoring
            # an existing guest. Only observe until the daemon resolves it.
            if not waiting_for_state:
                print(f'Waiting for Multipass to resolve the state of VM {name}...', flush=True)
                waiting_for_state = True
        elif state not in ('Starting', 'Restarting', 'Suspending'):
            raise ValueError(f'Multipass VM {name} is {state}; it was preserved. Resolve that state in Multipass before building.')
        if command:
            result = _run(command, timeout=1800 if state is None else VM_WAIT_SECONDS)
            if result.returncode:
                if _authentication_error(result):
                    raise ValueError('Multipass client authentication failed: ' + _detail(result))
                # A lost response does not tell us whether the action ran.
                # Wait for the socket and reconcile before retrying once.
                state = _wait_for_service(cli).get(name)
                observed = observed or state is not None
                if state not in ('Running', 'Starting', 'Restarting', 'Unknown'):
                    if not retried and _connection_error(result) and (not observed or state in ('Stopped', 'Suspended')):
                        retried = True
                        print('Multipass connection interrupted. Retrying after checking VM state...', flush=True)
                        time.sleep(2)
                        continue
                    raise ValueError(f'Multipass {command[1]} failed for {name}: ' + _detail(result))
            started = True
            deadline = time.monotonic() + VM_WAIT_SECONDS
            print(f'Waiting for Multipass VM {name}...', flush=True)
            if result.returncode:
                continue
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            if state == 'Unknown':
                raise ValueError(f'Multipass VM {name} is still Unknown after {VM_WAIT_SECONDS} seconds. '
                                 f'The VM was preserved. Check `multipass info {name}` and the daemon log.')
            raise ValueError(f'Multipass VM {name} did not become ready within {VM_WAIT_SECONDS} seconds')
        time.sleep(1)
        states = _wait_for_service(cli, timeout=min(remaining, SERVICE_WAIT_SECONDS))
        state = states.get(name)
        observed = observed or state is not None
