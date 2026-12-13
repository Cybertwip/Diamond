# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""SIM-only contact cache and private, explicit SD transfer actions.

No contacts, names, import drafts, or address-book files are stored internally.
All contact records live on the SIM or on an explicitly selected SD vCard.
"""
from collections import OrderedDict
from copy import deepcopy
import datetime
import json
from pathlib import Path
import queue
import re
import subprocess
import threading
import time
import uuid

from contact_transfer import SDTransfer
from device_api import DeviceError, MM, MODEM, number
from notifications import REQUEST_ID, boottime_ms, clean, close_api, digest
from sim_records import contact_name, encode_adn, export_vcards, import_vcards, VCARD_NAME


def selected_identity(api):
    owner = str(api.t.call("org.freedesktop.DBus", "/org/freedesktop/DBus",
                           "org.freedesktop.DBus", "GetNameOwner", MM, timeout=1))
    objects = api.t.objects(timeout=1)
    if len(objects) > 1024:
        raise DeviceError("The modem returned too many objects.")
    modems = [(str(path), interfaces) for path, interfaces in objects.items() if MODEM in interfaces]
    if len(modems) != 1:
        raise DeviceError("A single active modem and SIM are required for SIM contacts.")
    path, interfaces = modems[0]
    modem = interfaces[MODEM]
    if int(modem.get("State", 0)) < 4 or int(modem.get("UnlockRequired", 0)) not in (0, 1):
        raise DeviceError("Unlock the active SIM before loading its contacts.")
    sim_path = str(modem.get("Sim", "/"))
    sim = objects.get(sim_path, {}).get(MM + ".Sim")
    if sim is None:
        sim = api.t.props(MM, sim_path, MM + ".Sim", timeout=1)
    iccid = str(sim.get("SimIdentifier", ""))
    if not re.fullmatch(r"[0-9]{18,22}", iccid):
        raise DeviceError("The active SIM has not supplied a verifiable identity.")
    primary = str(modem.get("PrimaryPort", ""))
    qmi_ports = [str(item[0]) for item in modem.get("Ports", [])
                 if len(item) == 2 and int(item[1]) == 6]
    endpoint = primary if primary in qmi_ports else qmi_ports[0] if len(qmi_ports) == 1 else ""
    # MM's verified kernel QRTR port name is qrtrN. libqmi takes a QRTR
    # node/URI instead; never interpret an arbitrary app-supplied endpoint.
    qrtr = re.fullmatch(r"qrtr([0-9]{1,10})", endpoint)
    if qrtr:
        endpoint = "qrtr://" + str(int(qrtr[1]))
    if not re.fullmatch(r"(?:wwan[0-9]{1,3}qmi[0-9]{1,3}|qrtr://[0-9]{1,10})", endpoint):
        raise DeviceError("The selected modem has no supported shared QMI SIM-contact port.")
    if endpoint.startswith("qrtr://") and int(endpoint[7:]) >= 0xFFFFFFFE:
        raise DeviceError("The selected modem's QRTR node is invalid.")
    return {"owner": owner, "path": path, "sim": sim_path, "endpoint": endpoint, "iccid": iccid,
            "token": digest([owner, path, sim_path, endpoint, iccid])}


class ContactFailure(DeviceError):
    def __init__(self, message, *, uncertain=False, completed=0):
        super().__init__(message)
        self.uncertain, self.completed = uncertain, completed


def helper_request(identity, operation, **args):
    payload = {"op": operation, "endpoint": identity["endpoint"], "iccid": identity["iccid"], **args}
    encoded = json.dumps(payload, ensure_ascii=True).encode("ascii") + b"\n"
    if len(encoded) > 262144:
        raise ContactFailure("The SIM contact batch is too large.")
    try:
        process = subprocess.run(["/usr/bin/python3", "/opt/diamond/libexec/sim_uim.py"], input=encoded,
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=120, check=False)
    except (OSError, subprocess.TimeoutExpired):
        raise ContactFailure("SIM contact access did not complete; refresh the SIM before trying again.",
                             uncertain=operation != "read") from None
    if process.returncode or len(process.stdout) > 524288:
        raise ContactFailure("SIM contact helper did not complete; refresh the SIM before trying again.",
                             uncertain=operation != "read")
    try:
        response = json.loads(process.stdout)
    except (ValueError, RecursionError):
        raise ContactFailure("SIM contact helper returned an invalid result.", uncertain=operation != "read") from None
    if response.get("ok") is not True:
        # The trusted helper emits only fixed validation/capability errors.
        raise ContactFailure(clean(response.get("error", "SIM contact access failed."), 240),
                             uncertain=response.get("uncertain") is True,
                             completed=max(0, min(256, int(response.get("completed", 0)))))
    return response["result"]


class ContactsBackend:
    def __init__(self, api_factory, *, helper=helper_request, sd_factory=SDTransfer):
        self.api_factory, self.helper, self.sd_factory = api_factory, helper, sd_factory
        self.lock = threading.RLock()
        self.stop, self.wake = threading.Event(), threading.Event()
        self.jobs = queue.Queue(maxsize=4)
        self.epoch, self.revision = uuid.uuid4().hex, 1
        self.identity, self.identity_at = None, 0
        self.records, self.preview = [], None
        self.operations = OrderedDict()
        self.last_refresh, self.refresh_pending = 0, False
        self.status = {"available": False, "can_add": False, "capacity": 0, "used": 0, "free": 0,
                       "status": "Waiting for an active SIM and a supported phonebook.",
                       "sd_available": False, "sd_files": [], "sd_status": "Insert an SD card for import/export."}

    def resolve(self, value):
        with self.lock:
            if self.identity is None or boottime_ms() - self.identity_at > 5000 or not self.status["available"]:
                return ""
            matches = {row["name"] for row in self.records if row["number"] == value and row["callable"]}
            return next(iter(matches)) if len(matches) == 1 else ""

    def snapshot(self):
        with self.lock:
            fresh = self.identity is not None and boottime_ms() - self.identity_at <= 5000
            return {"version": 1, "epoch": self.epoch, "revision": self.revision, "source": "sim",
                    **deepcopy(self.status), "available": fresh and self.status["available"],
                    "can_add": fresh and self.status["available"] and self.status["can_add"],
                    "sim_token": self.identity["token"] if fresh else "",
                    "operations": [{"id": rid, **{k: deepcopy(v) for k, v in op.items() if k != "fingerprint"}}
                                   for rid, op in list(self.operations.items())[-16:][::-1]]}

    def dispatch(self, method, args):
        if not isinstance(args, dict) or len(args) > 8:
            raise DeviceError("Invalid SIM contact request.")
        if method == "contacts.snapshot":
            return self.snapshot()
        if method == "contacts.list":
            offset, limit = args.get("offset", 0), args.get("limit", 32)
            if type(offset) is not int or not 0 <= offset <= 512 or type(limit) is not int or not 1 <= limit <= 64:
                raise DeviceError("Invalid SIM contact page.")
            with self.lock:
                snapshot = self.snapshot()
                rows = self.records if snapshot["available"] else []
                return {"entries": deepcopy(rows[offset:offset + limit]), "offset": offset,
                        "more": offset + limit < len(rows), "total": len(rows), "sim_token": snapshot["sim_token"]}
        if method == "contacts.operation":
            with self.lock:
                op = self.operations.get(args.get("request_id"))
                if not op:
                    raise DeviceError("This contact operation is no longer retained; refresh the SIM before retrying.")
                return {"id": args["request_id"], **{k: deepcopy(v) for k, v in op.items() if k != "fingerprint"}}
        if method != "contacts.action":
            raise DeviceError("Unknown SIM contact operation.")
        action, rid = args.get("action"), args.get("request_id")
        if action not in ("refresh", "sd_list", "add", "import_preview", "import", "export") or not isinstance(rid, str) or not REQUEST_ID.fullmatch(rid):
            raise DeviceError("Invalid SIM contact action.")
        if action == "add":
            contact_name(args.get("name")); number(args.get("number"))
        if action == "import_preview" and (not isinstance(args.get("file_name"), str) or not VCARD_NAME.fullmatch(args["file_name"])):
            raise DeviceError("Choose a vCard in the SD contact-transfer folder.")
        fingerprint = digest(args)
        with self.lock:
            previous = self.operations.get(rid)
            if previous:
                if previous["fingerprint"] != fingerprint:
                    raise DeviceError("That request identifier already belongs to another contact action.")
                return {"accepted": True, "operation_id": rid}
            if action not in ("refresh", "sd_list"):
                if not self.identity or args.get("sim_token") != self.identity["token"] or boottime_ms() - self.identity_at > 5000:
                    raise DeviceError("The SIM identity changed or is stale; refresh contacts before continuing.")
            if self.jobs.full():
                raise DeviceError("Contact operations are busy; wait for the current action.")
            self.operations[rid] = {"fingerprint": fingerprint, "state": "queued", "message": "Waiting for the SIM contact service."}
            self.jobs.put_nowait((rid, dict(args)))
            self.revision += 1
            while len(self.operations) > 128:
                old = next((key for key, op in self.operations.items() if op["state"] in ("succeeded", "failed", "unknown")), None)
                if old is None:
                    break
                del self.operations[old]
        return {"accepted": True, "operation_id": rid}

    def outcome(self, rid, state, message, **extra):
        if rid is None:
            return
        with self.lock:
            self.operations[rid].update(state=state, message=message, **extra)
            self.revision += 1

    def observe(self, identity):
        with self.lock:
            changed = (self.identity or {}).get("token") != (identity or {}).get("token")
            self.identity, self.identity_at = identity, boottime_ms()
            if changed:
                self.records, self.preview = [], None
                self.status.update(available=False, can_add=False, capacity=0, used=0, free=0,
                                   status="Loading the SIM phonebook…" if identity else "SIM contacts unavailable; modem or SIM is not ready.")
                self.last_refresh = 0
                self.revision += 1
            # Read once for a new SIM. Explicit Refresh and successful writes
            # update it later; avoid rescanning hundreds of UIM records while
            # the user is gaming or on a call.
            if identity and not self.refresh_pending and self.last_refresh == 0:
                try:
                    self.jobs.put_nowait((None, {"action": "refresh"}))
                    self.refresh_pending = True
                except queue.Full:
                    pass

    def identity_loop(self):
        api = None
        try:
            while not self.stop.is_set():
                try:
                    if api is None:
                        api = self.api_factory()
                    identity = selected_identity(api)
                except Exception:
                    identity = None
                self.observe(identity)
                self.stop.wait(2)
        finally:
            close_api(api)

    def same(self, api, expected):
        if selected_identity(api)["token"] != expected["token"]:
            self.observe(None)
            raise DeviceError("The active SIM changed; no further contact operation was started.")

    def refresh(self, api, identity):
        result = self.helper(identity, "read")
        self.same(api, identity)
        rows = result.get("entries", [])
        if not isinstance(rows, list) or len(rows) > 512:
            raise DeviceError("The SIM phonebook exceeds its record bound.")
        contacts = [{"id": digest([identity["token"], r["file"], r["slot"]])[:32],
                     "name": clean(r.get("name", ""), 64), "number": clean(r.get("number", ""), 64),
                     "callable": r.get("callable") is True} for r in rows]
        contacts.sort(key=lambda row: (row["name"].casefold(), row["number"], row["id"]))
        with self.lock:
            if not self.identity or self.identity["token"] != identity["token"]:
                raise DeviceError("The SIM changed while contacts were loading.")
            self.records = contacts
            self.status.update({key: result[key] for key in ("can_add", "capacity", "used", "free", "status", "record_size")})
            self.status["available"] = True
            self.last_refresh = time.monotonic()
            self.revision += 1

    def sd_list(self):
        try:
            with self.sd_factory() as sd:
                names = sd.files()
            data = {"sd_available": True, "sd_files": names,
                    "sd_status": "Use .Diamond-contacts on the SD card for vCard import/export."}
        except Exception:
            data = {"sd_available": False, "sd_files": [],
                    "sd_status": "Insert a supported SD card with one data partition for contact transfer."}
        with self.lock:
            self.status.update(data)
            self.revision += 1
        return data

    def execute(self, api, rid, args):
        action = args["action"]
        self.outcome(rid, "running", "Reading the SIM or SD card…")
        if action == "sd_list":
            data = self.sd_list()
            self.outcome(rid, "succeeded" if data["sd_available"] else "failed", data["sd_status"])
            return
        identity = selected_identity(api)
        with self.lock:
            if not self.identity or identity["token"] != self.identity["token"]:
                raise DeviceError("The active SIM changed; refresh the contact list.")
            if action != "refresh" and args.get("sim_token") != identity["token"]:
                raise DeviceError("The active SIM changed; refresh before continuing.")
        if action == "refresh":
            self.refresh(api, identity)
            self.sd_list()
            self.outcome(rid, "succeeded", "SIM contacts refreshed.")
        elif action == "add":
            if not self.status["can_add"]:
                raise DeviceError("This SIM phonebook is read-only in this release.")
            self.helper(identity, "add", name=contact_name(args["name"]), number=number(args["number"]))
            self.same(api, identity)
            self.refresh(api, identity)
            self.outcome(rid, "succeeded", "Contact saved on the SIM.")
        elif action == "import_preview":
            self.refresh(api, identity)
            if not self.status["can_add"]:
                raise DeviceError("This SIM phonebook is read-only; importing would require unsupported metadata updates.")
            with self.sd_factory() as sd:
                rows = import_vcards(sd.read(args["file_name"]))
            seen = {(r["name"], r["number"]) for r in self.records}
            pending = []
            for row in rows:
                key = (row["name"], row["number"])
                if key not in seen:
                    encode_adn(row["name"], row["number"], self.status["record_size"])
                    pending.append(row); seen.add(key)
            if len(pending) > self.status["free"]:
                raise DeviceError("The SIM has too few free slots for this import; nothing was changed.")
            preview = {"id": uuid.uuid4().hex, "identity": identity["token"], "rows": pending,
                       "expires": time.monotonic() + 300}
            self.same(api, identity)
            with self.lock:
                self.preview = preview
            self.outcome(rid, "succeeded", f"Ready to add {len(pending)} contacts to the SIM; press Import to confirm.",
                         preview_id=preview["id"], count=len(pending), skipped=len(rows) - len(pending))
        elif action == "import":
            with self.lock:
                preview = self.preview
                if (not preview or args.get("preview_id") != preview["id"] or preview["identity"] != identity["token"]
                        or time.monotonic() > preview["expires"]):
                    raise DeviceError("The import preview expired or the SIM changed; preview the SD file again.")
                self.preview = None  # A failed/unknown import must be re-read, never replayed.
            self.refresh(api, identity)
            seen = {(r["name"], r["number"]) for r in self.records}
            rows = [row for row in preview["rows"] if (row["name"], row["number"]) not in seen]
            if rows:
                self.same(api, identity)
                result = self.helper(identity, "add_many", records=rows)
                completed = int(result["completed"])
            else:
                completed = 0
            self.same(api, identity)
            self.refresh(api, identity)
            self.outcome(rid, "succeeded", f"Saved {completed} contacts on the SIM.")
        elif action == "export":
            self.refresh(api, identity)
            data = export_vcards(self.records)
            name = "contacts-" + datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:8] + ".vcf"
            self.same(api, identity)
            with self.sd_factory(writable=True) as sd:
                sd.write(name, data)
            self.outcome(rid, "succeeded", "SIM contacts exported to the SD contact-transfer folder.", file_name=name)
            self.sd_list()

    def work(self):
        api = None
        try:
            while not self.stop.is_set():
                try:
                    rid, args = self.jobs.get(timeout=0.5)
                except queue.Empty:
                    continue
                try:
                    if api is None:
                        api = self.api_factory()
                    self.execute(api, rid, args)
                except ContactFailure as error:
                    self.outcome(rid, "unknown" if error.uncertain else "failed", str(error), completed=error.completed)
                    with self.lock:
                        self.status.update(available=False, can_add=False, status=str(error))
                        self.records, self.preview = [], None
                except DeviceError as error:
                    self.outcome(rid, "failed", str(error))
                    if rid is None:
                        with self.lock:
                            self.status.update(available=False, can_add=False, status=str(error))
                except Exception:
                    self.outcome(rid, "failed", "SIM/SD contact access is unavailable; no internal contact copy is used.")
                finally:
                    with self.lock:
                        if args["action"] == "refresh":
                            self.refresh_pending = False
                            self.last_refresh = time.monotonic()
                    self.jobs.task_done()
        finally:
            close_api(api)

    def start(self):
        for fn, name in ((self.identity_loop, "diamond-sim-identity"), (self.work, "diamond-sim-contacts")):
            threading.Thread(target=fn, name=name, daemon=True).start()
