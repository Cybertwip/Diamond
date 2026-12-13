#!/usr/bin/python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Root service broker. Only the trusted native GUI UID can issue operations."""
import argparse
import faulthandler
import json
import os
from pathlib import Path
import queue
import re
import signal
import tempfile
import threading
import time

from device_api import BusTransport, DeviceAPI, DeviceError, MM, MP, MODEM, empty_radio_status, bounded_integer

BUS = "org.diamond.Services1"
OBJECT = "/org/diamond/Services1"
RADIO_STATUS = Path("/run/diamond-radio-status")

# Keep the SIM state vocabulary shared with the device API.
from device_api import SIM_STATES, sim_status_label


def private_result(operation):
    """Never return arbitrary transport errors that might repeat a phone/SMS."""
    try:
        return {"ok": True, "result": operation()}
    except DeviceError as error:
        return {"ok": False, "error": str(error)}
    except Exception:
        return {"ok": False, "error": "The device service is unavailable or rejected this operation."}


class AsyncRequests:
    """One bounded legacy-operation worker; all replies return on GLib."""
    def __init__(self, api_factory, notify, post):
        self.api_factory, self.notify, self.post = api_factory, notify, post
        self.jobs = queue.Queue(maxsize=8)
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.work, name="diamond-device-requests", daemon=True)

    def submit(self, method, args, reply):
        try:
            self.jobs.put_nowait((method, args, reply))
        except queue.Full:
            self.post(reply, json.dumps({"ok": False, "error": "Device requests are busy; try again after they complete."}))

    def work(self):
        api = None
        while not self.stop.is_set():
            try:
                method, args, reply = self.jobs.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                if method.startswith(("notifications.", "inbox.", "messages.", "wifi.", "contacts.")):
                    response = private_result(lambda: self.notify.dispatch(method, args))
                else:
                    if api is None:
                        api = self.api_factory()
                    response = private_result(lambda: api.dispatch(method, args))
            except Exception:
                response = {"ok": False, "error": "The device service is unavailable."}
                api = None
            # A worker never invokes D-Bus reply callbacks on its own thread.
            self.post(reply, json.dumps(response, ensure_ascii=True))
            self.jobs.task_done()


def write_radio_status(path, status, *, boottime_ms=None):
    """Atomically publish only bounded, non-sensitive measurements.

    The dashboard checks CLOCK_BOOTTIME age (15 seconds), including suspend.
    A broker failure cannot leave old bars looking like a live measurement.
    This runs only in the root broker; native clients read the 0644 snapshot.
    """
    available = status.get("available") is True
    registered = available and status.get("registered") is True
    quality = status.get("quality")
    recent = available and status.get("recent") is True and type(quality) is int and 0 <= quality <= 100
    connected = status.get("wifi_connected") is True
    dbm = status.get("wifi_dbm")
    if not connected or type(dbm) is not int or not -127 <= dbm <= 0:
        dbm = None
    if boottime_ms is None:
        boottime_ms = time.clock_gettime_ns(time.CLOCK_BOOTTIME) // 1_000_000
    if type(boottime_ms) is not int or not 0 <= boottime_ms < 2**63:
        raise ValueError("Invalid radio snapshot timestamp")
    payload = (f"version=1\navailable={int(available)}\nregistered={int(registered)}\n"
               f"quality={quality if recent else 'unknown'}\nrecent={int(recent)}\n"
               f"wifi_connected={int(connected)}\nwifi_dbm={dbm if dbm is not None else 'unknown'}\n"
               f"updated_boottime_ms={boottime_ms}\n")
    path = Path(path)
    fd, temporary = tempfile.mkstemp(prefix="." + path.name + ".", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="ascii") as stream:
            os.fchmod(stream.fileno(), 0o644)
            stream.write(payload)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)



