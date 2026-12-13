#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Protocol boundary tests. No hardware, cellular request or real bus is used."""
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch, Mock

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("pixi7_device_api", HERE / "applications/device_api.py")
api = importlib.util.module_from_spec(spec)
spec.loader.exec_module(api)
service_spec = importlib.util.spec_from_file_location("pixi7_service_broker", HERE / "applications/services.py")
services = importlib.util.module_from_spec(service_spec)
with patch.dict(sys.modules, {"device_api": api}):
    service_spec.loader.exec_module(services)


class FakeBus:
    def __init__(self):
        self.calls = []
        self.reads = []
        self.wifi_properties = {"State":"disconnected","BSSs":[],"Ifname":"wlan0","CurrentBSS":"/"}
        self.signal_poll = {"rssi": -65}
        self.managed = {api.MP+"/Modem/0": {
            api.MODEM:{"State":8,"UnlockRequired":1,"SignalQuality":(55,True),"Sim":api.MP+"/SIM/0"},
            api.MODEM+".Modem3gpp":{"OperatorName":"Test carrier"},
            api.MODEM+".Voice":{"Calls":[api.MP+"/Call/2"]},
            api.MODEM+".Messaging":{"Messages":[api.MP+"/SMS/3"]}}}
    def objects(self, *, timeout=12):
        self.reads.append(("objects", timeout))
        return self.managed
    def dictionary(self,v): return v
    def byte_array(self,v): return v
    def object_path(self,v): return v
    def props(self,s,p,i, *, timeout=12):
        self.reads.append((i, timeout))
        if i==api.WPA:return {"Interfaces":[api.WP+"/Interfaces/0"]}
        if i==api.WI:return self.wifi_properties
        if i==api.MM+".Call":return {"State":4,"Number":"12345","Direction":2}
        if i==api.MM+".Sms":return {"State":3,"Number":"12345","Text":"actual stored message","Timestamp":"2026-12-09"}
        return {}
    def call(self,s,p,i,m,*args,**kwargs):
        self.calls.append((s,p,i,m,args))
        if m=="SignalPoll":
            self.reads.append((m, kwargs.get("timeout", 12)))
            return self.signal_poll
        if m=="CreateCall":return api.MP+"/Call/4"
        if m=="Create":return api.MP+"/SMS/4"
        if m=="AddNetwork":return api.WP+"/Interfaces/0/Networks/1"
        return None


class DeviceServicesTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.bus = FakeBus()
        self.api = api.DeviceAPI(self.bus,state=self.root/"state",sys=self.root/"sys",run=self.root/"run",proc=self.root/"proc")
    def test_transport_targets_current_unique_owner_without_service_activation(self):
        seen = []
        proxy = SimpleNamespace(get_dbus_method=lambda method, interface:
                                lambda *args, **kwargs: seen.append((method, interface, args)) or {})
        bus = SimpleNamespace(get_name_owner=lambda service: ":1.77",
                              get_object=lambda destination, path, **kwargs:
                              seen.append((destination, path)) or proxy)
        transport = object.__new__(api.BusTransport)
        transport.bus = bus
        transport.props(api.MM, api.MP, api.MODEM)
        self.assertEqual(seen[0], (":1.77", api.MP))
        self.assertEqual(seen[1][0], "GetAll")
        self.assertNotIn("StartServiceByName", repr(seen))

    def test_absent_radio_name_is_reported_without_creating_activating_proxy(self):
        seen = []
        def absent(_service):
            raise RuntimeError("No owner")
        transport = object.__new__(api.BusTransport)
        transport.bus = SimpleNamespace(get_name_owner=absent,
                                        get_object=lambda *args, **kwargs: seen.append(args))
        for service in (api.MM, api.WPA):
            with self.assertRaisesRegex(api.DeviceError, "service is not running"):
                transport.props(service, "/", service)
        self.assertEqual(seen, [])
    def test_phone_actions_use_modem_manager_objects(self):
        reply = self.api.dispatch("phone.dial", {"number":"+15551234567"})
        self.assertEqual(reply["path"],api.MP+"/Call/4")
        self.assertEqual([c[3] for c in self.bus.calls],["CreateCall","Start"])
        self.assertEqual(self.bus.calls[0][4],({"number":"+15551234567"},))
    def test_ussd_dial_uses_network_service_not_voice(self):
        modem = self.bus.managed[api.MP+"/Modem/0"]
        modem[api.USSD] = {"State": 1}
        original = self.bus.call
        def call(s,p,i,m,*args,**kwargs):
            original(s,p,i,m,*args,**kwargs)
            return "Network reply" if m == "Initiate" else None
        with patch.object(self.bus,"call",side_effect=call):
            result=self.api.dispatch("phone.dial",{"number":"*#99#"})
        self.assertEqual(result["kind"],"ussd")
        self.assertEqual(result["reply"],"Network reply")
        self.assertEqual(self.bus.calls,[(api.MM,api.MP+"/Modem/0",api.USSD,"Initiate",("*#99#",))])

    def test_ussd_reply_cancel_and_no_automatic_replay(self):
        modem=self.bus.managed[api.MP+"/Modem/0"]
        modem[api.USSD]={"State":3,"NetworkRequest":"Choose an option"}
        result=self.api.phone_status()
        self.assertEqual(result["ussd_prompt"],"Choose an option")
        self.assertEqual(result["ussd_state"],3)
        self.api.dispatch("phone.ussd.respond",{"response":"1"})
        self.api.dispatch("phone.ussd.cancel",{})
        self.assertEqual([c[3] for c in self.bus.calls],["Respond","Cancel"])
        modem[api.USSD]["State"]=1
        with patch.object(self.bus,"call",side_effect=TimeoutError("private reply")) as call:
            with self.assertRaisesRegex(api.DeviceError,"not confirmed"):
                self.api.dial({"number":"*#99#"})
            call.assert_called_once()

    def test_ussd_never_falls_back_to_voice_or_sim_security_operations(self):
        with self.assertRaisesRegex(api.DeviceError,"not exposed USSD"):
            self.api.dial({"number":"*#99#"})
        self.bus.managed[api.MP+"/Modem/0"][api.USSD]={"State":1}
        for number in ("**04222233333333#","**0512345678#","*#06#","123#","*#"):
            with self.subTest(number=number), self.assertRaises(api.DeviceError):
                self.api.dial({"number":number})
        self.assertFalse(self.bus.calls)

    def test_own_numbers_and_sim_status_are_separate_from_network(self):
        modem=self.bus.managed[api.MP+"/Modem/0"]
        modem[api.MODEM].update({"OwnNumbers":["+15550102030","+15550102030","bad number"],"State":7,"SignalQuality":(52,True)})
        modem[api.MODEM+".Modem3gpp"]["RegistrationState"]=2
        result=self.api.phone_status()
        self.assertEqual(result["own_numbers"],["+15550102030"])
        self.assertTrue(result["sim_present"])
        self.assertIsNone(result["sim_card_present"])
        self.assertEqual(result["registration_label"],"Searching")
        self.assertFalse(result["registered"])
        self.assertEqual(result["signal_percent"],52)
        self.assertEqual(self.api.radio_status()["quality"],52)
        self.assertFalse(self.api.radio_status()["registered"])
        modem[api.MODEM]["OwnNumbers"]=[]
        self.assertEqual(self.api.phone_status()["own_numbers"],[])

    def test_physical_sim_monitor_overrides_stale_modem_object_only_when_fresh(self):
        path=self.root/"run/diagnostics/sim-presence.json"
        path.parent.mkdir(parents=True)
        self.bus.managed[api.MP+"/Modem/0"][api.MODEM]["OwnNumbers"]=["+15550102030"]
        with patch.object(api.time,"clock_gettime_ns",return_value=100000000000):
            for present,state in ((True,"ready"),(False,"unknown")):
                path.write_text(json.dumps({"card_present":present,"application_state":state,"updated_boottime_ms":100000}))
                result=self.api.phone_status()
                self.assertIs(result["sim_card_present"],present)
                self.assertIs(result["sim_present"],present)
                self.assertEqual(result["sim_application_state"],state)
                self.assertEqual(result["own_numbers"],["+15550102030"] if present else [])
            path.write_text(json.dumps({"card_present":False,"application_state":"ready","updated_boottime_ms":1}))
            self.assertIsNone(self.api.phone_status()["sim_card_present"])
            self.assertTrue(self.api.phone_status()["sim_present"])

    def test_read_only_sim_sample_is_private_and_preserves_unknown(self):
        fixture=SimpleNamespace(endpoint=Mock(return_value="/dev/fixture"),qmi=Mock(return_value="private QMI response"),
            parse_status=Mock(return_value=((1,1),{1:{"state":"present","apps":{1:{"state":"ready","aid":"private"}}}})))
        with patch.dict(sys.modules,{"sim_prepare":fixture}):
            self.assertEqual(services.sample_sim_presence(),{"card_present":True,"application_state":"ready"})
            fixture.qmi.assert_called_once_with("/dev/fixture","--uim-get-card-status")
            fixture.parse_status.return_value=("missing",{1:{"state":"absent","apps":{}}})
            self.assertEqual(services.sample_sim_presence(),{"card_present":False,"application_state":"unknown"})
            fixture.qmi.side_effect=TimeoutError()
            self.assertEqual(services.sample_sim_presence(),{"card_present":None,"application_state":"unknown"})

    def test_real_uim_parser_reports_card_and_application_from_qmicli_shape(self):
        spec=importlib.util.spec_from_file_location("sim_prepare", HERE/"applications/sim_prepare.py")
        helper=importlib.util.module_from_spec(spec);spec.loader.exec_module(helper)
        raw="""Primary GW:   slot '1', application '1'
Slot [1]:
        Card state: 'present'
        Application [1]:
                Application type:  'usim (2)'
                Application state: 'ready'
                Personalization state: 'ready'
                UPIN replaces PIN1: 'no'
                PIN1 state: 'disabled'
                PIN2 state: 'enabled-not-verified'
        Application [2]:
                Application type:  'isim (5)'
                Application state: 'detected'
                Personalization state: 'unknown'
"""
        with patch.dict(sys.modules,{"sim_prepare":helper}), patch.object(helper,"endpoint",return_value="fixture"), patch.object(helper,"qmi",return_value=raw):
            self.assertEqual(services.sample_sim_presence(),{"card_present":True,"application_state":"ready"})
        raw=raw.replace("Application state: 'ready'", "Application state: 'check-personalization-state'").replace("Personalization state: 'ready'", "Personalization state: 'code-required' (feature: gw-network)")
        with patch.dict(sys.modules,{"sim_prepare":helper}), patch.object(helper,"endpoint",return_value="fixture"), patch.object(helper,"qmi",return_value=raw):
            self.assertEqual(services.sample_sim_presence(),{"card_present":True,"application_state":"check-personalization-state"})

    def test_sms_calls_create_and_send_once(self):
        self.api.dispatch("phone.sms",{"number":"12345","text":"Hello"})
        self.assertEqual([c[3] for c in self.bus.calls],["Create","Send"])
    def test_status_has_actual_call_and_sms(self):
        status = self.api.phone_status()
        self.assertEqual(status["operator"],"Test carrier")
        self.assertEqual(status["messages"][0]["text"],"actual stored message")
        self.assertFalse(status["audio_route_ready"])
        self.assertEqual(status["calls"][0]["state"],"active")
    def test_missing_modem_is_reported_without_faking_registration(self):
        self.bus.managed={}
        status=self.api.status()["phone"]
        self.assertFalse(status["available"])
        self.assertIn("No modem",status["error"])
    def test_no_silent_multi_modem_selection(self):
        self.bus.managed[api.MP+"/Modem/1"]={api.MODEM:{}}
        with self.assertRaises(api.DeviceError):self.api.dial({"number":"12345"})
        self.assertFalse(self.bus.calls)
    def test_call_object_must_belong_to_selected_modem(self):
        with self.assertRaises(api.DeviceError):self.api.call_action("hangup",{"path":api.MP+"/Call/999"})
        self.assertFalse(self.bus.calls)
    def test_valid_answer_is_real_backend_operation(self):
        self.api.call_action("answer",{"path":api.MP+"/Call/2"})
        self.assertEqual(self.bus.calls[0][3],"Accept")
    def test_rejects_shell_like_numbers_before_dbus(self):
        for value in ["1;reboot","$(id)","",None,"9"*33,"1\n2"]:
            with self.assertRaises(api.DeviceError):self.api.dial({"number":value})
        self.assertFalse(self.bus.calls)
    def test_pin_only_when_pin_lock_requested(self):
        with self.assertRaises(api.DeviceError):self.api.unlock_sim({"pin":"1234"})
        self.assertFalse(self.bus.calls)
        self.bus.managed[api.MP+"/Modem/0"][api.MODEM]["UnlockRequired"]=2
        self.api.unlock_sim({"pin":"1234"})
        self.assertEqual(self.bus.calls[-1][3],"SendPin")
    def test_open_network_does_not_invent_password(self):
        c=api.wifi_config("74657374","open","")
        self.assertEqual(c,{"ssid":"74657374","key_mgmt":"NONE"})
    def test_wpa_passphrase_standard_known_vector(self):
        c=api.wifi_config(b"IEEE".hex(),"wpa-psk","password")
        self.assertEqual(c["psk"],"f42c6fc52df0ebef9ebb4b90b38a5f902e83fe1b135a70e23aed762e9710a12e")
    def test_bad_wifi_arguments_no_device_calls(self):
        for value in ["", "a", "zz", "ff"*33]:
            with self.assertRaises(api.DeviceError):self.api.connect({"ssid_hex":value,"security":"open"})
        with self.assertRaises(api.DeviceError):self.api.connect({"ssid_hex":"74","security":"enterprise","password":"password"})
        self.assertFalse(self.bus.calls)
    def test_wifi_network_saved_root_private_and_no_plain_password(self):
        self.api.connect({"ssid_hex":"74657374","security":"wpa-psk","password":"password"})
        saved=self.root/"state/wifi.json"
        self.assertEqual(saved.stat().st_mode&0o777,0o600)
        self.assertNotIn("password",saved.read_text())
        self.assertEqual([c[3] for c in self.bus.calls],["AddNetwork","SelectNetwork"])
    def test_wifi_derived_psk_is_a_raw_byte_array_not_a_quoted_passphrase(self):
        self.api.connect({"ssid_hex": b"IEEE".hex(), "security": "wpa-psk", "password": "password"})
        properties = self.bus.calls[0][4][0]
        self.assertIsInstance(properties["psk"], bytes)
        self.assertEqual(len(properties["psk"]), 32)
        self.assertEqual(properties["psk"].hex(), "f42c6fc52df0ebef9ebb4b90b38a5f902e83fe1b135a70e23aed762e9710a12e")
    def test_forget_disconnected_network_removes_credentials(self):
        self.api.connect({"ssid_hex": "74657374", "security": "open"})
        call = self.bus.call
        class NotConnected(Exception):
            def get_dbus_name(self): return api.WPA + ".NotConnected"
        def disconnected(s, p, i, m, *args, **kwargs):
            if m == "Disconnect": raise NotConnected()
            return call(s, p, i, m, *args, **kwargs)
        self.bus.call = disconnected
        self.assertEqual(self.api.forget(), {"forgotten": True})
        self.assertFalse((self.root / "state/wifi.json").exists())
        self.assertFalse(self.api._owned_networks)
    def test_forget_does_not_ignore_unrelated_bus_failure(self):
        self.api.connect({"ssid_hex": "74657374", "security": "open"})
        def failed(*args, **kwargs): raise RuntimeError("bus unavailable")
        self.bus.call = failed
        with self.assertRaises(RuntimeError): self.api.forget()
        self.assertTrue((self.root / "state/wifi.json").is_file())
    def test_read_only_battery_does_not_make_up_capacity(self):
        p=self.root/"sys/class/power_supply/pm8916-battery";p.mkdir(parents=True)
        (p/"type").write_text("Battery\n");(p/"voltage_now").write_text("3800000\n")
        result=self.api.battery()
        self.assertNotIn("capacity",result[0])
        self.assertEqual(result[0]["voltage_now"],"3800000")
    def test_unknown_methods_cannot_execute_commands(self):
        with self.assertRaises(api.DeviceError):self.api.dispatch("exec",{"command":"reboot"})
        self.assertFalse(self.bus.calls)

    def test_topbar_only_reports_recent_modem_measurements_and_registration(self):
        result = self.api.radio_status()
        self.assertEqual(result, {"available": True, "registered": True, "quality": 55,
                                  "recent": True, "wifi_connected": False, "wifi_dbm": None})
        self.assertEqual(self.bus.calls, [])
        self.assertEqual(self.bus.reads, [("objects", 1), (api.WPA, 1), (api.WI, 1)])
        self.assertNotIn("operator", result)
        self.assertNotIn("messages", result)
        for state in (0, 2, 3, 6, 7, 8, 9, 10, 11):
            self.bus.managed[api.MP+"/Modem/0"][api.MODEM]["State"] = state
            self.assertEqual(self.api.radio_status()["registered"], state in (8, 9, 10, 11))

    def test_cached_missing_or_invalid_signal_is_unknown_not_zero_bars(self):
        modem = self.bus.managed[api.MP+"/Modem/0"][api.MODEM]
        for value in (None, (55, False), (101, True), (-1, True), (True, True),
                      (55,), ("55", True), (55, "true"), (55.0, True)):
            with self.subTest(value=value):
                modem["SignalQuality"] = value
                result = self.api.radio_status()
                self.assertTrue(result["available"])
                self.assertIsNone(result["quality"])
                self.assertFalse(result["recent"])
        modem["SignalQuality"] = (0, True)
        self.assertEqual(self.api.radio_status()["quality"], 0, "measured zero is a valid reading")

    def test_wifi_uses_current_signal_poll_and_survives_absent_modem(self):
        self.bus.managed = {}
        self.bus.wifi_properties.update({"State": "completed", "CurrentBSS": api.WP+"/Interfaces/0/BSSs/4",
                                         "BSSs": [api.WP+"/Interfaces/0/BSSs/99"]})
        self.bus.signal_poll = {"rssi": -71}
        result = self.api.radio_status()
        self.assertFalse(result["available"])
        self.assertTrue(result["wifi_connected"])
        self.assertEqual(result["wifi_dbm"], -71)
        self.assertEqual([call[3] for call in self.bus.calls], ["SignalPoll"])
        self.assertEqual(self.bus.reads, [("objects", 1), (api.WPA, 1), (api.WI, 1), ("SignalPoll", 1)])

    def test_topbar_bus_failure_and_ambiguous_modems_do_not_invent_strength(self):
        self.bus.managed[api.MP+"/Modem/1"] = {api.MODEM:{"SignalQuality":(100,True)}}
        self.assertFalse(self.api.radio_status()["available"])
        self.bus.wifi_properties.update({"State": "completed", "CurrentBSS": api.WP+"/Interfaces/0/BSSs/4"})
        with patch.object(self.bus, "objects", side_effect=RuntimeError("modem not ready")):
            result = self.api.radio_status()
        self.assertFalse(result["available"])
        self.assertTrue(result["wifi_connected"])
        self.assertEqual(result["wifi_dbm"], -65)

    def test_disconnected_or_invalid_wifi_reading_is_never_taken_from_scan_cache(self):
        self.bus.wifi_properties["BSSs"] = [api.WP+"/Interfaces/0/BSSs/4"]
        self.assertFalse(self.api.radio_status()["wifi_connected"])
        self.assertFalse(self.bus.calls)
        self.bus.wifi_properties["State"] = "completed"
        self.assertFalse(self.api.radio_status()["wifi_connected"])
        self.bus.wifi_properties["CurrentBSS"] = api.WP+"/Interfaces/0/BSSs/4"
        for value in (None, -128, 1, True, "-60", -60.0):
            with self.subTest(value=value):
                self.bus.signal_poll = {"rssi": value}
                result = self.api.radio_status()
                self.assertTrue(result["wifi_connected"])
                self.assertIsNone(result["wifi_dbm"])
        with patch.object(self.bus, "call", side_effect=RuntimeError("SignalPoll unsupported")):
            result = self.api.radio_status()
        self.assertTrue(result["wifi_connected"])
        self.assertIsNone(result["wifi_dbm"])



