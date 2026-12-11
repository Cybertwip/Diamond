# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
import gzip
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'applications'))
import modem_diagnostics as md
import device_api as api
import services


class DiagnosticTests(unittest.TestCase):
    def test_qrtr_discovery_keeps_ambiguity(self):
        raw = ' Service Version Instance Node Port\n 2 1 0 7 10 dms\n 3 1 0 7 11 nas\n 11 1 0 7 12 uim\n 2 1 0 9 20 dms\n'
        self.assertEqual(md.qrtr_inventory(raw)['candidates'], [{'node': 7, 'services': [2, 3, 11]}])
        self.assertEqual(len(md.qrtr_inventory(raw + ' 3 1 0 9 21 nas\n 11 1 0 9 22 uim\n')['candidates']), 2)
        self.assertFalse(md.qrtr_inventory(None)['available'])

    def test_card_feature_and_redaction(self):
        raw = """Primary GW: slot '1', application '1'
Slot [1]:
    Card state: 'present'
    Application [1]:
        Application type: 'usim (2)'
        Application state: 'check-personalization-state'
        Personalization state: 'code-required' (feature: gw-network)
        UPIN replaces PIN1: 'no'
        PIN1 state: 'disabled'
        Application ID:
            A0:00:00:00:87:10:02
        IMSI: '123456789012345'
"""
        result = md.uim_summary(raw)
        self.assertEqual(result, {'card_present': True, 'application_state': 'check-personalization-state', 'personalization': 'code-required', 'feature': 'gw-network'})
        self.assertNotIn('123456789012345', json.dumps(result))
        self.assertNotIn('A0:', json.dumps(result))
        self.assertEqual(md.uim_summary(raw.replace('gw-network', 'private-unknown'))['feature'], None)

    def test_fixed_qmi_operations_and_unsupported(self):
        import sim_prepare
        attempted = []
        def response(dev, flag):
            attempted.append(flag)
            if flag == '--dms-get-operating-mode':
                return "Mode: 'online'"
            if flag == '--dms-get-revision':
                return 'private identity 123456789012345'
            raise RuntimeError('private modem response')
        with patch.object(sim_prepare, 'endpoint', return_value='/dev/test'), patch.object(sim_prepare, 'qmi', side_effect=response):
            result = md.qmi_report()
        self.assertEqual(len(attempted), 8)
        self.assertTrue(result['communication_confirmed'])
        self.assertEqual(result['queries']['card_status']['status'], 'unsupported-or-unavailable')
        self.assertNotIn('private', json.dumps(result))
        self.assertEqual(result['queries']['operating_mode']['value'], 'online')

    def test_config_and_signal_filters(self):
        with tempfile.TemporaryDirectory() as temp:
            p = Path(temp) / 'config.gz'
            with gzip.open(p, 'wt') as f:
                f.write('CONFIG_QRTR=y\n# CONFIG_RMNET is not set\nCONFIG_SECRET="private"\n')
            result = md.kernel_config(p)
        self.assertEqual(result['options']['QRTR'], 'y')
        self.assertEqual(result['options']['RMNET'], 'n')
        self.assertNotIn('SECRET', repr(result))
        self.assertEqual(md.signal("WCDMA:\n RSSI: '-84 dBm'\n ECIO: '-13.5 dBm'\n IMSI: '123456789012345'"), {'wcdma': {'RSSI': -84.0, 'ECIO': -13.5}})

    def test_registration_reject_overrides_stale_registered_state(self):
        class Bus:
            def __init__(self):
                self.actions = []
                self.props = {'State': 8, 'UnlockRequired': 3, 'Sim': api.MP + '/SIM/0'}
                self.radio = {'RegistrationState': 3}
            def call(self, owner, path, interface, method, *args, **kw):
                if method == 'GetNameOwner':
                    return ':1.9'
                if method == 'GetManagedObjects':
                    return {api.MP + '/Modem/0': {api.MODEM: self.props, api.MODEM + '.Modem3gpp': self.radio}}
                self.actions.append(method)
                raise AssertionError('unexpected action')
        bus = Bus()
        policy = services.ModemRegistration()
        self.assertEqual(policy.step(bus, 0, {'sim_card_present': True, 'sim_application_state': 'ready'})['state'], 'registration-denied')
        bus.radio['RegistrationState'] = 2
        bus.props['State'] = 3
        for sample in ('illegal', 'check-personalization-state', 'pin1-blocked'):
            with self.subTest(sample=sample):
                result = policy.step(bus, 1, {'sim_card_present': True, 'sim_application_state': sample})
                self.assertFalse(result['normal_enable_allowed'])
        self.assertEqual(bus.actions, [])

    def test_sim_status_does_not_infer_lock(self):
        self.assertEqual(api.sim_status_label({'sim_card_present': True, 'sim_application_state': 'illegal'}, 3), 'SIM rejected by modem/network')
        self.assertEqual(api.sim_status_label({'sim_card_present': True, 'sim_application_state': 'check-personalization-state'}, 3), 'Carrier personalization check required')
        self.assertEqual(api.sim_status_label({'sim_card_present': False}, 2), 'SIM absent')


if __name__ == '__main__':
    unittest.main()
