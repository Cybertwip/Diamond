#!/usr/bin/python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Root service broker. Only the trusted native GUI UID can issue operations."""
import argparse
import faulthandler
import json
import os
from pathlib import Path
import queue
import signal
import tempfile
import threading
import time

from device_api import BusTransport, DeviceAPI, DeviceError, MM, empty_radio_status

BUS = "org.diamond.Services1"
OBJECT = "/org/diamond/Services1"
RADIO_STATUS = Path("/run/mixos-radio-status")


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
        inbox = Inbox(Path("/run/mixos-data/system"))
        notifications = NotificationBackend(inbox, api_factory, contact_resolver=contact_name)
    except Exception as error:
        print("Diamond broker: private inbox unavailable (" + type(error).__name__ + "); preserving messages", flush=True)
        inbox = None
        notifications = UnavailableBackend()
    wifi = WifiBackend(api_factory)
    router = ServiceRouter(notifications, wifi, contacts)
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
    ready = Path("/run/mixos-services/broker-ready")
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
                    Path("/run/mixos-call-active").write_text(str(count) + "\n")
                except Exception:
                    Path("/run/mixos-call-active").unlink(missing_ok=True)
            requests.stop.wait(3)
    threading.Thread(target=radio_worker, name="diamond-radio-status", daemon=True).start()

    def call_indicator():
        if inbox is None:
            return True  # The background radio worker handles this fallback.
        try:
            with inbox.lock:
                count = len(inbox.calls) if time.clock_gettime_ns(time.CLOCK_BOOTTIME) // 1_000_000 - inbox.sampled_at <= 5000 else 0
            Path("/run/mixos-call-active").write_text(str(count) + "\n")
        except Exception:
            Path("/run/mixos-call-active").unlink(missing_ok=True)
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
        Path("/run/mixos-call-active").unlink(missing_ok=True)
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
