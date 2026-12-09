#!/usr/bin/python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Root service broker. Only the trusted native GUI UID can issue operations."""
import argparse
import json
import os
from pathlib import Path
import signal

from device_api import BusTransport, DeviceAPI, DeviceError, text

BUS = "org.diamond.Services1"
OBJECT = "/org/diamond/Services1"


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--daemon", action="store_true", required=True)
    p.parse_args()
    if os.getuid() != 0 or os.geteuid() != 0:
        raise SystemExit("The Diamond service broker must run as root, without setuid.")
    import dbus
    import dbus.service
    from dbus.mainloop.glib import DBusGMainLoop
    from gi.repository import GLib
    DBusGMainLoop(set_as_default=True)
    bus = dbus.SystemBus()
    api = DeviceAPI(BusTransport(bus))
    loop = GLib.MainLoop()

    class Broker(dbus.service.Object):
        @dbus.service.method(BUS, in_signature="ss", out_signature="s", sender_keyword="sender")
        def Request(self, method, payload, sender=None):
            if sender is None or int(bus.get_unix_user(sender)) not in (0, 1000):
                raise dbus.exceptions.DBusException("Native Diamond application identity required.",
                                                    name=BUS + ".AccessDenied")
            if len(method) > 32 or len(payload.encode("utf-8")) > 8192:
                return json.dumps({"ok": False, "error": "Request is too large."})
            try:
                result = api.dispatch(str(method), json.loads(payload))
                return json.dumps({"ok": True, "result": result}, ensure_ascii=True)
            except Exception as e:
                # No request arguments, passwords, PINs, message bodies or
                # phone numbers go into service logs.
                return json.dumps({"ok": False, "error": text(e)}, ensure_ascii=True)

    name = dbus.service.BusName(BUS, bus=bus, do_not_queue=True)
    broker = Broker(name, OBJECT)
    ready = Path("/run/mixos-services/broker-ready")
    ready.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
    ready.write_text(str(os.getpid()) + "\n")
    attempts = 0

    def restore():
        nonlocal attempts
        attempts += 1
        try:
            api.restore_network()
            return False
        except Exception:
            return attempts < 30  # bounded cold-radio startup, no noisy loop

    GLib.timeout_add_seconds(2, restore)
    def call_indicator():
        try:
            _, interfaces = api.modem()
            from device_api import MODEM, MM
            count = 0
            for path in list(interfaces.get(MODEM + ".Voice", {}).get("Calls", []))[:16]:
                props = api.t.props(MM, str(path), MM + ".Call")
                if int(props.get("State", 0)) not in (0, 7): count += 1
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
        ready.unlink(missing_ok=True)
        Path("/run/mixos-call-active").unlink(missing_ok=True)
        broker.remove_from_connection()


if __name__ == "__main__":
    main()