def registration_error(error, stage):
    """Expose an error category, never D-Bus reply text or modem inventory."""
    name = getattr(error, "get_dbus_name", None)
    try:
        name = name() if callable(name) else None
    except Exception:
        name = None
    # D-Bus and ModemManager's fixed error namespace are useful diagnostics;
    # restrict names to bounded static protocol identifiers, not message text.
    if not isinstance(name, str) or not re.fullmatch(
            r"(?:org\.freedesktop\.DBus\.Error|org\.freedesktop\.ModemManager1\.Error)(?:\.[A-Za-z_][A-Za-z0-9_]{0,63}){1,3}", name):
        name = None
    category = type(error).__name__
    if category not in ("DeviceError", "DBusException", "TimeoutError", "RuntimeError",
                        "TypeError", "ValueError", "AttributeError", "KeyError", "OSError"):
        category = "OtherError"
    return {"stage": stage, "error_class": category, "dbus_error": name}


class ModemRegistration:
    """One automatic enable and one home-network request per observed SIM.

    Calls are made on a dedicated private connection. Never try a PIN, switch
    radio bands, select a specific carrier, connect a data bearer or send SMS.
    A changed daemon or confirmed SIM change gets a fresh attempt budget.
    Unknown/denied registration and ambiguous operations are not retried.
    """
    def __init__(self):
        self.owner = None
        self.sim_path = None
        self.sim_fingerprint = None
        self.last_physical_presence = None
        self.enable_attempted = False
        self.register_attempted = False
        self.idle_since = None
        self.last_operation = None

    @staticmethod
    def current_owner(transport):
        owner = str(transport.call("org.freedesktop.DBus", "/org/freedesktop/DBus",
                                   "org.freedesktop.DBus", "GetNameOwner", MM, timeout=3))
        return owner if re.fullmatch(r":[0-9]+\.[0-9]+", owner) else None

    def observe(self, transport, now, presence=None):
        import hashlib

        presence = presence or {}
        physical = presence.get("sim_card_present")
        ready = physical is True and presence.get("sim_application_state") == "ready"
        result = {"state": "waiting-for-modem-manager"}
        try:
            owner = self.current_owner(transport)
            if owner is None:
                self.idle_since = None
                return result
        except Exception as error:
            self.idle_since = None
            return {**result, **registration_error(error, "resolve-owner")}
        if owner != self.owner:
            self.owner = owner
            self.sim_path = self.sim_fingerprint = self.last_physical_presence = None
            self.enable_attempted = self.register_attempted = False
            self.idle_since = None
            self.last_operation = None
        stage = "read-inventory"
        try:
            # Read the same ObjectManager inventory as the radio-status worker,
            # addressed directly to the already pinned unique owner. Inventory
            # reads are idempotent and may be retried on subsequent polls.
            objects = transport.call(owner, MP, "org.freedesktop.DBus.ObjectManager", "GetManagedObjects", timeout=6)
            stage = "validate-inventory"
            if not isinstance(objects, dict) or len(objects) > 512:
                return {"state": "invalid-modem-inventory", "stage": stage}
            if any(not isinstance(interfaces, dict) for interfaces in objects.values()):
                return {"state": "invalid-modem-inventory", "stage": stage}
            modems = [(str(path), interfaces) for path, interfaces in objects.items() if MODEM in interfaces]
            if len(modems) != 1:
                self.idle_since = None
                return {"state": "waiting-for-modem" if not modems else "multiple-modems", "modem_count": len(modems)}
            path, interfaces = modems[0]
            if not re.fullmatch(re.escape(MP) + r"/Modem/[0-9]+", path):
                return {"state": "invalid-modem-path"}
            props = interfaces[MODEM]
            radio = interfaces.get(MODEM + ".Modem3gpp", {})
            if not isinstance(props, dict) or not isinstance(radio, dict):
                return {"state": "invalid-modem-inventory", "stage": stage}
            state = bounded_integer(props.get("State"), -1, 11)
            lock = bounded_integer(props.get("UnlockRequired"), 0, 32)
            registration = bounded_integer(radio.get("RegistrationState"), 0, 32)
            sim = str(props.get("Sim", "/"))
            sim_present = bool(re.fullmatch(re.escape(MP) + r"/SIM/[0-9]+", sim))
            # PIN2 is a secondary credential, not a primary SIM PIN. The
            # ModemManager Enable API still enforces its own authorization and
            # modem security checks. Never send PIN/PUK or change SIM security.
            app_state = presence.get("sim_application_state")
            blocked = app_state in ("illegal", "pin1-blocked", "pin1-or-upin-pin-required", "puk1-or-upin-puk-required", "check-personalization-state")
            normal_enable_allowed = sim_present and physical is not False and not blocked and lock in (1, 3)
            sim_props = objects.get(sim, {}).get(MM + ".Sim", {}) if sim_present else {}
            # MM may omit SIM objects from its ObjectManager inventory. Query
            # the exact SIM object on the pinned owner, never another daemon.
            if sim_present and (not isinstance(sim_props, dict) or "SimIdentifier" not in sim_props or "Imsi" not in sim_props):
                try:
                    get_props = getattr(transport, "props", None)
                    if callable(get_props):
                        fetched = get_props(owner, sim, MM + ".Sim", timeout=1)
                        if isinstance(fetched, dict):
                            sim_props = fetched
                except Exception:
                    pass
            identity = sim_props.get("Imsi") if isinstance(sim_props, dict) else None
            iccid = sim_props.get("SimIdentifier") if isinstance(sim_props, dict) else None
            # Private in-memory fingerprint only. Never serialize an ICCID,
            # IMSI, SIM path or the fingerprint in a diagnostics file.
            fingerprint = (hashlib.sha256(iccid.encode()).digest()
                           if isinstance(iccid, str) and re.fullmatch(r"[0-9]{10,24}", iccid) else None)
            changed = (physical is True and self.last_physical_presence is False)
            if sim_present and physical is not False:
                if fingerprint is not None and self.sim_fingerprint is not None:
                    changed |= fingerprint != self.sim_fingerprint
                elif self.sim_path is not None:
                    changed |= sim != self.sim_path
                self.sim_path = sim
                if fingerprint is not None:
                    self.sim_fingerprint = fingerprint
            if type(physical) is bool:
                self.last_physical_presence = physical
            if changed:
                self.enable_attempted = self.register_attempted = False
                self.idle_since = None
                self.last_operation = None
            result = {"state": "observing", "modem_state": state, "unlock_required": lock,
                      "sim_present": sim_present, "registration_state": registration,
                      "sim_card_present": physical if type(physical) is bool else None,
                      "sim_application_state": presence.get("sim_application_state") if presence.get("sim_application_state") in SIM_STATES else "unknown",
                      "normal_enable_allowed": normal_enable_allowed,
                      "sim_status_label": sim_status_label(presence, lock),
                      "sim_identity_reported": bool(identity) if isinstance(identity, str) else None,
                      "voice_supported": MODEM + ".Voice" in interfaces,
                      "sms_supported": MODEM + ".Messaging" in interfaces}
            if physical is False:
                result["state"] = "sim-missing-or-locked"
                self.idle_since = None
            elif app_state == "illegal":
                result["state"] = "sim-rejected"
                self.idle_since = None
            elif registration == 3:
                result["state"] = "registration-denied"
                self.idle_since = None
            elif app_state == "check-personalization-state":
                result["state"] = "waiting-for-sim-initialization"
                self.idle_since = None
            elif blocked:
                result["state"] = "sim-missing-or-locked"
                self.idle_since = None
            elif state in (8, 9, 10, 11):
                result["state"] = "registered"
                self.idle_since = None
            elif state == -1:
                result["state"] = "modem-failed"
                result["failed_reason"] = bounded_integer(props.get("StateFailedReason"), 0, 32)
            elif not normal_enable_allowed:
                result["state"] = "sim-missing-or-locked"
                self.idle_since = None
            elif state == 3:
                self.idle_since = None
                if not self.enable_attempted:
                    stage = "verify-enable-owner"
                    if self.current_owner(transport) != owner:
                        return {**result, "state": "modem-owner-changed"}
                    # Mark before issuing the command: timeout is ambiguous.
                    self.enable_attempted = True
                    try:
                        transport.call(owner, path, MODEM, "Enable", True, timeout=30)
                        result["state"] = "enable-requested"
                        self.last_operation = {"operation": "enable", "result": "acknowledged"}
                    except Exception as error:
                        result["state"] = "enable-failed-or-unconfirmed"
                        self.last_operation = {"operation": "enable", "result": "failed-or-unconfirmed", **registration_error(error, "enable")}
                else:
                    result["state"] = "enable-already-attempted"
            elif ((state == 6 and registration == 0) or (state == 7 and registration == 2 and ready)) and MODEM + ".Modem3gpp" in interfaces:
                # Enable already initiates automatic registration. Give a
                # physically ready SIM one explicit home-network request after
                # a sustained search; do not force one on a locked/unready SIM.
                if physical is True and not ready:
                    self.idle_since = None
                    return {**result, "state": "waiting-for-sim-initialization"}
                if self.idle_since is None:
                    self.idle_since = now
                delay = 60 if state == 7 else 15
                if not self.register_attempted and now - self.idle_since >= delay:
                    stage = "verify-registration-owner"
                    if self.current_owner(transport) != owner:
                        self.idle_since = None
                        return {**result, "state": "modem-owner-changed"}
                    self.register_attempted = True
                    try:
                        transport.call(owner, path, MODEM + ".Modem3gpp", "Register", "", timeout=90)
                        result["state"] = "home-registration-requested"
                        self.last_operation = {"operation": "register", "result": "acknowledged"}
                    except Exception as error:
                        result["state"] = "home-registration-failed-or-unconfirmed"
                        self.last_operation = {"operation": "register", "result": "failed-or-unconfirmed", **registration_error(error, "register")}
                else:
                    result["state"] = ("searching" if state == 7 else "waiting-for-registration") if not self.register_attempted else "registration-already-attempted"
            else:
                self.idle_since = None
                result["state"] = "registration-denied" if registration == 3 else "searching" if state == 7 else "observing"
            return result
        except Exception as error:
            self.idle_since = None
            return {"state": "modem-inventory-unavailable" if stage in ("read-inventory", "validate-inventory") else "modem-owner-unavailable",
                    **registration_error(error, stage)}

    def step(self, transport, now, presence=None):
        result = self.observe(transport, now, presence)
        return {**result, "enable_attempted": self.enable_attempted,
                "register_attempted": self.register_attempted,
                "last_operation": self.last_operation}