class RegistrationTests(unittest.TestCase):
    def setUp(self):
        self.owner = ":1.77"
        self.path = api.MP + "/Modem/0"
        self.objects = {self.path: {api.MODEM: {"State": 3, "UnlockRequired": 1,
                          "Sim": api.MP + "/SIM/0"}, api.MODEM + ".Modem3gpp": {"RegistrationState": 0}}}
        self.calls = []
        self.policy = services.ModemRegistration()
        self.error = None

    def call(self, service, path, interface, method, *args, **kwargs):
        if method == "GetNameOwner":
            if self.owner is None:
                raise RuntimeError("no owner")
            return self.owner
        if method == "GetManagedObjects":
            self.assertEqual(service, self.owner)
            return self.objects
        self.calls.append((service, path, interface, method, args))
        if self.error:
            raise self.error

    @property
    def props(self):
        return self.objects[self.path][api.MODEM]

    def test_enable_once_on_unlocked_sim(self):
        self.assertEqual(self.policy.step(self, 0)["state"], "enable-requested")
        self.assertEqual(self.policy.step(self, 30)["state"], "enable-already-attempted")
        self.assertEqual(self.calls, [(self.owner, self.path, api.MODEM, "Enable", (True,))])

    def test_pin2_permits_normal_enable_but_never_unlocks_sim(self):
        self.props["UnlockRequired"] = 3  # MM_MODEM_LOCK_SIM_PIN2
        result = self.policy.step(self, 0)
        self.assertEqual(result["state"], "enable-requested")
        self.assertTrue(result["normal_enable_allowed"])
        self.assertEqual(result["unlock_required"], 3)
        self.assertEqual(self.calls, [(self.owner, self.path, api.MODEM, "Enable", (True,))])
        self.props["State"] = 7
        self.objects[self.path][api.MODEM + ".Modem3gpp"]["RegistrationState"] = 2
        self.assertEqual(self.policy.step(self, 90)["state"], "searching")
        self.assertEqual(len(self.calls), 1)

    def test_other_security_states_remain_blocked(self):
        for lock in (0, 2, 4, 5, 6, 8, 16, None, True, "3"):
            with self.subTest(lock=lock):
                self.props["UnlockRequired"] = lock
                result = self.policy.step(self, 0)
                self.assertEqual(result["state"], "sim-missing-or-locked")
                self.assertFalse(result["normal_enable_allowed"])
                self.assertFalse(self.calls)

    def test_sim_identity_diagnostic_contains_only_presence(self):
        self.props["State"] = 7
        path = self.props["Sim"]
        self.assertIsNone(self.policy.step(self, 0)["sim_identity_reported"])
        self.objects[path] = {api.MM + ".Sim": {"Imsi": ""}}
        self.assertIs(self.policy.step(self, 1)["sim_identity_reported"], False)
        self.objects[path][api.MM + ".Sim"]["Imsi"] = "123456789012345"
        result = self.policy.step(self, 2)
        self.assertIs(result["sim_identity_reported"], True)
        self.assertNotIn("123456789012345", repr(result))

    def test_registration_only_after_idle_window_and_uses_home_network(self):
        self.props["State"] = 6
        self.assertEqual(self.policy.step(self, 0)["state"], "waiting-for-registration")
        self.policy.step(self, 14)
        self.assertFalse(self.calls)
        self.assertEqual(self.policy.step(self, 15)["state"], "home-registration-requested")
        self.policy.step(self, 90)
        self.assertEqual(self.calls, [(self.owner, self.path, api.MODEM + ".Modem3gpp", "Register", ("",))])
        self.props["State"] = 8
        self.assertEqual(self.policy.step(self, 100)["state"], "registered")

    def test_locked_missing_sim_multiple_modems_or_no_bus_never_acts(self):
        self.props["UnlockRequired"] = 2
        self.policy.step(self, 0)
        self.props["UnlockRequired"] = 1
        self.props["Sim"] = "/"
        self.policy.step(self, 30)
        self.props["Sim"] = api.MP + "/SIM/0"
        self.objects[api.MP + "/Modem/1"] = self.objects[self.path]
        self.policy.step(self, 60)
        self.owner = None
        self.assertEqual(self.policy.step(self, 90)["state"], "waiting-for-modem-manager")
        self.assertFalse(self.calls)

    def test_searching_denied_registered_or_invalid_state_never_forces_registration(self):
        for state, registration in ((7, 2), (6, 3), (6, 4), (8, 1), (None, 0), (True, 0)):
            with self.subTest(state=state, registration=registration):
                self.props["State"] = state
                self.objects[self.path][api.MODEM + ".Modem3gpp"]["RegistrationState"] = registration
                self.policy.step(self, 0)
                self.policy.step(self, 90)
        self.assertFalse(self.calls)

    def test_ready_sim_gets_one_home_request_after_sustained_search(self):
        self.props["State"] = 7
        self.objects[self.path][api.MODEM + ".Modem3gpp"]["RegistrationState"] = 2
        ready = {"sim_card_present": True, "sim_application_state": "ready"}
        self.assertEqual(self.policy.step(self,0,ready)["state"],"searching")
        self.policy.step(self,59,ready)
        self.assertFalse(self.calls)
        self.assertEqual(self.policy.step(self,60,ready)["state"],"home-registration-requested")
        self.policy.step(self,150,ready)
        self.assertEqual([c[3] for c in self.calls],["Register"])

    def test_unready_sim_never_forces_home_registration(self):
        self.props["State"] = 6
        locked = {"sim_card_present":True,"sim_application_state":"check-personalization-state"}
        self.assertEqual(self.policy.step(self,0,locked)["state"],"waiting-for-sim-initialization")
        self.policy.step(self,90,locked)
        self.assertFalse(self.calls)

    def test_confirmed_physical_sim_change_resets_budget_once(self):
        ready={"sim_card_present":True,"sim_application_state":"ready"}
        absent={"sim_card_present":False,"sim_application_state":"unknown"}
        self.policy.step(self,0,ready)
        self.policy.step(self,30,ready)
        self.policy.step(self,60,absent)
        self.policy.step(self,90,ready)
        self.policy.step(self,120,ready)
        self.assertEqual([c[3] for c in self.calls],["Enable","Enable"])

    def test_changed_sim_identity_resets_budget_without_logging_it(self):
        sim=self.props["Sim"]
        self.objects[sim]={api.SIM:{"SimIdentifier":"12345678901234567890","Imsi":"123456789012345"}}
        result=self.policy.step(self,0)
        self.assertNotIn("123456789012345",repr(result))
        self.policy.step(self,30)
        self.objects[sim][api.SIM]["SimIdentifier"]="22345678901234567890"
        result=self.policy.step(self,60)
        self.assertNotIn("22345678901234567890",repr(result))
        self.assertEqual([c[3] for c in self.calls],["Enable","Enable"])

    def test_ambiguous_timeout_is_not_replayed(self):
        self.error = TimeoutError()
        self.assertEqual(self.policy.step(self, 0)["state"], "enable-failed-or-unconfirmed")
        self.policy.step(self, 90)
        self.assertEqual(len(self.calls), 1)

    def test_new_owned_daemon_gets_new_attempt_budget(self):
        self.policy.step(self, 0)
        self.owner = ":1.78"
        self.policy.step(self, 90)
        self.assertEqual([x[0] for x in self.calls], [":1.77", ":1.78"])

    def test_production_transport_pins_unique_owner_without_relookup(self):
        class Proxy:
            def __init__(self, test, destination, path):
                self.test, self.destination, self.path = test, destination, path
            def get_dbus_method(self, method, interface):
                def invoke(*args, **kwargs):
                    if method == "GetNameOwner":
                        self.test.assertEqual(self.destination, "org.freedesktop.DBus")
                        return self.test.owner
                    self.test.assertEqual(self.destination, self.test.owner)
                    if method == "GetManagedObjects":
                        self.test.assertEqual(self.path, api.MP)
                        return self.test.objects
                    self.test.calls.append((self.destination, self.path, interface, method, args))
                return invoke
        def lookup(service):
            self.fail("Unexpected extra owner lookup for " + service)
        transport = object.__new__(api.BusTransport)
        transport.bus = SimpleNamespace(get_name_owner=lookup,
            get_object=lambda destination, path, **kw: Proxy(self, destination, path))
        self.assertEqual(self.policy.step(transport, 0)["state"], "enable-requested")
        self.assertEqual(self.calls, [(self.owner, self.props["Sim"], api.PROPS, "GetAll", (api.SIM,)),
                                     (self.owner, self.path, api.MODEM, "Enable", (True,))])

    def test_owner_change_between_inventory_and_enable_blocks_mutation(self):
        original = self.call
        def call(service, path, interface, method, *args, **kw):
            result = original(service, path, interface, method, *args, **kw)
            if method == "GetManagedObjects":
                self.owner = ":1.78"
            return result
        with patch.object(self, "call", side_effect=call):
            result = self.policy.step(self, 0)
        self.assertEqual(result["state"], "modem-owner-changed")
        self.assertFalse(result["enable_attempted"])
        self.assertFalse(self.calls)
        self.assertEqual(self.policy.step(self, 1)["state"], "enable-requested")
        self.assertEqual(self.calls[0][0], ":1.78")

    def test_inventory_failure_exposes_stage_not_private_reply(self):
        original = self.call
        def call(service, path, interface, method, *args, **kw):
            if method == "GetManagedObjects":
                raise TimeoutError("private subscriber ID")
            return original(service, path, interface, method, *args, **kw)
        with patch.object(self, "call", side_effect=call):
            result = self.policy.step(self, 0)
        self.assertEqual(result["state"], "modem-inventory-unavailable")
        self.assertEqual(result["stage"], "read-inventory")
        self.assertEqual(result["error_class"], "TimeoutError")
        self.assertNotIn("private subscriber ID", repr(result))
        self.assertFalse(result["enable_attempted"])
        self.assertEqual(self.policy.step(self, 1)["state"], "enable-requested")

    def test_enable_error_remains_in_following_snapshots(self):
        self.error = TimeoutError("private data")
        result = self.policy.step(self, 0)
        self.assertEqual(result["state"], "enable-failed-or-unconfirmed")
        self.assertEqual(result["last_operation"]["stage"], "enable")
        self.assertEqual(result["last_operation"]["error_class"], "TimeoutError")
        result = self.policy.step(self, 3)
        self.assertEqual(result["state"], "enable-already-attempted")
        self.assertEqual(result["last_operation"]["result"], "failed-or-unconfirmed")
        self.assertNotIn("private data", repr(result))
        self.assertEqual(len(self.calls), 1)

    def test_malformed_inventory_does_not_enable(self):
        self.objects = {self.path: None}
        self.assertEqual(self.policy.step(self, 0)["state"], "invalid-modem-inventory")
        self.assertFalse(self.calls)

    def test_registration_snapshot_excludes_private_inventory(self):
        self.props["EquipmentIdentifier"] = "private-device-id"
        self.props["State"] = 8
        result = self.policy.step(self, 0)
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "modem-registration.json"
            services.write_registration_status(path, result)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertNotIn("private-device-id", path.read_text())
            self.assertNotIn(self.path, path.read_text())


class RadioSnapshotTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path = self.root / "diamond-radio-status"

    def test_initial_unknown_snapshot_is_small_readable_and_boottime_stamped(self):
        with patch.object(services.time, "clock_gettime_ns", return_value=123_456_000_000) as clock:
            services.write_radio_status(self.path, api.empty_radio_status())
        clock.assert_called_once_with(services.time.CLOCK_BOOTTIME)
        self.assertEqual(self.path.read_text(),
                         "version=1\navailable=0\nregistered=0\nquality=unknown\nrecent=0\n"
                         "wifi_connected=0\nwifi_dbm=unknown\nupdated_boottime_ms=123456\n")
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o644)
        self.assertLess(self.path.stat().st_size, 256)

    def test_snapshot_only_publishes_bounded_recent_measurements(self):
        values = {"available": True, "registered": True, "quality": 75, "recent": True,
                  "wifi_connected": True, "wifi_dbm": -60, "operator": "private carrier"}
        services.write_radio_status(self.path, values, boottime_ms=1)
        self.assertIn("quality=75\nrecent=1\n", self.path.read_text())
        self.assertNotIn("private", self.path.read_text())
        values.update({"quality": "100\nregistered=1", "wifi_dbm": "-60\noperator=private"})
        services.write_radio_status(self.path, values, boottime_ms=2)
        self.assertIn("quality=unknown\nrecent=0\n", self.path.read_text())
        self.assertIn("wifi_dbm=unknown\n", self.path.read_text())
        self.assertEqual(len(self.path.read_text().splitlines()), 8)
        values.update({"available": False, "quality": 90, "wifi_connected": False, "wifi_dbm": -60})
        services.write_radio_status(self.path, values, boottime_ms=3)
        self.assertIn("registered=0\nquality=unknown\nrecent=0\n", self.path.read_text())

    def test_failed_atomic_replace_preserves_whole_previous_snapshot_and_cleans_temp(self):
        services.write_radio_status(self.path, api.empty_radio_status(), boottime_ms=1)
        before = self.path.read_bytes()
        with patch.object(services.os, "replace", side_effect=OSError("injected rename failure")), self.assertRaises(OSError):
            services.write_radio_status(self.path, api.empty_radio_status(), boottime_ms=2)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(list(self.root.iterdir()), [self.path])

    def test_snapshot_replacement_does_not_follow_a_destination_symlink(self):
        unrelated = self.root / "unrelated"
        unrelated.write_text("unchanged")
        self.path.symlink_to(unrelated)
        services.write_radio_status(self.path, api.empty_radio_status(), boottime_ms=1)
        self.assertFalse(self.path.is_symlink())
        self.assertEqual(unrelated.read_text(), "unchanged")


if __name__ == "__main__":unittest.main()
