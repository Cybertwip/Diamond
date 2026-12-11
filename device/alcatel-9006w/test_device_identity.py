#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Read-only equipment identity tests; synthetic values, no modem or real bus."""
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parent / "applications"))
from device_api import DeviceAPI, DeviceError, MODEM, MP
from wifi_service import ServiceRouter

EXAMPLE = "123456789012345"  # Synthetic format fixture, never queried from hardware.


class DeviceIdentityTests(unittest.TestCase):
    def setUp(self):
        self.transport = Mock()
        self.radio = {"Imei": EXAMPLE, "RegistrationState": 3}
        self.modem = {MODEM: {"State": 3, "Sim": "/", "EquipmentIdentifier": "not-an-imei"},
                      MODEM + ".Modem3gpp": self.radio}
        self.transport.objects.return_value = {MP + "/Modem/0": self.modem}
        self.api = DeviceAPI(self.transport)

    def test_imei_without_registration_or_sim(self):
        self.assertEqual(self.api.device_identity(), {"imei": EXAMPLE})
        self.transport.objects.assert_called_once_with(timeout=1)
        self.transport.call.assert_not_called()
        self.transport.props.assert_not_called()

    def test_invalid_values_not_exported(self):
        for value in (None, "", "000000000000000", "12345678901234", "1234567890123456",
                      123456789012345, "A" * 15, "１" * 15, EXAMPLE + "\n"):
            with self.subTest(value=value):
                self.radio["Imei"] = value
                self.assertEqual(self.api.device_identity(), {"imei": None})

    def test_absent_and_ambiguous_modems(self):
        for inventory in ({}, {MP + "/Modem/0": self.modem, MP + "/Modem/1": self.modem}, None,
                          {str(i): {} for i in range(513)}):
            self.transport.objects.return_value = inventory
            self.assertEqual(self.api.device_identity(), {"imei": None})

    def test_no_substitution_with_equipment_or_sim_identifiers(self):
        self.radio.pop("Imei")
        self.modem[MODEM]["EquipmentIdentifier"] = EXAMPLE
        self.modem[MODEM]["DeviceIdentifier"] = EXAMPLE
        self.assertEqual(self.api.device_identity(), {"imei": None})
        self.modem.pop(MODEM + ".Modem3gpp")
        self.assertEqual(self.api.device_identity(), {"imei": None})

    def test_read_error_and_fresh_inventory(self):
        self.assertEqual(self.api.device_identity(), {"imei": EXAMPLE})
        self.transport.objects.side_effect = RuntimeError("private modem error " + EXAMPLE)
        self.assertEqual(self.api.device_identity(), {"imei": None})

    def test_public_radio_snapshot_omits_identity(self):
        self.transport.props.side_effect = RuntimeError("no wifi")
        self.assertNotIn(EXAMPLE, repr(self.api.radio_status()))
        self.assertNotIn("imei", self.api.radio_status())

    def test_private_router_exact_operation_and_cleanup(self):
        factory = Mock(return_value=self.api)
        router = ServiceRouter(Mock(), Mock(), identity_api_factory=factory)
        self.assertEqual(router.dispatch("device.identity", {}), {"imei": EXAMPLE})
        self.transport.bus.close.assert_called_once_with()
        for bad in (None, [], {"imei": EXAMPLE}, {"modem": 0}):
            with self.assertRaises(DeviceError):
                router.dispatch("device.identity", bad)
        factory.assert_called_once_with()
        factory.side_effect = RuntimeError("private startup error " + EXAMPLE)
        self.assertEqual(router.dispatch("device.identity", {}), {"imei": None})

    def test_router_without_supported_identity_service(self):
        router = ServiceRouter(Mock(), Mock())
        self.assertEqual(router.dispatch("device.identity", {}), {"imei": None})


if __name__ == "__main__":
    unittest.main()
