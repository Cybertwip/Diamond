# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Private, durable SMS inbox and bounded background notification service.

Only complete ModemManager SMS objects are ingested. No transport is contacted
by a snapshot, and no operation is retried automatically after a restart or an
ambiguous send result. Tests inject transports; importing this module does not
open a bus, socket, modem, or database.
"""
from __future__ import annotations

from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import queue
import re
import socket
import sqlite3
import stat
import struct
import threading
import time
import uuid

from device_api import DeviceError, MM, MP, MODEM, number, text

SOCKET_PATH = Path("/run/diamond-services/notifications.sock")
MAX_REQUEST = 8192
MAX_RESPONSE = 65536
REQUEST_ID = re.compile(r"[A-Za-z0-9_-]{8,64}\Z")
SMS_PATH = re.compile(re.escape(MP) + r"/SMS/[0-9]+\Z")
CALL_PATH = re.compile(re.escape(MP) + r"/Call/[0-9]+\Z")
CALL_STATES = {1: "dialing", 2: "ringing_out", 3: "incoming", 4: "active",
               5: "held", 6: "waiting"}


def boottime_ms():
    return time.clock_gettime_ns(time.CLOCK_BOOTTIME) // 1_000_000


def clean(value, limit):
    # JSON permits escaped lone surrogates; a wire response must still be UTF-8.
    return text(value, limit).encode("utf-8", "replace").decode("utf-8")


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def digest(value):
    return hashlib.sha256(encode(value)).hexdigest()


def close_api(api):
    connection = getattr(getattr(api, "t", None), "bus", None)
    if connection is not None:
        try:
            connection.close()
        except Exception:
            pass


def valid_body(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 1600 or "\0" in value:
        raise DeviceError("Enter a message of 1–1600 characters.")
    try:
        value.encode("utf-8")
    except UnicodeError:
        raise DeviceError("The message contains invalid text.") from None
    return value


def client_request(method, args, path=SOCKET_PATH):
    """Native-app client; callers run this outside their UI/render thread."""
    payload = encode({"method": method, "args": args}) + b"\n"
    if len(payload) > MAX_REQUEST:
        raise DeviceError("The request is too large.")
    try:
        info = Path(path).lstat()
        if not stat.S_ISSOCK(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o007:
            raise DeviceError("The private notification provider is unavailable.")
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
            conn.settimeout(2)
            conn.connect(str(path))
            conn.sendall(payload)
            data = bytearray()
            while b"\n" not in data and len(data) <= MAX_RESPONSE:
                part = conn.recv(min(4096, MAX_RESPONSE + 1 - len(data)))
                if not part:
                    break
                data.extend(part)
        if len(data) > MAX_RESPONSE or not data.endswith(b"\n"):
            raise DeviceError("The notification provider returned an incomplete response.")
        response = json.loads(data)
        if not isinstance(response, dict) or response.get("ok") is not True:
            raise DeviceError(clean(response.get("error", "Notification request failed."), 256) if isinstance(response, dict) else "Invalid notification response.")
        if not isinstance(response.get("result"), dict):
            raise DeviceError("Invalid notification response.")
        return response["result"]
    except (OSError, ValueError, RecursionError):
        raise DeviceError("The private notification provider is unavailable.") from None


def sample_modem(api):
    """One bounded ObjectManager snapshot, with bounded legacy fallbacks.

    Modern ModemManager includes Call/Sms properties in GetManagedObjects.
    An older service may omit those children: retry missing SMS properties in
    rotating batches, without blocking call freshness behind the whole inbox.
    """
    started = boottime_ms()
    owner = str(api.t.call("org.freedesktop.DBus", "/org/freedesktop/DBus",
                           "org.freedesktop.DBus", "GetNameOwner", MM, timeout=1))
    objects = api.t.objects(timeout=1)
    if len(objects) > 1024:
        raise DeviceError("The modem returned too many objects.")
    matches = [(str(p), v) for p, v in objects.items() if MODEM in v]
    if len(matches) != 1:
        return {"available": False, "calls": [], "messages": [], "sampled_at": started}
    path, interfaces = matches[0]
    modem = interfaces[MODEM]
    sim = objects.get(str(modem.get("Sim", "/")), {}).get(MM + ".Sim", {})
    sim_path = str(modem.get("Sim", "/"))
    if sim_path != "/" and not sim.get("SimIdentifier"):
        try:
            sim = api.t.props(MM, sim_path, MM + ".Sim", timeout=1)
        except Exception:
            sim = {}
    # Hashed only inside the root-private database; never exported to clients.
    scope = digest([str(modem.get("DeviceIdentifier", "")),
                    str(modem.get("EquipmentIdentifier", "")), str(sim.get("SimIdentifier", ""))])
    calls, messages = [], []
    deadline = time.monotonic() + 2
    for cp in list(interfaces.get(MODEM + ".Voice", {}).get("Calls", []))[:16]:
        cp = str(cp)
        if not CALL_PATH.fullmatch(cp):
            continue
        props = objects.get(cp, {}).get(MM + ".Call")
        if props is None:
            if time.monotonic() >= deadline:
                break
            props = api.t.props(MM, cp, MM + ".Call", timeout=1)
        calls.append({"path": cp, "number": clean(props.get("Number", ""), 64),
                      "state": int(props.get("State", 0)), "direction": int(props.get("Direction", 0))})
    paths = sorted(str(p) for p in interfaces.get(MODEM + ".Messaging", {}).get("Messages", []))
    if len(paths) > 1024:
        raise DeviceError("The modem returned too many messages.")
    if getattr(api, "_notification_owner", None) != owner:
        api._notification_owner = owner
        api._notification_sms_cache = {}
    cached = api._notification_sms_cache
    for stale in set(cached) - set(paths):
        del cached[stale]
    missing = []
    for sp in paths:
        if not SMS_PATH.fullmatch(sp):
            continue
        props = objects.get(sp, {}).get(MM + ".Sms")
        if props is None:
            if sp not in cached or int(cached[sp].get("State", 0)) != 3:
                missing.append(sp)
        else:
            cached[sp] = props
    if missing:
        offset = getattr(api, "_notification_offset", 0) % len(missing)
        for sp in (missing[offset:] + missing[:offset])[:16]:
            if time.monotonic() >= deadline:
                break
            api._notification_offset = getattr(api, "_notification_offset", 0) + 1
            try:
                cached[sp] = api.t.props(MM, sp, MM + ".Sms", timeout=1)
            except Exception:
                pass
    messages = sorted(cached.items())
    return {"available": True, "owner": owner, "modem": path, "scope": scope,
            "scope_ready": bool(sim.get("SimIdentifier")) or sim_path == "/",
            "voice_supported": MODEM + ".Voice" in interfaces,
            "sms_supported": MODEM + ".Messaging" in interfaces,
            "calls": calls, "messages": messages, "sampled_at": started}


class Inbox:
    """Root-private transactional state; callers serialize through this lock."""
    def __init__(self, state):
        self.lock = threading.RLock()
        self.directory = Path(state) / "alice"
        self.directory.mkdir(parents=True, mode=0o700, exist_ok=True)
        info = self.directory.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise DeviceError("Alice private storage permissions are invalid.")
        path = self.directory / "inbox.sqlite3"
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
            os.close(fd)
        except FileExistsError:
            pass
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_nlink != 1 or info.st_mode & 0o077:
            raise DeviceError("Alice private database permissions are invalid.")
        self.db = sqlite3.connect(str(path), timeout=1, check_same_thread=False)
        try:
            self.db.row_factory = sqlite3.Row
            self.db.execute("PRAGMA journal_mode=DELETE")
            self.db.execute("PRAGMA synchronous=FULL")
            self.db.execute("PRAGMA max_page_count=16384")  # 64 MiB at default 4 KiB/page; never evict unread SMS.
            self.db.executescript("""
                CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                INSERT OR IGNORE INTO meta VALUES ('version','1');
                INSERT OR IGNORE INTO meta VALUES ('mode','alert');
                CREATE TABLE IF NOT EXISTS messages (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE NOT NULL,
                    number TEXT NOT NULL, text TEXT NOT NULL, timestamp TEXT NOT NULL,
                    direction TEXT NOT NULL, state TEXT NOT NULL, unread INTEGER NOT NULL,
                    alert_pending INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS receipts (source TEXT PRIMARY KEY, message_id TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS operations (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE NOT NULL,
                    fingerprint TEXT NOT NULL, payload TEXT NOT NULL, state TEXT NOT NULL,
                    message TEXT NOT NULL, outgoing_id TEXT NOT NULL DEFAULT '');
                CREATE TABLE IF NOT EXISTS operation_receipts (
                    id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL,
                    state TEXT NOT NULL, message TEXT NOT NULL);
            """)
            if self.db.execute("SELECT value FROM meta WHERE key='version'").fetchone()[0] != "1":
                raise DeviceError("Alice storage format is unsupported.")
            with self.db:
                # Power loss after the network accepted Send cannot be distinguished
                # from a pre-send crash. The user, never startup, decides to retry.
                self.db.execute("UPDATE operations SET state='unknown', message='Interrupted operation; check its result before retrying.' WHERE state IN ('queued','running')")
                self.db.execute("UPDATE messages SET state='unknown' WHERE direction='outgoing' AND state IN ('queued','sending')")
            self.epoch, self.revision = uuid.uuid4().hex, 1
            self.mode = self.db.execute("SELECT value FROM meta WHERE key='mode'").fetchone()[0]
            if self.mode not in ("alert", "none"):
                raise DeviceError("Alice alert preference is invalid.")
            self.calls = {}
            self.available = self.sms_supported = self.voice_supported = False
            self.sampled_at = 0
            self.storage_error = False
            self._cache = {}
            self._refresh()
        except Exception:
            self.db.close()
            raise

    def close(self):
        with self.lock:
            self.db.close()

    def _refresh(self):
        self.revision += 1
        items = []
        if self.mode == "alert":
            for c in [c for c in self.calls.values() if c["direction"] == 1 and c["state_code"] in (3, 6)][:4]:
                items.append({"id": c["id"], "kind": "call", "number": c["number"], "text": "",
                              "timestamp": "", "state": CALL_STATES[c["state_code"]],
                              "can_answer": c["state_code"] == 3, "can_decline": True, "can_reply": False})
            for row in self.db.execute("SELECT * FROM messages WHERE alert_pending=1 AND unread=1 ORDER BY sequence DESC LIMIT 4"):
                try:
                    number(row["number"])
                    reply = True
                except DeviceError:
                    reply = False
                items.append({"id": row["id"], "kind": "sms", "number": row["number"],
                              "text": row["text"][:512], "timestamp": row["timestamp"], "state": "received",
                              "can_answer": False, "can_decline": False, "can_reply": reply})
        operations = [dict(row) for row in self.db.execute("SELECT id,state,message FROM operations ORDER BY sequence DESC LIMIT 16")]
        unread = self.db.execute("SELECT count(*) FROM messages WHERE unread=1").fetchone()[0]
        self._cache = {"version": 1, "epoch": self.epoch, "revision": self.revision,
                       "updated_boottime_ms": self.sampled_at, "mode": self.mode,
                       "available": self.available, "sms_supported": self.sms_supported,
                       "voice_supported": self.voice_supported, "unread": unread,
                       "storage_error": self.storage_error, "items": items, "operations": operations}

    def snapshot(self):
        with self.lock:
            return json.loads(json.dumps(self._cache))

    def ingest(self, sample):
        with self.lock:
            self.available = bool(sample.get("available"))
            self.sms_supported = self.available and bool(sample.get("sms_supported"))
            self.voice_supported = self.available and bool(sample.get("voice_supported"))
            self.sampled_at = int(sample.get("sampled_at", boottime_ms()))
            updated = {}
            for c in sample.get("calls", [])[:16]:
                if c.get("state") not in CALL_STATES or not CALL_PATH.fullmatch(str(c.get("path", ""))):
                    continue
                key = (sample.get("owner", ""), c["path"], c.get("direction"), c.get("number"))
                old = self.calls.get(key)
                updated[key] = {"id": old["id"] if old else "call-" + uuid.uuid4().hex,
                                "owner": sample.get("owner", ""), "path": c["path"],
                                "modem": sample.get("modem", ""), "number": clean(c.get("number", ""), 64),
                                "direction": c.get("direction"), "state_code": c["state"]}
            self.calls = updated
            occurrences = Counter()
            try:
                with self.db:
                    for sp, props in sorted(sample.get("messages", []) if sample.get("scope_ready", True) else [], key=lambda item: item[0]):
                        # MM assembles multipart messages. Its Added signal may
                        # precede completion; State 2 must never create alerts.
                        if int(props.get("State", 0)) != 3 or int(props.get("PduType", 0)) not in (1, 4):
                            continue
                        body = clean(props.get("Text", ""), 65536)
                        sender = clean(props.get("Number", ""), 64)
                        stamp = clean(props.get("Timestamp", ""), 64)
                        fingerprint = digest([sample.get("scope", ""), sender, body, stamp,
                                              int(props.get("PduType", 0)), int(props.get("MessageReference", 0))])
                        occurrences[fingerprint] += 1
                        # With a network timestamp, renumbered object paths after
                        # a modem/service restart do not re-import the inbox.
                        # Distinct simultaneous identical PDUs retain multiplicity.
                        receipt = digest([fingerprint, occurrences[fingerprint] if stamp else sp])
                        if self.db.execute("SELECT 1 FROM receipts WHERE source=?", (receipt,)).fetchone():
                            continue
                        mid = "sms-" + uuid.uuid4().hex
                        self.db.execute("INSERT INTO messages (id,number,text,timestamp,direction,state,unread,alert_pending) VALUES (?,?,?,?,'incoming','received',1,?)",
                                        (mid, sender, body, stamp, int(self.mode == "alert")))
                        self.db.execute("INSERT INTO receipts VALUES (?,?)", (receipt, mid))
                self.storage_error = False
            except sqlite3.Error:
                # Preserve old rows and leave all modem messages untouched.
                self.storage_error = True
            self._refresh()

    def set_mode(self, mode):
        if mode not in ("alert", "none"):
            raise DeviceError("Choose Alert or None.")
        with self.lock:
            with self.db:
                self.db.execute("UPDATE meta SET value=? WHERE key='mode'", (mode,))
                if mode != self.mode:
                    self.db.execute("UPDATE messages SET alert_pending=0 WHERE alert_pending=1")
            self.mode = mode
            self._refresh()
            return {"mode": mode}

    def list_messages(self, args):
        limit, before = args.get("limit", 32), args.get("before", 2**63 - 1)
        if type(limit) is not int or not 1 <= limit <= 32 or type(before) is not int or not 1 <= before <= 2**63 - 1:
            raise DeviceError("Invalid inbox page.")
        with self.lock:
            rows = self.db.execute("SELECT * FROM messages WHERE sequence<? ORDER BY sequence DESC LIMIT ?", (before, limit + 1)).fetchall()
            messages = [self._message(row, preview=True) for row in rows[:limit]]
            return {"version": 1, "revision": self.revision, "messages": messages,
                    "unread": self._cache["unread"], "more": len(rows) > limit,
                    "next_before": messages[-1]["sequence"] if messages else before,
                    "available": self.available, "sms_supported": self.sms_supported,
                    "mode": self.mode, "storage_error": self.storage_error}

    @staticmethod
    def _message(row, preview=False, offset=0):
        result = {k: row[k] for k in ("id", "sequence", "number", "text", "timestamp", "direction", "state")}
        result["unread"] = bool(row["unread"])
        limit = 256 if preview else 4096
        result["text"] = result["text"][offset:offset + limit]
        result["truncated"] = offset + limit < len(row["text"])
        result["next_offset"] = offset + len(result["text"])
        return result

    def get_message(self, mid, offset=0):
        if not isinstance(mid, str) or len(mid) > 64 or type(offset) is not int or not 0 <= offset <= 65536:
            raise DeviceError("Invalid message identifier.")
        with self.lock:
            row = self.db.execute("SELECT * FROM messages WHERE id=?", (mid,)).fetchone()
            if row is None:
                raise DeviceError("That message is no longer available.")
            return self._message(row, offset=offset)

    def get_operation(self, rid):
        if not isinstance(rid, str) or not REQUEST_ID.fullmatch(rid):
            raise DeviceError("Invalid operation identifier.")
        with self.lock:
            row = self.db.execute("SELECT id,state,message FROM operations WHERE id=?", (rid,)).fetchone()
            if row is None:
                row = self.db.execute("SELECT id,state,message FROM operation_receipts WHERE id=?", (rid,)).fetchone()
            if row is None:
                raise DeviceError("That operation is no longer retained; check its result before retrying.")
            return dict(row)

    def prepare(self, args, *, compose=False):
        rid = args.get("request_id")
        if not isinstance(rid, str) or not REQUEST_ID.fullmatch(rid):
            raise DeviceError("An operation needs a unique request identifier.")
        fingerprint = digest(["compose" if compose else "action", args])
        with self.lock:
            previous = self.db.execute("SELECT fingerprint FROM operations WHERE id=?", (rid,)).fetchone()
            if previous is None:
                previous = self.db.execute("SELECT fingerprint FROM operation_receipts WHERE id=?", (rid,)).fetchone()
            if previous:
                if previous[0] != fingerprint:
                    raise DeviceError("That request identifier was already used for a different operation.")
                return {"accepted": True, "operation_id": rid}, None
            action = "send" if compose else args.get("action")
            payload = {"action": action}
            if action == "send":
                payload.update(number=number(args.get("number")), text=valid_body(args.get("text")))
            elif action in ("reply", "read", "dismiss"):
                message = self.get_message(args.get("id"))
                payload["id"] = message["id"]
                if action == "reply":
                    if message["direction"] != "incoming":
                        raise DeviceError("Replies require an incoming message.")
                    payload.update(number=number(message["number"]), text=valid_body(args.get("text")))
            elif action in ("answer", "decline"):
                match = next((c for c in self.calls.values() if c["id"] == args.get("id")), None)
                if not match or match["direction"] != 1 or match["state_code"] not in (3, 6) or boottime_ms() - self.sampled_at > 5000:
                    raise DeviceError("That incoming call is no longer available.")
                if action == "answer" and match["state_code"] != 3:
                    raise DeviceError("Answer this waiting call in Phone after handling the active call.")
                payload.update(match)
            else:
                raise DeviceError("Unknown notification action.")
            outgoing = "sms-" + uuid.uuid4().hex if action in ("send", "reply") else ""
            with self.db:
                if outgoing:
                    self.db.execute("INSERT INTO messages (id,number,text,timestamp,direction,state,unread) VALUES (?,?,?,'','outgoing','queued',0)",
                                    (outgoing, payload["number"], payload["text"]))
                self.db.execute("INSERT INTO operations (id,fingerprint,payload,state,message,outgoing_id) VALUES (?,?,?,'queued','Waiting for device.',?)",
                                (rid, fingerprint, json.dumps(payload), outgoing))
                # Keep only 128 full payloads, but retain durable ID/result
                # tombstones. Replaying an old request must never send again.
                self.db.execute("INSERT OR IGNORE INTO operation_receipts SELECT id,fingerprint,state,message FROM operations WHERE state NOT IN ('queued','running') AND sequence NOT IN (SELECT sequence FROM operations ORDER BY sequence DESC LIMIT 128)")
                self.db.execute("DELETE FROM operations WHERE state NOT IN ('queued','running') AND sequence NOT IN (SELECT sequence FROM operations ORDER BY sequence DESC LIMIT 128)")
            self._refresh()
            return {"accepted": True, "operation_id": rid}, payload

    def outcome(self, rid, state, message):
        with self.lock:
            with self.db:
                row = self.db.execute("SELECT outgoing_id,payload FROM operations WHERE id=?", (rid,)).fetchone()
                if row is None:
                    return
                self.db.execute("UPDATE operations SET state=?,message=? WHERE id=?", (state, message, rid))
                if row["outgoing_id"]:
                    delivery = {"running": "sending", "succeeded": "sent"}.get(state, state)
                    self.db.execute("UPDATE messages SET state=? WHERE id=?", (delivery, row["outgoing_id"]))
                payload = json.loads(row["payload"])
                if state == "succeeded" and payload["action"] in ("reply", "read", "dismiss"):
                    self.db.execute("UPDATE messages SET alert_pending=0 WHERE id=?", (payload["id"],))
                    if payload["action"] != "dismiss":
                        self.db.execute("UPDATE messages SET unread=0 WHERE id=?", (payload["id"],))
            self._refresh()


class NotificationBackend:
    def __init__(self, inbox, api_factory, contact_resolver=None):
        self.inbox, self.api_factory = inbox, api_factory
        # Resolver is an in-memory SIM lookup only; names never enter SQLite.
        self.contact_resolver = contact_resolver
        self.jobs = queue.Queue(maxsize=8)
        self.call_jobs = queue.Queue(maxsize=8)
        self.submit_lock = threading.Lock()
        self.stop = threading.Event()
        self.wake = threading.Event()
        self.threads = []

    def dispatch(self, method, args):
        if not isinstance(args, dict) or len(args) > 8:
            raise DeviceError("Invalid request arguments.")
        if method == "notifications.snapshot":
            result = self.inbox.snapshot()
            self.resolve_names(result["items"])
            return result
        if method == "notifications.mode":
            return self.inbox.set_mode(args.get("mode"))
        if method == "inbox.list":
            result = self.inbox.list_messages(args)
            self.resolve_names(result["messages"])
            return result
        if method == "inbox.get":
            result = self.inbox.get_message(args.get("id"), args.get("offset", 0))
            self.resolve_names([result])
            return result
        if method == "notifications.operation":
            return self.inbox.get_operation(args.get("request_id"))
        if method in ("notifications.action", "messages.send"):
            with self.submit_lock:
                jobs = self.call_jobs if method == "notifications.action" and args.get("action") in ("answer", "decline", "read", "dismiss") else self.jobs
                if jobs.full():
                    raise DeviceError("Device actions are busy; try again when they complete.")
                result, payload = self.inbox.prepare(args, compose=method == "messages.send")
                if payload is not None:
                    jobs.put_nowait((result["operation_id"], payload))
                return result
        raise DeviceError("Unknown notification operation.")

    def resolve_names(self, items):
        for item in items:
            item["display_name"] = ""
            if self.contact_resolver is not None:
                try:
                    value = self.contact_resolver(item.get("number", ""))
                    item["display_name"] = clean(value, 64) if isinstance(value, str) else ""
                except Exception:
                    pass

    def start(self):
        for target, name in ((self.poll_loop, "diamond-inbox"), (self.action_loop, "diamond-sms-actions"),
                             (lambda: self.action_loop(self.call_jobs), "diamond-call-actions")):
            thread = threading.Thread(target=target, name=name, daemon=True)
            self.threads.append(thread)
            thread.start()

    def poll_loop(self):
        api = None
        while not self.stop.is_set():
            self.wake.clear()
            try:
                if api is None:
                    api = self.api_factory()
                self.inbox.ingest(sample_modem(api))
            except Exception:
                # Do not include exception text: a D-Bus error can contain PII.
                try:
                    self.inbox.ingest({"available": False, "sampled_at": boottime_ms()})
                except Exception:
                    pass
                close_api(api)
                api = None
            self.wake.wait(1)
        close_api(api)

    def action_loop(self, jobs=None):
        jobs = jobs if jobs is not None else self.jobs
        api = None
        while not self.stop.is_set():
            try:
                rid, payload = jobs.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                if api is None and payload["action"] not in ("read", "dismiss"):
                    try:
                        api = self.api_factory()
                    except Exception:
                        self.inbox.outcome(rid, "failed", "The modem service is unavailable; no action was sent.")
                        continue
                self.execute(api, rid, payload)
            except Exception:
                # A persistence failure must not restart or resend a job.
                try:
                    self.inbox.outcome(rid, "unknown", "Operation result is unknown; check before retrying.")
                except Exception:
                    pass
                close_api(api)
                api = None
            finally:
                jobs.task_done()
                self.wake.set()
        close_api(api)

    def execute(self, api, rid, payload):
        self.inbox.outcome(rid, "running", "Waiting for device.")
        action = payload["action"]
        if action in ("read", "dismiss"):
            self.inbox.outcome(rid, "succeeded", "Message updated.")
            return
        if action in ("answer", "decline"):
            try:
                current = sample_modem(api)
                match = next((c for c in current.get("calls", []) if c["path"] == payload["path"]), None)
                if (current.get("owner") != payload["owner"] or current.get("modem") != payload["modem"]
                        or not match or match["number"] != payload["number"] or match["direction"] != 1
                        or match["state"] not in ((3,) if action == "answer" else (3, 6))):
                    raise DeviceError("Call expired")
            except Exception:
                self.inbox.outcome(rid, "failed", "The incoming call is no longer available; no action was sent.")
                return
            try:
                api.t.call(MM, payload["path"], MM + ".Call", "Accept" if action == "answer" else "Hangup", timeout=12)
            except Exception:
                self.inbox.outcome(rid, "unknown", "Call action result is unknown; check the current call before retrying.")
                return
            self.inbox.outcome(rid, "succeeded", "Call answered." if action == "answer" else "Call declined.")
            return
        # Creating an SMS is local to the modem. Only the following explicit
        # user action may call Send, exactly once for this durable request ID.
        try:
            api.objects(refresh=True)
            modem, interfaces = api.modem()
            if MODEM + ".Messaging" not in interfaces:
                raise DeviceError("SMS unavailable")
            sms = str(api.t.call(MM, modem, MODEM + ".Messaging", "Create",
                                api.t.dictionary({"number": payload["number"], "text": payload["text"]}), timeout=12))
            if not SMS_PATH.fullmatch(sms):
                raise DeviceError("Invalid SMS object")
        except Exception:
            self.inbox.outcome(rid, "failed", "The modem could not create the message. Nothing was sent.")
            return
        try:
            api.t.call(MM, sms, MM + ".Sms", "Send", timeout=45)
        except Exception:
            self.inbox.outcome(rid, "unknown", "Send result is unknown. Check before retrying; it may have been sent.")
            return
        self.inbox.outcome(rid, "succeeded", "SMS accepted as sent by the modem; delivery is not yet confirmed.")


class UnavailableBackend:
    """Keep other native services alive if private inbox storage cannot open.

    A corrupt database is preserved, never replaced with an empty inbox or a
    silent volatile store. No messaging/call action is accepted in this state.
    """
    def __init__(self):
        self.epoch = uuid.uuid4().hex
        self.stop, self.wake = threading.Event(), threading.Event()

    def start(self):
        pass

    def dispatch(self, method, args):
        if method == "notifications.snapshot" and isinstance(args, dict):
            return {"version": 1, "epoch": self.epoch, "revision": 1,
                    "updated_boottime_ms": boottime_ms(), "mode": "none", "mode_known": False,
                    "available": False, "sms_supported": False, "voice_supported": False,
                    "unread": 0, "storage_error": True, "items": [], "operations": []}
        raise DeviceError("Alice private storage is unavailable. Existing messages have been preserved.")


class PrivateServer:
    """At most four short local connections; unprivileged apps are rejected."""
    def __init__(self, backend, path=SOCKET_PATH):
        self.backend, self.path = backend, Path(path)
        self.stop = threading.Event()
        self.slots = threading.BoundedSemaphore(4)
        self.sock = None

    def start(self):
        self.path.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
        parent = self.path.parent.lstat()
        if not stat.S_ISDIR(parent.st_mode) or parent.st_uid != os.geteuid() or parent.st_mode & 0o022:
            raise DeviceError("Notification socket directory is not private to its owner.")
        os.chmod(self.path.parent, 0o755)
        try:
            info = self.path.lstat()
            if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.geteuid():
                raise DeviceError("Unexpected notification socket file.")
            probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                probe.settimeout(0.25)
                probe.connect(str(self.path))
            except ConnectionRefusedError:
                self.path.unlink()
            else:
                raise DeviceError("Notification service is already listening.")
            finally:
                probe.close()
        except FileNotFoundError:
            pass
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.bind(str(self.path))
        os.chmod(self.path, 0o660)
        if os.geteuid() == 0:
            os.chown(self.path, 0, 1000)
        self.inode = self.path.lstat().st_ino
        self.sock.listen(8)
        self.sock.settimeout(0.5)
        self.thread = threading.Thread(target=self.serve, name="diamond-notifications", daemon=True)
        self.thread.start()

    def serve(self):
        while not self.stop.is_set():
            try:
                conn, _ = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            if not self.slots.acquire(blocking=False):
                conn.close()
                continue
            threading.Thread(target=self.client, args=(conn,), daemon=True).start()

    def client(self, conn):
        try:
            conn.settimeout(0.25)
            _, uid, _ = struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")))
            if uid not in (0, 1000):
                return
            raw = bytearray()
            deadline = time.monotonic() + 1
            while b"\n" not in raw and len(raw) <= MAX_REQUEST:
                if time.monotonic() >= deadline:
                    return
                part = conn.recv(min(2048, MAX_REQUEST + 1 - len(raw)))
                if not part:
                    return
                raw.extend(part)
            if len(raw) > MAX_REQUEST or not raw.endswith(b"\n") or raw.count(b"\n") != 1:
                return
            request = json.loads(raw)
            if not isinstance(request, dict) or set(request) != {"method", "args"} or not isinstance(request["method"], str) or len(request["method"]) > 32:
                raise DeviceError("Invalid notification request.")
            try:
                result = self.backend.dispatch(request["method"], request["args"])
                response = {"ok": True, "result": result}
            except DeviceError as error:
                response = {"ok": False, "error": str(error)}
            except Exception:
                response = {"ok": False, "error": "Notification storage or service is unavailable."}
            output = encode(response) + b"\n"
            if len(output) <= MAX_RESPONSE:
                conn.sendall(output)
        except (OSError, ValueError, TypeError, DeviceError, RecursionError):
            pass
        finally:
            conn.close()
            self.slots.release()

    def close(self):
        self.stop.set()
        if self.sock:
            self.sock.close()
        try:
            if self.path.lstat().st_ino == self.inode:
                self.path.unlink()
        except (FileNotFoundError, AttributeError):
            pass
