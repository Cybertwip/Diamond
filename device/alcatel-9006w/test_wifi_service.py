"""Native Wi-Fi broker tests. No real radio, bus, or network operations."""
from copy import deepcopy
from pathlib import Path
import sys
import threading
import time
import unittest

sys.path.insert(0, str(Path(__file__).parent / "applications"))
from device_api import DeviceError
from wifi_service import ServiceRouter, WifiBackend


class FakeWiFi:
    def __init__(self):
        self.calls = []
        self.fail = None
        self.on_action = None
        self.restored = False

    def dispatch(self, method, args):
        self.calls.append((method, deepcopy(args)))
        if self.on_action:
            self.on_action()
        if self.fail:
            raise self.fail

    def restore_network(self):
        self.restored = True
        return True

    def network_status(self):
        return {"available": True, "state": "disconnected", "scanning": False,
                "networks": [{"ssid": "Test radio", "ssid_hex": "5465737420726164696f",
                              "security": "wpa-psk", "signal_dbm": -64}],
                "addresses": [], "interface": "wlan0"}


class WifiServiceTests(unittest.TestCase):
    def setUp(self):
        self.api = FakeWiFi()
        self.backend = WifiBackend(lambda: self.api)
        self.addCleanup(self.backend.stop.set)

    def execute_one(self):
        job = self.backend.jobs.get_nowait()
        self.backend.execute(self.api, *job)
        self.backend.jobs.task_done()
        return self.backend.dispatch("wifi.operation", {"request_id": job[0]})

    def test_snapshot_is_cached_and_caller_cannot_modify_shared_state(self):
        def unavailable():
            raise AssertionError("Snapshots must not open the radio")
        self.backend.api_factory = unavailable
        first = self.backend.dispatch("wifi.snapshot", {})
        self.assertFalse(first["available"])
        first["networks"].append({"ssid": "Changed"})
        self.assertEqual(self.backend.snapshot()["networks"], [])

    def test_connect_is_queued_validated_and_deduplicated(self):
        args = {"action": "connect", "request_id": "connect01", "ssid_hex": "54657374",
                "security": "wpa-psk", "password": "valid-passphrase"}
        self.assertTrue(self.backend.dispatch("wifi.action", args)["accepted"])
        self.assertEqual(self.api.calls, [])
        self.backend.dispatch("wifi.action", deepcopy(args))
        self.assertEqual(self.backend.jobs.qsize(), 1)
        with self.assertRaises(DeviceError):
            self.backend.dispatch("wifi.action", dict(args, password="another-passphrase"))
        self.assertEqual(self.execute_one()["state"], "succeeded")
        self.backend.dispatch("wifi.action", args)
        self.assertTrue(self.backend.jobs.empty())
        self.assertEqual(self.api.calls, [("wifi.connect", {
            "ssid_hex": "54657374", "security": "wpa-psk", "password": "valid-passphrase"})])
        private = str(self.backend.snapshot())
        self.assertNotIn("valid-passphrase", private)
        self.assertNotIn("54657374", private)

    def test_invalid_password_never_enters_queue(self):
        with self.assertRaises(DeviceError):
            self.backend.dispatch("wifi.action", {"action": "connect", "request_id": "connect02",
                "ssid_hex": "54657374", "security": "wpa-psk", "password": "short"})
        self.assertTrue(self.backend.jobs.empty())
        self.assertEqual(self.backend.snapshot()["operations"], [])

    def test_raw_supplicant_error_is_never_published(self):
        self.api.fail = RuntimeError("Secret-SSID password=do-not-publish")
        self.backend.dispatch("wifi.action", {"action": "scan", "request_id": "scan0001"})
        operation = self.execute_one()
        self.assertEqual(operation["state"], "failed")
        self.assertNotIn("Secret", str(self.backend.snapshot()))
        self.assertNotIn("do-not-publish", str(self.backend.snapshot()))

    def test_queue_is_bounded_and_legacy_actions_use_same_worker(self):
        for _ in range(4):
            result = self.backend.dispatch("wifi.scan", {})
            self.assertTrue(result["accepted"])
        with self.assertRaises(DeviceError):
            self.backend.dispatch("wifi.action", {"action": "scan", "request_id": "scanfull1"})
        self.assertEqual(self.api.calls, [])
        for _ in range(4):
            self.execute_one()
        self.assertEqual(len(self.api.calls), 4)

    def test_slow_connect_does_not_block_status_poll_or_snapshot(self):
        entered, release = threading.Event(), threading.Event()
        def slow():
            entered.set()
            release.wait(2)
        self.api.on_action = slow
        self.backend.dispatch("wifi.action", {"action": "disconnect", "request_id": "slow0001"})
        action = threading.Thread(target=self.backend.action_loop)
        poll = threading.Thread(target=self.backend.poll_loop)
        action.start()
        self.addCleanup(release.set)
        self.assertTrue(entered.wait(1))
        poll.start()
        deadline = time.monotonic() + 1
        while not self.backend.snapshot()["available"] and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(self.backend.snapshot()["available"])
        self.assertEqual(self.backend.snapshot()["operations"][0]["state"], "running")
        release.set()
        self.backend.stop.set()
        self.backend.wake.set()
        action.join(2)
        poll.join(2)
        self.assertFalse(action.is_alive())
        self.assertFalse(poll.is_alive())

    def test_router_preserves_each_protocol_owner(self):
        class Notifications:
            def dispatch(self, method, args):
                return {"seen": method, "args": args}
        router = ServiceRouter(Notifications(), self.backend)
        self.assertEqual(router.dispatch("notifications.mode", {"mode": "none"}),
                         {"seen": "notifications.mode", "args": {"mode": "none"}})
        self.assertFalse(router.dispatch("wifi.snapshot", {})["available"])


if __name__ == "__main__":
    unittest.main()
