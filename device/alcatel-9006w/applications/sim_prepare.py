#!/usr/bin/python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Legacy Qualcomm SIM provisioning. No SIM credentials or raw QMI interface.

Inspired by the MSM UIM selection service in postmarketOS. Unlike that service,
never deactivate an existing session. Select only a single unambiguous USIM
from the board's own live modem, once before ModemManager starts. Do not
persist identifiers, alter SIM security, select a carrier or write modem NV.
"""
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import time


class Unavailable(Exception):
    pass


def endpoint():
    physical = []
    for p in Path('/sys/class/remoteproc').glob('remoteproc*'):
        try:
            device = (p / 'device').resolve(strict=True)
            compat = (device / 'of_node/compatible').read_bytes().split(b'\0')
            if b'qcom,msm8916-mss-pil' in compat and (p / 'state').read_text().strip() == 'running':
                physical.append(device)
        except OSError:
            continue
    if len(physical) != 1:
        raise Unavailable('modem-not-ready')
    ports = []
    for p in Path('/sys/class/wwan').glob('wwan*qmi*'):
        if not re.fullmatch(r'wwan[0-9]{1,3}qmi[0-9]{1,3}', p.name):
            continue
        try:
            real = p.resolve(strict=True)
            node = Path('/dev') / p.name
            st = node.lstat()
            if (physical[0] in real.parents and (real / 'type').read_text().strip() == 'QMI'
                    and stat.S_ISCHR(st.st_mode)
                    and (real / 'dev').read_text().strip() == f'{os.major(st.st_rdev)}:{os.minor(st.st_rdev)}'):
                ports.append(str(node))
        except OSError:
            continue
    if len(ports) != 1:
        raise Unavailable('qmi-port-not-unique-or-ready')
    return ports[0]


def qmi(device, action):
    # No shell, no caller-supplied QMI commands. Keep the raw response in memory.
    try:
        p = subprocess.run(['/usr/bin/qmicli', '-d', device, '--device-open-proxy', action],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                           env={**os.environ, 'LC_ALL': 'C'}, timeout=7, check=False)
    except (OSError, subprocess.TimeoutExpired):
        raise Unavailable('qmi-timeout-or-unavailable') from None
    if p.returncode or len(p.stdout) > 65536:
        raise Unavailable('qmi-request-rejected')
    return p.stdout


def parse_status(text):
    """Read qmicli's 1-based slot and application labels, retaining no identity.

    Refuse duplicate/incomplete headers, invalid AIDs, unknown primary state or
    ambiguous app/card inventory. AID is an application selector, not an IMSI.
    """
    primary = None
    cards = {}
    slot = app = None
    expect_aid = False
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if expect_aid:
            if re.fullmatch(r'(?:[0-9a-fA-F]{2}:){4,31}[0-9a-fA-F]{2}', line):
                app['aid'] = line.upper()
                expect_aid = False
                continue
            expect_aid = False
        if line.startswith('Primary GW:'):
            if primary is not None:
                raise Unavailable('invalid-card-status')
            value = line.split(':', 1)[1].strip()
            match = re.fullmatch(r"slot '([1-5])', application '([1-9]|1[0-6])'", value)
            if value == "session doesn't exist":
                primary = 'missing'
            elif match:
                primary = (int(match[1]), int(match[2]))
            else:
                raise Unavailable('unknown-primary-session')
        elif match := re.fullmatch(r'Slot \[([1-5])\]:', line):
            slot = int(match[1])
            if slot in cards:
                raise Unavailable('invalid-card-status')
            cards[slot] = {'apps': {}}
            app = None
        elif match := re.fullmatch(r'Application \[([1-9]|1[0-6])\]:', line):
            if slot is None or int(match[1]) in cards[slot]['apps']:
                raise Unavailable('invalid-card-status')
            app = {}
            cards[slot]['apps'][int(match[1])] = app
        elif match := re.fullmatch(r"Card state:\s*'([^']+)'", line):
            if slot is None or 'state' in cards[slot]:
                raise Unavailable('invalid-card-status')
            cards[slot]['state'] = match[1]
        elif app is not None:
            for label, key in [('Application type', 'type'), ('Application state', 'state'),
                               ('Personalization state', 'personalization'), ('PIN1 state', 'pin1'),
                               ('UPIN replaces PIN1', 'upin_replaces'), ('PIN2 state', 'pin2')]:
                match = re.fullmatch(re.escape(label) + r":\s*'([^']+)'", line)
                if match:
                    if key in app:
                        raise Unavailable('invalid-card-status')
                    app[key] = match[1]
                    break
            if line == 'Application ID:':
                if 'aid' in app:
                    raise Unavailable('invalid-card-status')
                expect_aid = True
    if primary is None or not cards or any('state' not in c for c in cards.values()):
        raise Unavailable('incomplete-card-status')
    return primary, cards


# libqmi's UIM enumeration nicks, not subscriber or application identifiers.
# Do not collapse distinct rejection states into the same diagnostic.
APPLICATION_STATES = frozenset((
    'unknown', 'detected', 'pin1-or-upin-pin-required',
    'puk1-or-upin-puk-required', 'check-personalization-state',
    'pin1-blocked', 'illegal', 'ready',
))
PIN_STATES = frozenset((
    'not-initialized', 'enabled-not-verified', 'enabled-verified',
    'disabled', 'blocked', 'permanently-blocked',
))
PERSONALIZATION_STATES = frozenset((
    'unknown', 'in-progress', 'ready', 'code-required',
    'puk-code-required', 'permanently-blocked',
))
APPLICATION_TYPES = frozenset((
    'unknown (0)', 'sim (1)', 'usim (2)', 'ruim (3)',
    'csim (4)', 'isim (5)',
))


def diagnostic_value(value, allowed):
    # Explicitly distinguish omitted fields from unknown future enum values.
    # Never include arbitrary firmware text in persistent reports.
    if value is None:
        return 'not-reported'
    return value if value in allowed else 'unrecognized'


def summarize(primary, cards):
    present = [slot for slot, c in cards.items() if c['state'] == 'present']
    result = {'primary_gw': 'missing' if primary == 'missing' else 'selected',
              'present_cards': len(present), 'state': 'observed'}
    if primary != 'missing':
        slot, index = primary
        card = cards.get(slot, {})
        app = card.get('apps', {}).get(index, {})
        card_state = card.get('state')
        result.update({
            'primary_slot': slot,
            'primary_application': index,
            'primary_card_state': ('error' if card_state and card_state.startswith('error:')
                                   else diagnostic_value(card_state, ('absent', 'present', 'error'))),
            'primary_application_type': diagnostic_value(app.get('type'), APPLICATION_TYPES),
            'primary_application_state': diagnostic_value(app.get('state'), APPLICATION_STATES),
            'primary_personalization_state': diagnostic_value(app.get('personalization'), PERSONALIZATION_STATES),
            'primary_pin1_state': diagnostic_value(app.get('pin1'), PIN_STATES),
            'primary_pin2_state': diagnostic_value(app.get('pin2'), PIN_STATES),
            'primary_upin_replaces_pin1': diagnostic_value(app.get('upin_replaces'), ('yes', 'no')),
        })
    return result


def select(primary, cards):
    if primary != 'missing':
        return None, 'existing-session-preserved'
    present = [(slot, card) for slot, card in cards.items() if card['state'] == 'present']
    if len(present) != 1:
        return None, 'no-unique-present-card'
    slot, card = present[0]
    # An additional SIM/USIM application also makes the selection ambiguous.
    candidates = [(index, app) for index, app in card['apps'].items()
                  if app.get('type') in ('sim (1)', 'usim (2)')]
    if len(candidates) != 1:
        return None, 'no-unique-subscriber-application'
    index, app = candidates[0]
    if (app.get('type') != 'usim (2)' or app.get('state') not in ('detected', 'ready')
            or not app.get('aid') or app.get('upin_replaces') != 'no'
            or app.get('personalization') not in ('ready', 'unknown')
            or app.get('pin1') not in ('disabled', 'enabled-verified', 'not-initialized')):
        return None, 'application-not-eligible'
    return (slot, index, app['aid']), 'candidate'


def prepare(device, mode, request=qmi, manager_check=lambda: False):
    primary, cards = parse_status(request(device, '--uim-get-card-status'))
    result = summarize(primary, cards)
    candidate, reason = select(primary, cards)
    if mode == 'status':
        return {**result, 'selection_status': reason}
    if candidate is None:
        return {**result, 'state': reason}
    # Recheck before a one-time selection; never retry an ambiguous write.
    fresh_primary, fresh_cards = parse_status(request(device, '--uim-get-card-status'))
    if select(fresh_primary, fresh_cards)[0] != candidate:
        return {**summarize(fresh_primary, fresh_cards), 'state': 'card-or-session-changed'}
    slot, index, aid = candidate
    if manager_check():
        return {**result, 'state': 'modemmanager-present-or-bus-unavailable'}
    try:
        request(device, f'--uim-change-provisioning-session=session-type=primary-gw-provisioning,activate=yes,slot={slot},aid={aid}')
    except Unavailable:
        return {**result, 'state': 'selection-failed-or-unconfirmed'}
    try:
        primary, cards = parse_status(request(device, '--uim-get-card-status'))
    except Unavailable:
        return {**result, 'state': 'selection-acknowledged-unverified'}
    return {**summarize(primary, cards), 'state': 'selection-confirmed' if primary == (slot, index) else 'selection-acknowledged-unverified'}


def manager_present():
    # Fail closed if an existing manager is running. A CLI status read is
    # permitted while ModemManager owns the port, through the libqmi proxy.
    try:
        import dbus
        bus = dbus.SystemBus(private=True)
        try:
            return bool(bus.name_has_owner('org.freedesktop.ModemManager1'))
        finally:
            bus.close()
    except Exception:
        return True


def main():
    if len(sys.argv) != 2 or sys.argv[1] not in ('status', 'prepare') or os.geteuid() != 0:
        return 2
    mode = sys.argv[1]
    try:
        if mode == 'prepare':
            # Once per boot even if the helper is called again. No automatic
            # reset or retry of a possibly completed provisioning request.
            if manager_present():
                raise Unavailable('modemmanager-present-or-bus-unavailable')
            try:
                fd = os.open('/run/diamond-services/sim-prepare.attempted', os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
                os.close(fd)
            except FileExistsError:
                raise Unavailable('already-attempted') from None
        deadline = time.monotonic() + 8
        while True:
            try:
                device = endpoint()
                break
            except Unavailable:
                if mode == 'status' or time.monotonic() >= deadline:
                    raise
                time.sleep(0.5)
        if mode == 'prepare' and manager_present():
            raise Unavailable('modemmanager-present-or-bus-unavailable')
        result = prepare(device, mode, manager_check=manager_present)
    except Unavailable as e:
        result = {'state': str(e)}
    except Exception:
        result = {'state': 'helper-error'}
    if mode == 'prepare':
        fd, tmp = tempfile.mkstemp(prefix='.sim-preparation-', dir='/run/diagnostics')
        try:
            with os.fdopen(fd, 'w') as f:
                json.dump(result, f, sort_keys=True)
                f.write('\n')
            os.replace(tmp, '/run/diagnostics/sim-preparation.json')
        finally:
            Path(tmp).unlink(missing_ok=True)
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == '__main__':
    sys.exit(main())
