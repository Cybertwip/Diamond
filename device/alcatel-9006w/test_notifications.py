"""Alice/background-notification tests with local state and fake modem only."""
from copy import deepcopy
import errno
import json
import os
from pathlib import Path
import socket
import sqlite3
import struct
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent / "applications"))
import device_api as api
import notifications as notify
import services
from alice import Alice


class FakeBus:
    def __init__(self):
        self.calls = []
        self.owner = ":1.42"
        self.fail = None
        self.on_send = None
        self.managed = {
            api.MP + "/Modem/0": {
                api.MODEM: {"State": 8, "Sim": api.MP + "/SIM/0", "DeviceIdentifier": "test-device"},
                api.MODEM + ".Voice": {"Calls": [api.MP + "/Call/2"]},
                api.MODEM + ".Messaging": {"Messages": [api.MP + "/SMS/3"]}},
            api.MP + "/SIM/0": {api.MM + ".Sim": {"SimIdentifier": "private-test-sim"}},
            api.MP + "/Call/2": {api.MM + ".Call": {"State": 3, "Direction": 1, "Number": "+15551230001"}},
            api.MP + "/SMS/3": {api.MM + ".Sms": {
                "State": 3, "PduType": 1, "Number": "+15551230002", "Text": "Private test message",
                "Timestamp": "2026-12-09T16:30:00-07:00", "MessageReference": 1}}
        }
    def objects(self, **_kwargs):
        return deepcopy(self.managed)
    def props(self, service, path, interface, **_kwargs):
        return deepcopy(self.managed[path][interface])
    def dictionary(self, values):
        return values
    def call(self, service, path, interface, method, *args, **kwargs):
        if method == "GetNameOwner":
            return self.owner
        self.calls.append((service, path, interface, method, args))
        if self.fail == method:
            raise RuntimeError("Private test message +15551230002 " + method)
        if method == "Create":
            return api.MP + "/SMS/90"
        if method == "Send" and self.on_send:
            self.on_send()
        return None


class NotificationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.inbox = notify.Inbox(self.root / "state")
        self.addCleanup(lambda: self.inbox.close())
        self.bus = FakeBus()
        self.api = api.DeviceAPI(self.bus, state=self.root / "state")
        self.backend = notify.NotificationBackend(self.inbox, lambda: self.api)

    def sample(self):
        return notify.sample_modem(self.api)

    def ingest(self):
        self.inbox.ingest(self.sample())

    def sms(self):
        return self.bus.managed[api.MP + "/SMS/3"][api.MM + ".Sms"]

    def message_id(self):
        return self.inbox.list_messages({})["messages"][0]["id"]

    def execute_one(self):
        jobs = self.backend.call_jobs if not self.backend.call_jobs.empty() else self.backend.jobs
        rid, payload = jobs.get_nowait()
        self.backend.execute(self.api, rid, payload)
        jobs.task_done()
        return self.inbox.get_operation(rid)

    def test_complete_multipart_only_and_dedup_after_object_renumbering(self):
        self.sms()["State"] = 2
        self.ingest()
        self.assertEqual(self.inbox.snapshot()["unread"], 0)
        self.sms().update(State=3, Text="Part one and part two")
        self.ingest()
        mid = self.message_id()
        self.ingest()
        self.assertEqual(self.inbox.snapshot()["unread"], 1)
        self.bus.managed[api.MP + "/SMS/30"] = self.bus.managed.pop(api.MP + "/SMS/3")
        self.bus.managed[api.MP + "/Modem/0"][api.MODEM + ".Messaging"]["Messages"] = [api.MP + "/SMS/30"]
        self.bus.owner = ":1.43"
        self.ingest()
        self.assertEqual(self.message_id(), mid)
        self.assertEqual(self.inbox.snapshot()["unread"], 1)

    def test_delivery_reports_are_not_displayed_as_incoming_messages(self):
        self.sms()["PduType"] = 3
        self.ingest()
        self.assertEqual(self.inbox.snapshot()["unread"], 0)

    def test_distinct_identical_pdus_in_same_snapshot_keep_multiplicity(self):
        self.bus.managed[api.MP + "/SMS/4"] = deepcopy(self.bus.managed[api.MP + "/SMS/3"])
        self.bus.managed[api.MP + "/Modem/0"][api.MODEM + ".Messaging"]["Messages"].append(api.MP + "/SMS/4")
        self.ingest()
        self.ingest()
        self.assertEqual(self.inbox.snapshot()["unread"], 2)

    def test_none_is_persistent_suppresses_alerts_and_still_receives(self):
        self.inbox.set_mode("none")
        self.ingest()
        before = self.message_id()
        self.assertEqual(self.inbox.snapshot()["items"], [])
        self.assertEqual(self.inbox.snapshot()["unread"], 1)
        self.inbox.close()
        self.inbox = notify.Inbox(self.root / "state")
        self.backend.inbox = self.inbox
        self.assertEqual(self.inbox.snapshot()["mode"], "none")
        self.assertEqual(self.message_id(), before)
        self.inbox.set_mode("alert")
        self.assertEqual(self.inbox.snapshot()["items"], [], "Old silent arrivals must not replay")
        self.sms()["Timestamp"] = "2026-12-09T16:31:00-07:00"
        self.ingest()
        self.assertEqual(len([i for i in self.inbox.snapshot()["items"] if i["kind"] == "sms"]), 1)

    def test_read_and_dismiss_do_not_delete_or_resurrect_after_reception(self):
        self.ingest()
        mid = self.message_id()
        self.backend.dispatch("notifications.action", {"action": "dismiss", "id": mid, "request_id": "dismiss01"})
        self.execute_one()
        self.assertEqual(self.inbox.snapshot()["unread"], 1)
        self.assertFalse(any(i["kind"] == "sms" for i in self.inbox.snapshot()["items"]))
        self.backend.dispatch("notifications.action", {"action": "read", "id": mid, "request_id": "read0001"})
        self.execute_one()
        self.ingest()
        self.assertEqual(self.inbox.snapshot()["unread"], 0)
        self.assertEqual(self.inbox.get_message(mid)["text"], "Private test message")
        self.assertEqual(self.bus.calls, [])

    def test_read_worker_does_not_require_any_modem_connection(self):
        self.ingest()
        def absent():
            raise AssertionError("Read must not open a bus")
        self.backend.api_factory = absent
        self.backend.dispatch("notifications.action", {"action": "read", "id": self.message_id(), "request_id": "read0002"})
        thread = threading.Thread(target=self.backend.action_loop, args=(self.backend.call_jobs,))
        thread.start()
        deadline = time.monotonic() + 2
        while self.inbox.get_operation("read0002")["state"] not in ("succeeded", "unknown") and time.monotonic() < deadline:
            time.sleep(0.01)
        self.backend.stop.set()
        thread.join(1)
        self.assertEqual(self.inbox.get_operation("read0002")["state"], "succeeded")

    def test_reply_uses_stored_sender_and_waits_for_explicit_action(self):
        self.ingest()
        mid = self.message_id()
        self.backend.dispatch("notifications.snapshot", {})
        self.backend.dispatch("inbox.get", {"id": mid})
        self.assertEqual(self.bus.calls, [])
        request = {"action": "reply", "id": mid, "text": "Explicit reply", "request_id": "reply0001", "number": "999"}
        result = self.backend.dispatch("notifications.action", request)
        self.assertTrue(result["accepted"])
        self.assertEqual(self.bus.calls, [], "Queueing never executes on the socket thread")
        self.backend.dispatch("notifications.action", request)
        self.assertEqual(self.backend.jobs.qsize(), 1)
        result = self.execute_one()
        self.assertEqual(result["state"], "succeeded")
        self.assertEqual([c[3] for c in self.bus.calls], ["Create", "Send"])
        self.assertEqual(self.bus.calls[0][4][0]["number"], "+15551230002")
        self.backend.dispatch("notifications.action", request)
        self.assertTrue(self.backend.jobs.empty())
        self.assertEqual(self.inbox.snapshot()["unread"], 0)

    def test_request_id_reuse_with_changed_text_is_rejected(self):
        request = {"number": "12345", "text": "One", "request_id": "compose01"}
        self.backend.dispatch("messages.send", request)
        with self.assertRaises(api.DeviceError):
            self.backend.dispatch("messages.send", dict(request, text="Two"))
        self.assertEqual(self.backend.jobs.qsize(), 1)

    def test_durable_idempotency_survives_full_payload_pruning(self):
        request = {"number": "12345", "text": "Only once", "request_id": "old-send1"}
        self.backend.dispatch("messages.send", request)
        self.execute_one()
        self.ingest()
        mid = self.message_id()
        for index in range(130):
            self.backend.dispatch("notifications.action", {"action": "read", "id": mid,
                                                            "request_id": f"later-read-{index:04d}"})
            self.execute_one()
        self.assertIsNone(self.inbox.db.execute("SELECT id FROM operations WHERE id='old-send1'").fetchone())
        self.assertEqual(self.inbox.get_operation("old-send1")["state"], "succeeded")
        self.backend.dispatch("messages.send", request)
        self.assertTrue(self.backend.jobs.empty())
        self.assertEqual([c[3] for c in self.bus.calls], ["Create", "Send"])
        with self.assertRaises(api.DeviceError):
            self.backend.dispatch("messages.send", dict(request, text="Different"))

    def test_failed_create_is_not_sent_and_failed_send_is_unknown_without_retry(self):
        for failure, expected in (("Create", "failed"), ("Send", "unknown")):
            with self.subTest(failure=failure):
                self.bus.calls.clear()
                self.bus.fail = failure
                rid = "failure_" + failure
                request = {"number": "12345", "text": "Private test message", "request_id": rid}
                self.backend.dispatch("messages.send", request)
                result = self.execute_one()
                self.assertEqual(result["state"], expected)
                self.assertNotIn("Private", result["message"])
                self.assertNotIn("12345", result["message"])
                self.assertEqual(len([c for c in self.bus.calls if c[3] == "Send"]), 0 if failure == "Create" else 1)
                self.backend.dispatch("messages.send", request)
                self.assertTrue(self.backend.jobs.empty())

    def test_restart_marks_pending_unknown_and_does_not_requeue(self):
        request = {"number": "12345", "text": "Do not repeat", "request_id": "restart01"}
        self.backend.dispatch("messages.send", request)
        self.inbox.close()
        self.inbox = notify.Inbox(self.root / "state")
        self.backend = notify.NotificationBackend(self.inbox, lambda: self.api)
        self.assertEqual(self.inbox.get_operation("restart01")["state"], "unknown")
        self.backend.dispatch("messages.send", request)
        self.assertTrue(self.backend.jobs.empty())
        self.assertEqual(self.inbox.list_messages({})["messages"][0]["state"], "unknown")
        self.assertEqual(self.bus.calls, [])

    def test_incoming_call_identity_and_answer_are_fresh(self):
        self.ingest()
        call = next(i for i in self.inbox.snapshot()["items"] if i["kind"] == "call")
        self.assertTrue(call["can_answer"])
        self.assertEqual(call["state"], "incoming")
        self.ingest()
        self.assertEqual(next(i["id"] for i in self.inbox.snapshot()["items"] if i["kind"] == "call"), call["id"])
        self.backend.dispatch("notifications.action", {"action": "answer", "id": call["id"], "request_id": "answer001"})
        self.assertEqual(self.execute_one()["state"], "succeeded")
        self.assertEqual([c[3] for c in self.bus.calls], ["Accept"])

    def test_expired_call_or_changed_modem_owner_never_receives_action(self):
        self.ingest()
        call = next(i for i in self.inbox.snapshot()["items"] if i["kind"] == "call")
        self.backend.dispatch("notifications.action", {"action": "decline", "id": call["id"], "request_id": "decline01"})
        self.bus.owner = ":1.999"
        self.assertEqual(self.execute_one()["state"], "failed")
        self.assertEqual(self.bus.calls, [])
        self.inbox.sampled_at = notify.boottime_ms() - 6000
        with self.assertRaises(api.DeviceError):
            self.backend.dispatch("notifications.action", {"action": "answer", "id": call["id"], "request_id": "answer002"})

    def test_waiting_calls_do_not_offer_unsupported_accept(self):
        self.bus.managed[api.MP + "/Call/2"][api.MM + ".Call"]["State"] = 6
        self.ingest()
        call = next(i for i in self.inbox.snapshot()["items"] if i["kind"] == "call")
        self.assertFalse(call["can_answer"])
        self.assertTrue(call["can_decline"])
        with self.assertRaises(api.DeviceError):
            self.backend.dispatch("notifications.action", {"action": "answer", "id": call["id"], "request_id": "waiting01"})

    def test_ended_or_disconnected_calls_disappear(self):
        self.ingest()
        self.bus.managed[api.MP + "/Call/2"][api.MM + ".Call"]["State"] = 7
        self.ingest()
        self.assertFalse(any(i["kind"] == "call" for i in self.inbox.snapshot()["items"]))
        self.inbox.ingest({"available": False})
        self.assertFalse(self.inbox.snapshot()["available"])
        self.assertEqual(self.inbox.snapshot()["unread"], 1)

    def test_storage_failure_preserves_prior_messages_and_retries_ingest_only(self):
        self.ingest()
        self.sms()["Timestamp"] = "2026-12-09T17:00:00-07:00"
        self.inbox.db.execute("CREATE TRIGGER no_space BEFORE INSERT ON messages BEGIN SELECT RAISE(ABORT,'full'); END")
        self.ingest()
        self.assertTrue(self.inbox.snapshot()["storage_error"])
        self.assertEqual(self.inbox.snapshot()["unread"], 1)
        self.inbox.db.execute("DROP TRIGGER no_space")
        self.ingest()
        self.assertEqual(self.inbox.snapshot()["unread"], 2)
        self.assertFalse(self.inbox.snapshot()["storage_error"])
        self.assertEqual(self.bus.calls, [])

    def test_large_multipart_text_is_persisted_and_pages_fit_wire_limit(self):
        body = "😀" * 10000
        self.sms()["Text"] = body
        self.ingest()
        mid = self.message_id()
        first = self.inbox.get_message(mid)
        second = self.inbox.get_message(mid, first["next_offset"])
        third = self.inbox.get_message(mid, second["next_offset"])
        self.assertEqual(first["text"] + second["text"] + third["text"], body)
        self.assertTrue(first["truncated"])
        self.assertFalse(third["truncated"])
        for response in (first, second, third, self.inbox.snapshot(), self.inbox.list_messages({})):
            self.assertLess(len(notify.encode({"ok": True, "result": response})), notify.MAX_RESPONSE)

    def test_bad_args_and_unknown_actions_never_contact_transport(self):
        for args in ({"number": "1;reboot", "text": "Hi", "request_id": "invalid01"},
                     {"number": "12345", "text": "", "request_id": "invalid02"},
                     {"number": "12345", "text": "Hi", "request_id": "x"}):
            with self.assertRaises(api.DeviceError):
                self.backend.dispatch("messages.send", args)
        with self.assertRaises(api.DeviceError):
            self.backend.dispatch("exec", {"command": "reboot"})
        self.assertTrue(self.backend.jobs.empty())
        self.assertEqual(self.bus.calls, [])

    def test_store_files_private_and_symlink_refused(self):
        self.ingest()
        self.assertEqual(self.inbox.directory.stat().st_mode & 0o777, 0o700)
        self.assertEqual((self.inbox.directory / "inbox.sqlite3").stat().st_mode & 0o777, 0o600)
        elsewhere = self.root / "other"
        elsewhere.mkdir(mode=0o700)
        (elsewhere / "alice").symlink_to(self.inbox.directory, target_is_directory=True)
        with self.assertRaises(api.DeviceError):
            notify.Inbox(elsewhere)

    def test_corrupt_database_is_not_replaced_with_empty_history(self):
        bad = self.root / "corrupt/alice"
        bad.mkdir(parents=True, mode=0o700)
        database = bad / "inbox.sqlite3"
        database.write_bytes(b"Preserve these unreadable private database bytes")
        database.chmod(0o600)
        original = database.read_bytes()
        with self.assertRaises(sqlite3.DatabaseError):
            notify.Inbox(bad.parent)
        self.assertEqual(database.read_bytes(), original)
        unavailable = notify.UnavailableBackend()
        self.assertTrue(unavailable.dispatch("notifications.snapshot", {})["storage_error"])
        with self.assertRaises(api.DeviceError):
            unavailable.dispatch("messages.send", {"number": "12345", "text": "Hi", "request_id": "blocked01"})

    def test_contact_names_are_resolved_only_in_memory_and_can_disappear(self):
        self.ingest()
        self.backend.contact_resolver = lambda number: "Private SIM contact"
        snapshot = self.backend.dispatch("notifications.snapshot", {})
        self.assertTrue(all(row["display_name"] == "Private SIM contact" for row in snapshot["items"]))
        self.assertEqual(self.backend.dispatch("inbox.get", {"id": self.message_id()})["display_name"], "Private SIM contact")
        self.assertNotIn(b"Private SIM contact", (self.inbox.directory / "inbox.sqlite3").read_bytes())
        self.backend.contact_resolver = None
        self.assertTrue(all(row["display_name"] == "" for row in self.backend.dispatch("notifications.snapshot", {})["items"]))

    def test_no_private_text_is_exposed_by_error_wrapper(self):
        def failed():
            raise RuntimeError("Private test message +15551230002")
        response = services.private_result(failed)
        self.assertFalse(response["ok"])
        self.assertNotIn("Private", json.dumps(response))
        self.assertNotIn("1555", json.dumps(response))

    def test_protected_socket_snapshot_round_trip(self):
        if os.geteuid() not in (0, 1000):
            self.skipTest("Production peer allowlist is root/UID1000")
        self.ingest()
        server = notify.PrivateServer(self.backend, self.root / "run/notifications.sock")
        try:
            server.start()
        except PermissionError as error:
            if error.errno not in (errno.EPERM, errno.EACCES):
                raise
            self.skipTest("Execution environment disallows bound AF_UNIX sockets; production listener remains a device check")
        self.addCleanup(server.close)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.settimeout(1)
            connection.connect(str(server.path))
            connection.sendall(b'{"method":"notifications.snapshot","args":{}}\n')
            result = json.loads(connection.makefile("rb").readline(notify.MAX_RESPONSE))["result"]
        self.assertEqual(result["unread"], 1)
        self.assertEqual(server.path.stat().st_mode & 0o777, 0o660)
        if os.geteuid() == 0:
            self.assertEqual(server.path.stat().st_gid, 1000)
        self.assertEqual(self.bus.calls, [])

    def test_production_connection_handler_over_real_socketpair(self):
        if os.geteuid() not in (0, 1000):
            self.skipTest("Production peer allowlist is root/UID1000")
        self.ingest()
        client, connection = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        server = notify.PrivateServer(self.backend, self.root / "not-bound.sock")
        server.slots.acquire()
        worker = threading.Thread(target=server.client, args=(connection,))
        worker.start()
        try:
            client.settimeout(1)
            client.sendall(b'{"method":"notifications.snapshot","args":{}}\n')
            reader = client.makefile("rb")
            response = json.loads(reader.readline(notify.MAX_RESPONSE))
            reader.close()
            self.assertTrue(response["ok"])
            self.assertEqual(response["result"]["unread"], 1)
        finally:
            client.close()
            worker.join(1)
        self.assertFalse(worker.is_alive())

    def test_bounded_fake_wire_rejects_multiple_or_oversized_requests(self):
        for raw in (b'{}\n{}\n', b'x' * (notify.MAX_REQUEST + 1), b'{bad json}\n'):
            server = notify.PrivateServer(self.backend, self.root / "not-bound.sock")
            chunks, sent = [raw], []
            def recv(size):
                chunk = chunks.pop(0) if chunks else b''
                if len(chunk) > size:
                    chunks.insert(0, chunk[size:])
                return chunk[:size]
            connection = SimpleNamespace(settimeout=lambda _: None,
                                         getsockopt=lambda *_: struct.pack("3i", 1, 1000, 1000),
                                         recv=recv, sendall=sent.append, close=lambda: None)
            server.slots.acquire()
            server.client(connection)
            self.assertEqual(sent, [])
            self.assertEqual(self.bus.calls, [])

    def test_untrusted_peer_is_rejected_before_reading(self):
        server = notify.PrivateServer(self.backend, self.root / "unused.sock")
        reads = []
        fake = SimpleNamespace(settimeout=lambda _: None,
                               getsockopt=lambda *_: struct.pack("3i", 9999, 65534, 65534),
                               recv=lambda *_: reads.append(True), close=lambda: None)
        server.slots.acquire()
        server.client(fake)
        self.assertEqual(reads, [])

    def test_slow_send_does_not_block_incoming_reception_or_snapshot(self):
        started, release = threading.Event(), threading.Event()
        def delayed():
            started.set()
            release.wait(2)
        self.bus.on_send = delayed
        self.backend.dispatch("messages.send", {"number": "12345", "text": "Hi", "request_id": "slow-send1"})
        thread = threading.Thread(target=self.execute_one)
        thread.start()
        self.assertTrue(started.wait(1))
        try:
            self.ingest()
            result = self.backend.dispatch("notifications.snapshot", {})
            self.assertEqual(result["unread"], 1)
            self.assertTrue(any(item["kind"] == "call" for item in result["items"]))
            call = next(item for item in result["items"] if item["kind"] == "call")
            self.backend.dispatch("notifications.action", {"action": "answer", "id": call["id"], "request_id": "while-sms"})
            self.assertEqual(self.execute_one()["state"], "succeeded")
            self.assertTrue(any(c[3] == "Accept" for c in self.bus.calls))
        finally:
            release.set()
            thread.join(2)


