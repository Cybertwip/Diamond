#!/usr/bin/python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Private, read-only Pixi 7 diagnostic report. No arbitrary QMI requests.

Collect only typed state, fixed enum strings and counts. In particular, never
serialize raw qmicli output, modem identity, SIM identifiers, AIDs, network
addresses, phone numbers, credentials, SSIDs or modem filesystem contents.
"""
import gzip
import json
import os
from pathlib import Path
import re
import subprocess
import time

CONFIG = ('RPMSG', 'RPMSG_QCOM_SMD', 'QRTR', 'QRTR_SMD', 'QCOM_QMI_HELPERS',
          'WWAN', 'QCOM_BAM_DMUX', 'RPMSG_WWAN_CTRL', 'RMNET', 'QCOM_WCNSS_PIL',
          'QCOM_WCNSS_CTRL', 'WCN36XX', 'CFG80211', 'MAC80211', 'WLAN', 'RFKILL',
          'RTC_CLASS', 'RTC_DRV_PM8XXX', 'RTC_HCTOSYS', 'IKCONFIG_PROC',
          'QCOM_SYSMON', 'QCOM_SMEM', 'QCOM_SMEM_STATE', 'QCOM_SMSM',
          'QCOM_SMP2P', 'QCOM_APCS_IPC', 'QCOM_RPMPD', 'QCOM_CLK_SMD_RPM',
          'DEBUG_FS')
STATES = frozenset(('unknown', 'detected', 'ready', 'illegal', 'pin1-blocked',
                    'pin1-or-upin-pin-required', 'puk1-or-upin-puk-required',
                    'check-personalization-state'))
PERSONALIZATION = frozenset(('unknown', 'ready', 'code-required', 'puk-required',
                            'in-progress', 'permanently-blocked'))
FEATURES = frozenset(('gw-network', 'gw-network-subset', 'gw-service-provider',
                      'gw-corporate', 'gw-uim', 'gw-spn', 'gw-sp-ehplmn'))
REGISTRATION = frozenset(('not-registered', 'registered', 'not-registered-searching',
                          'registration-denied', 'unknown'))
REJECTS = frozenset(('imsi-unknown-in-hlr', 'gprs-not-allowed', 'ps-services-not-allowed',
                     'no-suitable-cells-in-location-area', 'no-cells-in-location-area',
                     'illegal-ms', 'illegal-me', 'plmn-not-allowed', 'roaming-not-allowed-in-location-area'))
RADIOS = frozenset(('gsm', 'umts', 'wcdma', 'lte', 'cdma-1x', 'cdma-1xevdo', '5gnr', 'td-scdma'))
POWER = frozenset(('online', 'offline', 'low-power', 'factory-test', 'resetting',
                   'shutting-down', 'persistent-low-power', 'mode-only-low-power'))


def read_text(path, limit=65536):
    try:
        with open(path, 'rb') as f:
            b = f.read(limit + 1)
        return b.decode('utf-8', 'replace') if len(b) <= limit else ''
    except OSError:
        return ''


def command(argv, timeout=5):
    try:
        result = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                timeout=timeout, check=False, env={**os.environ, 'LC_ALL': 'C'})
        if result.returncode or len(result.stdout) > 262144:
            return None
        return result.stdout.decode('utf-8', 'replace')
    except (OSError, subprocess.TimeoutExpired):
        return None


def kernel_config(path='/proc/config.gz'):
    try:
        with gzip.open(path, 'rt', encoding='ascii', errors='replace') as f:
            data = f.read(1024 * 1024 + 1)
        if len(data) > 1024 * 1024:
            return {'available': False}
    except (OSError, EOFError):
        return {'available': False}
    output = dict.fromkeys(CONFIG, 'not-reported')
    for line in data.splitlines():
        m = re.fullmatch(r'CONFIG_([A-Z0-9_]+)=([ymn])', line)
        if m and m[1] in output:
            output[m[1]] = m[2]
        m = re.fullmatch(r'# CONFIG_([A-Z0-9_]+) is not set', line)
        if m and m[1] in output:
            output[m[1]] = 'n'
    return {'available': True, 'options': output}


def qrtr_inventory(raw):
    """qrtr-lookup has Service Version Instance Node Port columns.

    A QMI node candidate is not proof of a particular physical modem. Do not
    redirect control traffic automatically: multiple processors expose QRTR.
    """
    if raw is None:
        return {'available': False, 'candidates': []}
    nodes = {}
    for line in raw.splitlines():
        m = re.match(r'^\s*(\d{1,10})\s+\d{1,3}\s+\d{1,10}\s+(\d{1,10})\s+\d{1,10}(?:\s|$)', line)
        if m:
            service, node = map(int, m.groups())
            if service in (1, 2, 3, 11) and node <= 0xffffffff:
                nodes.setdefault(node, set()).add(service)
    return {'available': True, 'nodes_with_qmi_services': len(nodes),
            'candidates': [{'node': node, 'services': sorted(services)}
                           for node, services in sorted(nodes.items()) if {2, 3, 11} <= services]}


def uim_summary(raw):
    """Keep only primary application state and personalization enum values."""
    from sim_prepare import parse_status
    result = {'card_present': None, 'application_state': 'unknown',
              'personalization': 'unknown', 'feature': None}
    try:
        # Older parser accepts a quoted state but not the optional feature
        # suffix. Strip only that suffix for the existing structural parser.
        cleaned = re.sub(r"(?m)^(\s*Personalization state:\s*'[^'\n]+')\s+\(feature: [a-z0-9-]+\)\s*$", r'\1', raw)
        primary, cards = parse_status(cleaned)
        states = [c.get('state') for c in cards.values()]
        result['card_present'] = True if 'present' in states else False if states and all(v == 'absent' for v in states) else None
        if not isinstance(primary, tuple):
            return result
        app = cards.get(primary[0], {}).get('apps', {}).get(primary[1], {})
        if app.get('state') in STATES:
            result['application_state'] = app['state']
        if app.get('personalization') in PERSONALIZATION:
            result['personalization'] = app['personalization']
        slot = index = None
        for line in raw.splitlines():
            value = line.strip()
            m = re.fullmatch(r'Slot \[(\d{1,2})\]:', value)
            if m:
                slot, index = int(m[1]), None
            m = re.fullmatch(r'Application \[(\d{1,2})\]:', value)
            if m:
                index = int(m[1])
            if (slot, index) == primary:
                m = re.fullmatch(r"Personalization state:\s*'([a-z-]+)' \(feature: ([a-z0-9-]+)\)", value)
                if m and m[1] in PERSONALIZATION and m[2] in FEATURES:
                    result['feature'] = m[2]
        return result
    except Exception:
        return result


def personalization_config(raw):
    features = set()
    all_disabled = False
    for line in raw.splitlines():
        if re.fullmatch(r'\s*Personalization features(?: in slot 1)?: all disabled\s*', line):
            all_disabled = True
        m = re.fullmatch(r'\s*Personalization:\s*([a-z0-9-]+)\s*', line)
        if m and m[1] in FEATURES:
            features.add(m[1])
    return {'features_reported': sorted(features), 'all_disabled_reported': all_disabled}


def enum_field(raw, label, allowed):
    for line in raw.splitlines():
        m = re.fullmatch(r"\s*" + re.escape(label) + r":\s*'([a-z0-9-]+)'\s*", line)
        if m and m[1] in allowed:
            return m[1]
    return None


def rf_bands(raw):
    result = set()
    for line in raw.splitlines():
        m = re.fullmatch(r"\s*(?:Active Band Class|Active band class):\s*'([a-z0-9-]+)'\s*", line)
        if m and re.fullmatch(r'(?:eutran|wcdma|gsm|cdma|nr5g|td-scdma)-[a-z0-9-]{1,24}', m[1]):
            result.add(m[1])
    return sorted(result)


def signal(raw):
    result = {}
    radio = None
    for line in raw.splitlines():
        label = line.strip().removesuffix(':').lower()
        if label in RADIOS:
            radio = label
        m = re.fullmatch(r"\s*(RSSI|RSRP|RSRQ|SNR|ECIO):\s*'(-?\d{1,3}(?:\.\d{1,2})?) (?:dBm|dB)'\s*", line)
        if radio and m and -200 <= float(m[2]) <= 100:
            result.setdefault(radio, {})[m[1]] = float(m[2])
    return result


def qmi_report():
    from sim_prepare import endpoint, qmi
    try:
        device = endpoint()
    except Exception:
        return {'available': False, 'reason': 'board-bound WWAN QMI endpoint not ready'}
    result = {'available': True, 'communication_confirmed': False, 'transport': 'board-bound WWAN via qmi-proxy', 'queries': {}}
    # Explicit fixed read-only requests. No caller-defined arguments, scan,
    # credentials, resets, personalization writes or changes to registration.
    requests = (
        ('operating_mode', '--dms-get-operating-mode', lambda s: enum_field(s, 'Mode', POWER)),
        ('revision', '--dms-get-revision', lambda _s: 'responded'),
        ('card_status', '--uim-get-card-status', uim_summary),
        ('personalization_config', '--uim-get-configuration', personalization_config),
        ('serving_system', '--nas-get-serving-system', lambda s: enum_field(s, 'Registration state', REGISTRATION)),
        ('system_info', '--nas-get-system-info', lambda s: enum_field(s, 'SIM reject info', frozenset(('available', 'cs-invalid', 'ps-invalid', 'cs-ps-invalid')))),
        ('rf_bands', '--nas-get-rf-band-info', rf_bands),
        ('signal', '--nas-get-signal-info', signal),
    )
    for name, flag, parse in requests:
        try:
            raw = qmi(device, flag)
            result['queries'][name] = {'status': 'ok', 'value': parse(raw)}
            result['communication_confirmed'] = True
        except Exception:
            result['queries'][name] = {'status': 'unsupported-or-unavailable'}
    return result


def remoteprocs():
    result = {}
    for path in sorted(Path('/sys/class/remoteproc').glob('remoteproc*'))[:32]:
        name = read_text(path / 'name', 128).strip()
        role = {'4080000.remoteproc': 'modem', 'a204000.remoteproc': 'wcnss'}.get(name)
        if not role:
            continue
        state = read_text(path / 'state', 64).strip()
        recovery = read_text(path / 'recovery', 64).strip()
        result[role] = {'state': state if state in ('offline', 'running', 'crashed', 'suspended', 'attached', 'detached') else 'unknown',
                        'recovery': recovery if recovery in ('enabled', 'disabled') else 'unknown'}
    return result


def sysmon_status(root=Path('/sys/bus/rpmsg')):
    """Report only kernel driver presence and bounded channel bindings."""
    driver_dir = root / 'drivers' / 'qcom_sysmon'
    channels = []
    for path in sorted((root / 'devices').glob('*sys_mon*'))[:32]:
        match = re.fullmatch(r'(remoteproc\d+):smd-edge\.sys_mon\.-1\.-1', path.name)
        if not match:
            continue
        try:
            bound = (path / 'driver').resolve(strict=True) == driver_dir.resolve(strict=True)
        except OSError:
            bound = False
        channels.append({'processor': match.group(1), 'driver_bound': bound})
    return {'driver_registered': driver_dir.is_dir(), 'channels': channels}


def platform_status():
    channels = list(Path('/sys/bus/rpmsg/devices').glob('*'))[:256]
    ipcrtr = []
    for p in channels:
        if re.fullmatch(r'remoteproc\d+:smd-edge\.IPCRTR\.-1\.-1', p.name):
            try:
                driver = (p / 'driver').resolve(strict=True).name
                ipcrtr.append({'processor': p.name.split(':')[0], 'qrtr_driver_bound': 'qrtr' in driver})
            except OSError:
                ipcrtr.append({'processor': p.name.split(':')[0], 'qrtr_driver_bound': False})
    nv = Path('/run/diamond-firmware/files/wlan/prima/WCNSS_qcom_wlan_nv.bin')
    try:
        size = nv.stat().st_size
    except OSError:
        size = None
    log = read_text('/run/diagnostics/wifi-crash-kernel.log', 4 * 1024 * 1024) + read_text('/run/diagnostics/wifi-link-kernel.log', 4 * 1024 * 1024)
    mm = read_text('/run/diagnostics/ModemManager.log', 4 * 1024 * 1024)
    reasons = sorted(r for r in REJECTS if re.search(r"(?:reject cause: |reason ')" + re.escape(r) + r"(?:['\s]|$)", mm))
    rtc = read_text('/sys/class/rtc/rtc0/since_epoch', 32).strip()
    flags = read_text('/sys/class/net/wlan0/flags', 32).strip()
    try:
        up = bool(int(flags, 16) & 1)
    except ValueError:
        up = None
    return {'kernel': kernel_config(), 'remoteproc': remoteprocs(), 'ipcrtr_bindings': ipcrtr,
            'sysmon': sysmon_status(),
            'wwan_qmi_ports': len(list(Path('/sys/class/wwan').glob('wwan*qmi*'))),
            'wwan_network_interfaces': len(list(Path('/sys/class/net').glob('wwan*'))),
            'wifi': {'nv_bytes': size, 'nv_expected_size': size == 29816,
                     'wlan0_up': up, 'watchdog_starvation_observed': 'Watchdog detects task starvation' in log,
                     'hal_nv_timeout_observed': 'No SMD response to req 55' in log,
                     'control_nv_ack_observed': 'Diamond WCNSS CTRL NV ack=1' in log},
            'clock': {'system_utc_valid': 1577836800 <= time.time() < 3976214400,
                      'rtc_counter': int(rtc) if re.fullmatch(r'\d{1,10}', rtc) else None,
                      'anchor_present': Path('/run/diamond-data/system/clock-anchor').is_file()},
            'network_rejects_observed_in_this_boot_log': reasons}


def modemmanager_report():
    from device_api import BusTransport, MODEM, bounded_integer
    try:
        import dbus
        bus = dbus.SystemBus(private=True)
        try:
            objects = BusTransport(bus).objects(timeout=3)
            if len(objects) > 512:
                return {'available': False, 'reason': 'inventory-too-large'}
            modems = [v for v in objects.values() if MODEM in v]
            if len(modems) != 1:
                return {'available': False, 'modem_count': len(modems)}
            obj = modems[0]
            modem = obj[MODEM]
            radio = obj.get(MODEM + '.Modem3gpp', {})
            return {'available': True, 'state': bounded_integer(modem.get('State'), -1, 11),
                    'lock': bounded_integer(modem.get('UnlockRequired'), 0, 32),
                    'registration': bounded_integer(radio.get('RegistrationState'), 0, 11),
                    'packet_service': bounded_integer(radio.get('PacketServiceState'), 0, 3),
                    'access_technologies': bounded_integer(modem.get('AccessTechnologies'), 0, 0xffffffff),
                    'simple_interface': MODEM + '.Simple' in obj,
                    'voice_interface': MODEM + '.Voice' in obj,
                    'sms_interface': MODEM + '.Messaging' in obj}
        finally:
            bus.close()
    except Exception:
        return {'available': False, 'reason': 'manager-unavailable'}


def main():
    if os.geteuid() != 0:
        return 2
    report = platform_status()
    report['qrtr'] = qrtr_inventory(command(['/usr/bin/qrtr-lookup']))
    report['modemmanager'] = modemmanager_report()
    report['qmi'] = qmi_report()
    print(json.dumps(report, sort_keys=True, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
