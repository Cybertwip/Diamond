# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
import sys
from pathlib import Path
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'applications'))
import sim_prepare as s

# Synthetic selector, never a real SIM identity.
AID = 'A0:00:00:00:87:10:02:00:00:00:00:00:00:00:00:01'
MISSING = """[/dev/wwan0qmi0] Successfully got card status
Provisioning applications:
 Primary GW: session doesn't exist
 Primary 1X: session doesn't exist
 Secondary GW: session doesn't exist
 Secondary 1X: session doesn't exist
Slot [1]:
 Card state: 'present'
 UPIN state: 'not-initialized'
 Application [1]:
  Application type: 'usim (2)'
  Application state: 'detected'
  Application ID:
   """ + AID + """
  Personalization state: 'ready'
  UPIN replaces PIN1: 'no'
  PIN1 state: 'disabled'
  PIN2 state: 'enabled-not-verified'
Slot [2]:
 Card state: 'absent'
"""
SELECTED = MISSING.replace("Primary GW: session doesn't exist", "Primary GW: slot '1', application '1'").replace("Application state: 'detected'", "Application state: 'ready'")

class Prepare(unittest.TestCase):
    def test_missing_session_selected_and_confirmed(self):
        request = Mock(side_effect=[MISSING, MISSING, 'success', SELECTED])
        r = s.prepare('/dev/wwan0qmi0', 'prepare', request)
        self.assertEqual(r['state'], 'selection-confirmed')
        self.assertEqual(r['primary_application_state'], 'ready')
        self.assertEqual(request.call_count, 4)
        self.assertIn('activate=yes,slot=1,aid=', request.call_args_list[2].args[1])
        self.assertNotIn(AID, str(r))

    def test_existing_session_not_deactivated(self):
        req = Mock(return_value=SELECTED)
        self.assertEqual(s.prepare('fixture', 'prepare', req)['state'], 'existing-session-preserved')
        req.assert_called_once_with('fixture', '--uim-get-card-status')

    def test_all_known_application_states_reported_without_mutation(self):
        for state in s.APPLICATION_STATES:
            with self.subTest(state=state):
                request = Mock(return_value=SELECTED.replace("Application state: 'ready'", f"Application state: '{state}'"))
                result = s.prepare('fixture', 'status', request)
                self.assertEqual(result['primary_application_state'], state)
                self.assertEqual(result['selection_status'], 'existing-session-preserved')
                request.assert_called_once_with('fixture', '--uim-get-card-status')

    def test_report_includes_security_states_without_identifiers(self):
        result = s.prepare('fixture', 'status', Mock(return_value=SELECTED))
        self.assertEqual(result['primary_slot'], 1)
        self.assertEqual(result['primary_application'], 1)
        self.assertEqual(result['primary_card_state'], 'present')
        self.assertEqual(result['primary_application_type'], 'usim (2)')
        self.assertEqual(result['primary_personalization_state'], 'ready')
        self.assertEqual(result['primary_pin1_state'], 'disabled')
        self.assertEqual(result['primary_pin2_state'], 'enabled-not-verified')
        self.assertEqual(result['primary_upin_replaces_pin1'], 'no')
        self.assertNotIn(AID, str(result))

    def test_unrecognized_fields_never_expose_raw_values(self):
        text = SELECTED.replace("Application state: 'ready'", "Application state: 'private-firmware-value'").replace("PIN1 state: 'disabled'", "PIN1 state: 'private-pin-value'").replace("Personalization state: 'ready'", "Personalization state: 'private-personalization-value'")
        result = s.prepare('fixture', 'status', Mock(return_value=text))
        self.assertEqual(result['primary_application_state'], 'unrecognized')
        self.assertEqual(result['primary_pin1_state'], 'unrecognized')
        self.assertEqual(result['primary_personalization_state'], 'unrecognized')
        self.assertNotIn('private-', str(result))

    def test_selected_missing_application_distinguished(self):
        result = s.prepare('fixture', 'status', Mock(return_value=SELECTED.replace("slot '1', application '1'", "slot '1', application '2'")))
        self.assertEqual(result['primary_application_state'], 'not-reported')
        self.assertEqual(result['primary_pin1_state'], 'not-reported')
        self.assertEqual(result['selection_status'], 'existing-session-preserved')

    def test_status_never_selects(self):
        req = Mock(return_value=MISSING)
        self.assertEqual(s.prepare('fixture', 'status', req)['selection_status'], 'candidate')
        req.assert_called_once()

    def test_recheck_existing_session(self):
        req = Mock(side_effect=[MISSING, SELECTED])
        self.assertEqual(s.prepare('fixture', 'prepare', req)['state'], 'card-or-session-changed')
        self.assertEqual(req.call_count, 2)

    def test_refuse_if_mm_appears(self):
        req = Mock(return_value=MISSING)
        self.assertEqual(s.prepare('fixture', 'prepare', req, manager_check=lambda: True)['state'], 'modemmanager-present-or-bus-unavailable')
        self.assertEqual(req.call_count, 2)

    def test_no_retry_after_uncertain_request(self):
        req = Mock(side_effect=[MISSING, MISSING, s.Unavailable('timeout')])
        self.assertEqual(s.prepare('fixture', 'prepare', req)['state'], 'selection-failed-or-unconfirmed')
        self.assertEqual(req.call_count, 3)

    def test_ack_without_readback(self):
        req = Mock(side_effect=[MISSING, MISSING, 'success', s.Unavailable('timeout')])
        self.assertEqual(s.prepare('fixture', 'prepare', req)['state'], 'selection-acknowledged-unverified')
        self.assertEqual(req.call_count, 4)

    def test_locked_or_unrecognized_sim_never_changed(self):
        for field, replacement in [("PIN1 state: 'disabled'", "PIN1 state: 'enabled-not-verified'"),
                                  ("Application state: 'detected'", "Application state: 'blocked'"),
                                  ("UPIN replaces PIN1: 'no'", "UPIN replaces PIN1: 'yes'"),
                                  ("Personalization state: 'ready'", "Personalization state: 'code-required'"),
                                  (AID, 'invalid'), ("Application type: 'usim (2)'", "Application type: 'sim (1)'")]:
            with self.subTest(field=field):
                req = Mock(return_value=MISSING.replace(field, replacement))
                self.assertEqual(s.prepare('fixture', 'prepare', req)['state'], 'application-not-eligible')
                req.assert_called_once()

    def test_two_cards_not_selected(self):
        req = Mock(return_value=MISSING.replace("Card state: 'absent'", "Card state: 'present'"))
        self.assertEqual(s.prepare('fixture', 'prepare', req)['state'], 'no-unique-present-card')
        req.assert_called_once()

    def test_ambiguous_application_not_selected(self):
        req = Mock(return_value=MISSING.replace('Slot [2]:', " Application [2]:\n  Application type: 'sim (1)'\nSlot [2]:"))
        self.assertEqual(s.prepare('fixture', 'prepare', req)['state'], 'no-unique-subscriber-application')
        req.assert_called_once()

    def test_malformed_headers_fail_closed(self):
        for text in ('', MISSING.replace('Slot [1]:', 'Card [0]:'), MISSING.replace('Primary GW:', 'Unrecognized:'), MISSING + "\nPrimary GW: session doesn't exist\n"):
            with self.subTest(text=text[:20]), self.assertRaises(s.Unavailable):
                s.parse_status(text)

if __name__ == '__main__':
    unittest.main()