class AliceDraftTests(unittest.TestCase):
    def alice(self):
        a = object.__new__(Alice)
        self.body, self.recipient, self.requests, self.messages = "Draft", "12345", [], []
        a.editor = SimpleNamespace(get=lambda *_: self.body, winfo_exists=lambda: True,
                                   delete=lambda *_: setattr(self, "body", ""))
        a.recipient = SimpleNamespace(get=lambda: self.recipient)
        a.pending = None
        a.compose_target = None
        a.draft_generation = 1
        a.message = SimpleNamespace(set=self.messages.append)
        a.send_button = SimpleNamespace(configure=lambda **_: None)
        a.hide_keyboard = lambda: None
        a.request = lambda method, args, callback: self.requests.append((method, args, callback)) or True
        return a

    def test_only_explicit_send_queues_and_acceptance_does_not_clear_draft(self):
        a = self.alice()
        self.assertEqual(self.requests, [])
        a.send_message()
        method, args, callback = self.requests[0]
        self.assertEqual(method, "messages.send")
        callback({"accepted": True, "operation_id": args["request_id"]})
        self.assertEqual(self.body, "Draft")
        a.send_message()
        self.assertEqual(len(self.requests), 1, "Repeated taps do not enqueue another SMS")
        a.finish_send({"id": args["request_id"], "state": "succeeded", "message": "Sent"})
        self.assertEqual(self.body, "")

    def test_failure_preserves_draft_and_never_auto_resends(self):
        a = self.alice()
        a.send_message()
        _, args, callback = self.requests[0]
        callback({"accepted": True, "operation_id": args["request_id"]})
        a.finish_send({"id": args["request_id"], "state": "unknown", "message": "Check before retrying"})
        self.assertEqual(self.body, "Draft")
        self.assertEqual(len(self.requests), 1)
        self.assertIsNone(a.pending)

    def test_late_success_cannot_clear_new_or_edited_draft(self):
        for changed in ("generation", "text", "recipient"):
            with self.subTest(changed=changed):
                a = self.alice()
                a.send_message()
                _, args, callback = self.requests[0]
                callback({"accepted": True, "operation_id": args["request_id"]})
                if changed == "generation":
                    a.draft_generation += 1
                elif changed == "text":
                    self.body = "Another draft"
                else:
                    self.recipient = "98765"
                a.finish_send({"id": args["request_id"], "state": "succeeded"})
                self.assertTrue(self.body)


if __name__ == "__main__":
    unittest.main()