def write_registration_status(path, status):
    """Private, atomic status without subscriber, operator or device IDs."""
    path = Path(path)
    fd, temporary = tempfile.mkstemp(prefix=".modem-registration-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="ascii") as stream:
            os.fchmod(stream.fileno(), 0o600)
            json.dump(dict(status, updated_boottime_ms=time.clock_gettime_ns(time.CLOCK_BOOTTIME) // 1_000_000), stream)
            stream.write("\n")
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def sample_sim_presence():
    """Read only physical UIM presence, via the existing board-bound QMI proxy.

    This does not select, reset, unlock or otherwise modify a SIM. Avoid an
    extra card query on the main D-Bus event loop or the signal worker.
    """
    try:
        from sim_prepare import endpoint, parse_status, qmi
        primary, cards = parse_status(qmi(endpoint(), "--uim-get-card-status"))
        states = [card.get("state") for card in cards.values()]
        present = True if "present" in states else False if states and all(v == "absent" for v in states) else None
        app = (cards.get(primary[0], {}).get("apps", {}).get(primary[1], {})
               if isinstance(primary, tuple) and len(primary) == 2 else {})
        state = app.get("state")
        return {"card_present": present, "application_state": state if state in SIM_STATES else "unknown"}
    except Exception:
        return {"card_present": None, "application_state": "unknown"}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--daemon", action="store_true", required=True)
    p.parse_args()
    if os.getuid() != 0 or os.geteuid() != 0:
        raise SystemExit("The Diamond service broker must run as root, without setuid.")
    # Native SIGABRT bypasses Python exception handlers; preserve thread
    # stacks in the supervisor's private log, without printing arguments.
    faulthandler.enable(all_threads=True)
    print("Diamond broker: loading runtime dependencies", flush=True)
    import dbus
    import dbus.service
    from dbus.mainloop import NULL_MAIN_LOOP
    from dbus.mainloop.glib import DBusGMainLoop, threads_init
    from gi.repository import GLib
    from notifications import Inbox, NotificationBackend, PrivateServer, UnavailableBackend
    from wifi_service import WifiBackend, ServiceRouter
    from sim_contacts import ContactsBackend
    os.umask(0o077)
    threads_init()
    # Only the exported object/signal connection belongs to GLib. Worker
    # connections issue synchronous requests and must not attach themselves
    # to the same default GLib context while another thread dispatches it.
    bus = dbus.SystemBus(private=True, mainloop=DBusGMainLoop())
    loop = GLib.MainLoop()
    # Each worker owns a separate connection and DeviceAPI cache. Long SMS or
    # Wi-Fi operations cannot hold the signal loop or notification collector.
    contacts_ref = [None]
    def contact_name(number):
        return contacts_ref[0].resolve(number) if contacts_ref[0] is not None else ""
    def api_factory():
        return DeviceAPI(BusTransport(dbus.SystemBus(private=True, mainloop=NULL_MAIN_LOOP)),
                         contact_resolver=contact_name)
    contacts = ContactsBackend(api_factory)
    contacts_ref[0] = contacts
    try:
        inbox = Inbox(Path("/run/diamond-data/system"))
        notifications = NotificationBackend(inbox, api_factory, contact_resolver=contact_name)
    except Exception as error:
        print("Diamond broker: private inbox unavailable (" + type(error).__name__ + "); preserving messages", flush=True)
        inbox = None
        notifications = UnavailableBackend()
    wifi = WifiBackend(api_factory)
    router = ServiceRouter(notifications, wifi, contacts, identity_api_factory=api_factory)
    server = PrivateServer(router)
    def post(callback, value):
        def complete():
            try:
                callback(value)
            except Exception:
                pass  # The client may have exited; never print private replies.
            return False
        GLib.idle_add(complete)
    requests = AsyncRequests(api_factory, router, post)

    class Broker(dbus.service.Object):
        @dbus.service.method(BUS, in_signature="ss", out_signature="s", sender_keyword="sender",
                             async_callbacks=("reply", "failed"))
        def Request(self, method, payload, sender=None, reply=None, failed=None):
            if sender is None or int(bus.get_unix_user(sender)) not in (0, 1000):
                raise dbus.exceptions.DBusException("Native Diamond application identity required.",
                                                    name=BUS + ".AccessDenied")
            if len(method) > 32 or len(payload.encode("utf-8")) > 8192:
                reply(json.dumps({"ok": False, "error": "Request is too large."}))
                return
            try:
                args = json.loads(payload)
            except (ValueError, RecursionError):
                reply(json.dumps({"ok": False, "error": "Invalid device request."}))
                return
            requests.submit(str(method), args, reply)

    print("Diamond broker: acquiring system bus name", flush=True)
    name = dbus.service.BusName(BUS, bus=bus, do_not_queue=True)
    broker = Broker(name, OBJECT)
    ready = Path("/run/diamond-services/broker-ready")
    ready.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
    write_radio_status(RADIO_STATUS, empty_radio_status())
    def changed(*_args, **_kwargs):
        notifications.wake.set()
    # Signals accelerate reception; one-second reconciliation also repairs
    # missed signals, ModemManager restarts, and multipart completion.
    signal_matches = []
    # Do not install an owner-dependent subscription to a service which
    # may be absent or crash during startup. Reconciliation handles radio
    # events; the bus daemon's owner signal only accelerates recovery.
    for options in ({"signal_name": "NameOwnerChanged",
                    "dbus_interface": "org.freedesktop.DBus", "arg0": MM},):
        try:
            signal_matches.append(bus.add_signal_receiver(changed, **options))
        except dbus.DBusException as error:
            # Periodic reconciliation is authoritative even if the modem
            # has not yet claimed its name. Never exit the entire broker.
            print("Diamond broker: optional signal subscription unavailable (" +
                  type(error).__name__ + "); polling remains active", flush=True)
    for label, start in (("private socket", server.start), ("notifications", notifications.start),
                         ("Wi-Fi", wifi.start), ("contacts", contacts.start), ("requests", requests.thread.start)):
        print("Diamond broker: starting " + label, flush=True)
        start()
    ready.write_text(str(os.getpid()) + "\n")
    print("Diamond broker: D-Bus and private socket ready; radio workers running", flush=True)

    def radio_worker():
        api = None
        while not requests.stop.is_set():
            sampled_at = time.clock_gettime_ns(time.CLOCK_BOOTTIME) // 1_000_000
            try:
                if api is None:
                    api = api_factory()
                write_radio_status(RADIO_STATUS, api.radio_status(), boottime_ms=sampled_at)
            except Exception:
                RADIO_STATUS.unlink(missing_ok=True)
            if api is not None and inbox is None:
                try:
                    from device_api import MODEM
                    _, interfaces = api.modem()
                    count = 0
                    for path in list(interfaces.get(MODEM + ".Voice", {}).get("Calls", []))[:16]:
                        props = api.t.props(MM, str(path), MM + ".Call", timeout=1)
                        if int(props.get("State", 0)) not in (0, 7):
                            count += 1
                    Path("/run/diamond-call-active").write_text(str(count) + "\n")
                except Exception:
                    Path("/run/diamond-call-active").unlink(missing_ok=True)
            requests.stop.wait(3)
    threading.Thread(target=radio_worker, name="diamond-radio-status", daemon=True).start()

    def sim_presence_worker():
        while not requests.stop.is_set():
            try:
                status = sample_sim_presence()
                write_registration_status("/run/diagnostics/sim-presence.json", status)
            except Exception:
                pass  # A missing or stale sample is explicitly unknown.
            requests.stop.wait(15)
    threading.Thread(target=sim_presence_worker, name="diamond-sim-presence", daemon=True).start()

    def registration_worker():
        policy = ModemRegistration()
        registration_api = None
        while not requests.stop.is_set():
            try:
                if registration_api is None:
                    registration_api = api_factory()
                status = policy.step(registration_api.t, time.monotonic(), registration_api.sim_presence())
                write_registration_status("/run/diagnostics/modem-registration.json", status)
            except Exception:
                # The registration attempt budget survives transient bus errors.
                # A diagnostic failure must not stop the rest of the broker.
                pass
            requests.stop.wait(3)
    threading.Thread(target=registration_worker, name="diamond-modem-registration", daemon=True).start()

    def call_indicator():
        if inbox is None:
            return True  # The background radio worker handles this fallback.
        try:
            with inbox.lock:
                count = len(inbox.calls) if time.clock_gettime_ns(time.CLOCK_BOOTTIME) // 1_000_000 - inbox.sampled_at <= 5000 else 0
            Path("/run/diamond-call-active").write_text(str(count) + "\n")
        except Exception:
            Path("/run/diamond-call-active").unlink(missing_ok=True)
        return True
    GLib.timeout_add_seconds(3, call_indicator)
    for sig in (signal.SIGTERM, signal.SIGINT):
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, lambda: (loop.quit(), False)[1])
    try:
        loop.run()
    finally:
        requests.stop.set()
        notifications.stop.set()
        notifications.wake.set()
        wifi.stop.set()
        wifi.wake.set()
        contacts.stop.set()
        contacts.wake.set()
        server.close()
        for match in signal_matches:
            match.remove()
        ready.unlink(missing_ok=True)
        RADIO_STATUS.unlink(missing_ok=True)
        Path("/run/diamond-call-active").unlink(missing_ok=True)
        broker.remove_from_connection()


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        # Record the startup failure type and stage, not private request data.
        import traceback
        print("Diamond broker startup/runtime failure: " + type(error).__name__, flush=True)
        for frame in traceback.extract_tb(error.__traceback__):
            print(f"  {Path(frame.filename).name}:{frame.lineno} in {frame.name}", flush=True)
        raise SystemExit(1) from None
