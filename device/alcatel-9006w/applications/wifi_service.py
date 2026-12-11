# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Nonblocking native Wi-Fi panel adapter; one owner of saved network state."""
from collections import OrderedDict
import json
import queue
import threading
import uuid

from device_api import DeviceError, wifi_config
from notifications import REQUEST_ID, boottime_ms, close_api, digest


class WifiBackend:
    def __init__(self, api_factory):
        self.api_factory = api_factory
        self.lock = threading.RLock()
        self.stop, self.wake = threading.Event(), threading.Event()
        self.jobs = queue.Queue(maxsize=4)
        self.epoch, self.revision = uuid.uuid4().hex, 1
        self.operations = OrderedDict()
        self.status = {"available": False, "state": "unavailable", "scanning": False,
                       "networks": [], "addresses": [], "interface": "", "updated_boottime_ms": 0}

    def snapshot(self):
        with self.lock:
            return {"version": 1, "epoch": self.epoch, "revision": self.revision,
                    **json.loads(json.dumps(self.status)),
                    "operations": [{"id": rid, "state": op["state"], "message": op["message"]}
                                   for rid, op in list(self.operations.items())[-16:][::-1]]}

    def dispatch(self, method, args):
        if not isinstance(args, dict) or len(args) > 8:
            raise DeviceError("Invalid Wi-Fi request.")
        if method == "wifi.snapshot":
            return self.snapshot()
        if method == "wifi.operation":
            with self.lock:
                op = self.operations.get(args.get("request_id"))
                if not op:
                    raise DeviceError("This Wi-Fi operation is no longer retained; check current Wi-Fi state.")
                return {"id": args["request_id"], "state": op["state"], "message": op["message"]}
        if method in ("wifi.scan", "wifi.connect", "wifi.disconnect", "wifi.forget"):
            # Compatibility for the original native Network client.
            args = {**args, "action": method.split(".")[1], "request_id": uuid.uuid4().hex}
        elif method != "wifi.action":
            raise DeviceError("Unknown Wi-Fi operation.")
        action, rid = args.get("action"), args.get("request_id")
        if action not in ("scan", "connect", "disconnect", "forget") or not isinstance(rid, str) or not REQUEST_ID.fullmatch(rid):
            raise DeviceError("Invalid Wi-Fi action or request identifier.")
        if action == "connect":
            wifi_config(args.get("ssid_hex"), args.get("security"), args.get("password", ""))
        fingerprint = digest(args)
        with self.lock:
            previous = self.operations.get(rid)
            if previous:
                if previous["fingerprint"] != fingerprint:
                    raise DeviceError("That request identifier already belongs to a different Wi-Fi action.")
                return {"accepted": True, "operation_id": rid}
            if self.jobs.full():
                raise DeviceError("Wi-Fi actions are busy; wait for the current operation.")
            self.operations[rid] = {"fingerprint": fingerprint, "state": "queued", "message": "Waiting for Wi-Fi."}
            self.jobs.put_nowait((rid, action, dict(args)))
            self.revision += 1
            while len(self.operations) > 128:
                old = next((key for key, value in self.operations.items() if value["state"] in ("succeeded", "failed")), None)
                if old is None:
                    break
                del self.operations[old]
        return {"accepted": True, "operation_id": rid}

    def outcome(self, rid, state, message):
        with self.lock:
            self.operations[rid].update(state=state, message=message)
            self.revision += 1

    def execute(self, api, rid, action, args):
        self.outcome(rid, "running", "Waiting for Wi-Fi.")
        try:
            api.dispatch("wifi." + action, {key: args[key] for key in ("ssid_hex", "security", "password") if key in args})
        except DeviceError as error:
            # DeviceError carries application-authored validation/readiness messages.
            self.outcome(rid, "failed", str(error))
        except Exception:
            # Supplicant transport errors may repeat an SSID/PSK. Never export them.
            self.outcome(rid, "failed", "Wi-Fi driver rejected the request. See wpa_supplicant.log.")
        else:
            message = {"scan": "Scan requested; networks update when it completes.",
                       "connect": "Connection requested; association and address status update below.",
                       "disconnect": "Wi-Fi disconnected.", "forget": "Saved Wi-Fi network forgotten."}[action]
            self.outcome(rid, "succeeded", message)
        self.wake.set()

    def start(self):
        for target, name in ((self.poll_loop, "diamond-wifi-status"), (self.action_loop, "diamond-wifi-actions")):
            threading.Thread(target=target, name=name, daemon=True).start()

    def action_loop(self):
        api, restored, attempts = None, False, 0
        try:
            while not self.stop.is_set():
                try:
                    job = self.jobs.get(timeout=2)
                except queue.Empty:
                    job = None
                if self.stop.is_set():
                    return
                try:
                    if api is None:
                        api = self.api_factory()
                    if job:
                        self.execute(api, *job)
                        # A user's connect/forget decision replaces boot restore.
                        if job[1] in ("connect", "forget", "disconnect"):
                            restored = True
                    elif not restored and attempts < 30:
                        attempts += 1
                        restored = api.restore_network()
                except Exception:
                    if job:
                        self.outcome(job[0], "failed", "Wi-Fi service is unavailable.")
                    # Retain the API's owned-network map across temporary bus
                    # failures; no new owner silently leaves old profiles active.
                finally:
                    if job:
                        self.jobs.task_done()
        finally:
            close_api(api)

    def poll_loop(self):
        api = None
        try:
            while not self.stop.is_set():
                self.wake.clear()
                stamp = boottime_ms()
                try:
                    if api is None:
                        api = self.api_factory()
                    status = api.network_status()
                except Exception as error:
                    status = {"available": False, "state": "unavailable", "scanning": False,
                              "networks": [], "addresses": [], "interface": "",
                              "message": str(error) if isinstance(error, DeviceError) else "Wi-Fi driver is unavailable. See wpa_supplicant.log."}
                with self.lock:
                    self.status = {**status, "updated_boottime_ms": stamp}
                    self.revision += 1
                self.wake.wait(2)
        finally:
            close_api(api)


class ServiceRouter:
    def __init__(self, notifications, wifi, contacts=None, *, identity_api_factory=None):
        self.notifications, self.wifi, self.contacts = notifications, wifi, contacts
        self.identity_api_factory = identity_api_factory

    def dispatch(self, method, args):
        if method == "device.identity":
            if not isinstance(args, dict) or args:
                raise DeviceError("Invalid device identity request.")
            if self.identity_api_factory is None:
                return {"imei": None}
            api = None
            try:
                api = self.identity_api_factory()
                return api.device_identity()
            except Exception:
                return {"imei": None}
            finally:
                close_api(api)
        if method.startswith("contacts."):
            if self.contacts is None:
                raise DeviceError("SIM contacts are unavailable.")
            return self.contacts.dispatch(method, args)
        return (self.wifi if method.startswith("wifi.") else self.notifications).dispatch(method, args)
