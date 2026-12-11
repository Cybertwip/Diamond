# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Bounded operations on the actual supplicant and ModemManager D-Bus APIs.

Only services.py imports this as root. The graphical clients call the narrow
Diamond broker, never a root shell or arbitrary service/path/method supplied by
a client. Missing radios, SIMs, firmware and audio routes are reported as such.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time

MM = "org.freedesktop.ModemManager1"
MP = "/org/freedesktop/ModemManager1"
MODEM = MM + ".Modem"
WPA = "fi.w1.wpa_supplicant1"
WP = "/fi/w1/wpa_supplicant1"
WI = WPA + ".Interface"
PROPS = "org.freedesktop.DBus.Properties"
STATES = {-1: "failed", 0: "unknown", 1: "initializing", 2: "SIM locked",
          3: "disabled", 4: "disabling", 5: "enabling", 6: "enabled",
          7: "searching", 8: "registered", 9: "disconnecting",
          10: "connecting", 11: "connected"}
CALL_STATES = {0: "unknown", 1: "dialing", 2: "ringing out", 3: "ringing in",
               4: "active", 5: "held", 6: "waiting", 7: "terminated"}


class DeviceError(Exception):
    pass


def text(value, limit=512):
    value = str(value)
    return "".join(c for c in value if c >= " " or c in "\n\t")[:limit]


def bounded_integer(value, minimum, maximum):
    # dbus integer wrappers inherit int; strings/floats and Python booleans
    # are not measurements. Keep unavailable values distinct from zero.
    if isinstance(value, int) and not isinstance(value, bool) and minimum <= value <= maximum:
        return int(value)
    return None


def empty_radio_status():
    return {"available": False, "registered": False, "quality": None, "recent": False,
            "wifi_connected": False, "wifi_dbm": None}


def number(value):
    if not isinstance(value, str) or not re.fullmatch(r"\+?[0-9*#]{1,32}", value):
        raise DeviceError("Enter a phone number using digits, +, * and #.")
    return value


def ssid_bytes(value):
    if not isinstance(value, str) or not re.fullmatch(r"(?:[0-9a-fA-F]{2}){1,32}", value):
        raise DeviceError("The network SSID must contain 1 to 32 bytes.")
    return bytes.fromhex(value)


def wifi_config(ssid_hex, security, password):
    ssid = ssid_bytes(ssid_hex)
    if security == "open":
        if password:
            raise DeviceError("An open network does not take a password.")
        return {"ssid": ssid.hex(), "key_mgmt": "NONE"}
    if security != "wpa-psk":
        raise DeviceError("This interface supports open and WPA/WPA2 personal networks. This network needs another authentication method.")
    if not isinstance(password, str):
        raise DeviceError("Invalid Wi-Fi password.")
    if re.fullmatch(r"[0-9a-fA-F]{64}", password):
        psk = password.lower()
    elif 8 <= len(password.encode("utf-8")) <= 63 and all(32 <= ord(c) <= 126 for c in password):
        psk = hashlib.pbkdf2_hmac("sha1", password.encode("ascii"), ssid, 4096, 32).hex()
    else:
        raise DeviceError("WPA/WPA2 needs 8–63 ASCII characters or a 64-digit hexadecimal PSK.")
    return {"ssid": ssid.hex(), "key_mgmt": "WPA-PSK", "psk": psk}


class BusTransport:
    """Typed D-Bus boundary; injected by tests so they never use real hardware."""
    def __init__(self, bus):
        import dbus
        self.dbus, self.bus = dbus, bus

    def call(self, service, path, interface, method, *args, timeout=12):
        # Resolve only an already-owned name. Proxying an absent well-known
        # name can invoke D-Bus StartServiceByName, whose Debian setuid launch
        # helper is intentionally unavailable in the nosuid application root.
        destination = service
        # Registration already resolves and pins the unique owner. Do not
        # run another name-owner lookup for that connection name; a vanished
        # owner must fail the call, never redirect it to a replacement daemon.
        if service != "org.freedesktop.DBus" and not service.startswith(":"):
            try:
                destination = str(self.bus.get_name_owner(service))
            except Exception:
                if service == WPA:
                    raise DeviceError("Wi-Fi service is not running; inspect supplicant startup in Diagnostics.") from None
                if service == MM:
                    raise DeviceError("Modem service is not running; inspect modem and PolicyKit startup in Diagnostics.") from None
                raise DeviceError("The requested device service is not running.") from None
        obj = self.bus.get_object(destination, path, introspect=False)
        return obj.get_dbus_method(method, interface)(*args, timeout=timeout)

    def props(self, service, path, interface, *, timeout=12):
        return self.call(service, path, PROPS, "GetAll", interface, timeout=timeout)

    def objects(self, *, timeout=12):
        return self.call(MM, MP, "org.freedesktop.DBus.ObjectManager", "GetManagedObjects", timeout=timeout)

    def dictionary(self, values):
        return self.dbus.Dictionary(values, signature="sv")

    def byte_array(self, value):
        return self.dbus.ByteArray(value)

    def object_path(self, value):
        return self.dbus.ObjectPath(value)


class DeviceAPI:
    def __init__(self, transport, *, state=Path("/run/mixos-data/system"),
                 sys=Path("/sys"), run=Path("/run"), proc=Path("/proc"), contact_resolver=None):
        self.t = transport
        self.state, self.sys, self.run, self.proc = map(Path, (state, sys, run, proc))
        self._wifi_path = None
        self._owned_networks = {}
        self._managed, self._managed_at = {}, 0
        self.contact_resolver = contact_resolver

    def objects(self, refresh=False):
        if refresh or time.monotonic() - self._managed_at > 1:
            result = self.t.objects()
            if len(result) > 512:
                raise DeviceError("The modem service returned too many objects.")
            self._managed, self._managed_at = result, time.monotonic()
        return self._managed

    def modem(self):
        matches = [(str(p), v) for p, v in self.objects().items() if MODEM in v]
        if len(matches) != 1:
            raise DeviceError("No modem is available. Check firmware and remoteproc in Diagnostics." if not matches else
                              "More than one modem is present; automatic selection is disabled.")
        return matches[0]

    def wifi(self, *, timeout=12):
        paths = self.t.props(WPA, WP, WPA, timeout=timeout).get("Interfaces", [])
        if len(paths) != 1:
            raise DeviceError("Wi-Fi is not available yet. Check WCNSS firmware and calibration in Diagnostics." if not paths else
                              "More than one Wi-Fi interface is active; automatic selection is disabled.")
        self._wifi_path = str(paths[0])
        return self._wifi_path

    def _read(self, path, maximum=8192):
        try:
            with Path(path).open("r") as f:
                return f.read(maximum).strip()
        except OSError:
            return ""

    def battery(self):
        result = []
        for p in sorted((self.sys / "class/power_supply").glob("*"))[:8]:
            values = {}
            for name in ("type", "status", "present", "online", "voltage_now", "capacity",
                         "health", "device/battery_id_ohms", "device/battery_id_microvolts",
                         "device/boot_reasons", "device/ps_hold_control"):
                value = self._read(p / name, 256)
                if value:
                    values[name.removeprefix("device/")] = value
            if values:
                result.append({"name": p.name, **values})
        return result

    def radio_status(self):
        """Small read-only topbar snapshot; no scans, calls, SMS or addresses.

        Each bus read has a one-second deadline and the two radios fail
        independently. Only ModemManager's recent SignalQuality is exported;
        Wi-Fi RSSI comes from SignalPoll on the current completed connection,
        not an old BSS scan-cache entry.
        """
        result = empty_radio_status()
        try:
            objects = self.t.objects(timeout=1)
            if len(objects) > 512:
                raise DeviceError("Too many modem objects")
            matches = [interfaces[MODEM] for interfaces in objects.values() if MODEM in interfaces]
            if len(matches) == 1:
                modem = matches[0]
                result["available"] = True
                # MM_MODEM_STATE_REGISTERED through CONNECTED. A powered
                # modem that is merely enabled/searching is not registered.
                state = bounded_integer(modem.get("State"), -1, 11)
                result["registered"] = state in (8, 9, 10, 11)
                signal = modem.get("SignalQuality")
                if isinstance(signal, (tuple, list)) and len(signal) == 2:
                    quality = bounded_integer(signal[0], 0, 100)
                    recent = isinstance(signal[1], int) and signal[1] == 1
                    if quality is not None and recent:
                        result["quality"], result["recent"] = quality, True
        except Exception:
            pass
        try:
            paths = self.t.props(WPA, WP, WPA, timeout=1).get("Interfaces", [])
            if len(paths) != 1:
                return result
            path = str(paths[0])
            props = self.t.props(WPA, path, WI, timeout=1)
            if str(props.get("State", "")) != "completed" or str(props.get("CurrentBSS", "/")) == "/":
                return result
            result["wifi_connected"] = True
            measured = self.t.call(WPA, path, WI, "SignalPoll", timeout=1)
            result["wifi_dbm"] = bounded_integer(measured.get("rssi"), -127, 0)
        except Exception:
            pass
        return result

    def network_status(self):
        path = self.wifi(timeout=1)
        props = self.t.props(WPA, path, WI, timeout=1)
        deadline = time.monotonic() + 2
        bsss, seen = [], {}
        current_bss = str(props.get("CurrentBSS", "/"))
        for bp in list(props.get("BSSs", []))[:128]:
            if time.monotonic() >= deadline:
                break
            try:
                b = self.t.props(WPA, str(bp), WPA + ".BSS", timeout=1)
                ssid = bytes(b.get("SSID", []))
                if not 1 <= len(ssid) <= 32:
                    continue
                key_mgmt = list(b.get("RSN", {}).get("KeyMgmt", [])) + list(b.get("WPA", {}).get("KeyMgmt", []))
                if any(str(k) in ("wpa-psk", "wpa-ft-psk", "wpa-psk-sha256") for k in key_mgmt):
                    security = "wpa-psk"
                elif not b.get("Privacy", False) and not key_mgmt:
                    security = "open"
                else:
                    security = "unsupported"
                key = (ssid, security)
                connected = str(bp) == current_bss and str(props.get("State")) == "completed"
                signal = bounded_integer(b.get("Signal"), -127, 0)
                if signal is None:
                    continue
                if key in seen:
                    previous = bsss[seen[key]]
                    previous["connected"] |= connected
                    previous["signal_dbm"] = max(previous["signal_dbm"], signal)
                    continue
                seen[key] = len(bsss)
                label = "".join(c if c.isprintable() else "?" for c in ssid.decode("utf-8", "replace"))
                bsss.append({"ssid": text(label, 64),
                             "ssid_hex": ssid.hex(), "signal_dbm": signal,
                             "security": security, "connected": connected})
            except Exception:
                continue
        bsss.sort(key=lambda b: b["signal_dbm"], reverse=True)
        ifname = str(props.get("Ifname", ""))
        addresses = []
        if re.fullmatch(r"[A-Za-z0-9_.:-]{1,15}", ifname):
            try:
                reply = subprocess.run(["/usr/sbin/ip", "-j", "addr", "show", "dev", ifname],
                                       capture_output=True, check=True, timeout=1)
                if len(reply.stdout) <= 16384:
                    for item in json.loads(reply.stdout):
                        addresses += [str(a["local"]) for a in item.get("addr_info", []) if a.get("scope") == "global"]
            except (OSError, ValueError, subprocess.SubprocessError):
                pass
        return {"available": True, "state": str(props.get("State", "unknown")),
                "interface": ifname, "addresses": addresses[:8], "networks": bsss,
                "scanning": bool(props.get("Scanning", False))}

    def phone_status(self):
        path, objects = self.modem()
        modem, radio = objects[MODEM], objects.get(MODEM + ".Modem3gpp", {})
        # ModemManager properties are live capabilities, not assumptions from the board.
        quality = modem.get("SignalQuality", (0, False))
        recent = len(quality) == 2 and bool(quality[1])
        signal = bounded_integer(quality[0], 0, 100) if recent else None
        # MMModemCapability flags, including combined capability masks.
        capability_flags = ((1, "POTS"), (2, "CDMA/EVDO"), (4, "GSM/UMTS"),
                            (8, "LTE"), (16, "LTE Advanced"), (32, "Iridium"), (64, "5G NR"))
        def describe(mask):
            return [label for bit, label in capability_flags if mask & bit]
        current = int(modem.get("CurrentCapabilities", 0))
        supported = [int(v) for v in list(modem.get("SupportedCapabilities", []))[:32]]
        # The 3GPP interface name is Modem.Modem3gpp, not Modem.3gpp.
        status = {"available": True, "state": STATES.get(int(modem.get("State", 0)), "unknown"),
                  "state_code": int(modem.get("State", 0)), "unlock_required": int(modem.get("UnlockRequired", 0)),
                  "signal_percent": signal, "signal_recent": signal is not None,
                  "manufacturer": text(modem.get("Manufacturer", ""), 64),
                  "model": text(modem.get("Model", ""), 64),
                  "current_capabilities": current, "supported_capabilities": supported,
                  "capability_names": describe(current),
                  "supported_capability_names": sorted({name for mask in supported for name in describe(mask)}),
                  "access_technologies": int(modem.get("AccessTechnologies", 0)),
                  "registration_state": int(radio.get("RegistrationState", 0)),
                  "sim_present": str(modem.get("Sim", "/")) != "/",
                  "data_supported": MODEM + ".Simple" in objects,
                  "operator": text(radio.get("OperatorName", ""), 128),
                  "voice_supported": MODEM + ".Voice" in objects,
                  "sms_supported": MODEM + ".Messaging" in objects,
                  "calls": [], "messages": [],
                  "audio_route_ready": self._read(self.run / "mixos-audio/voice-ready", 64) == "ready"}
        for cp in list(objects.get(MODEM + ".Voice", {}).get("Calls", []))[:16]:
            try:
                c = self.t.props(MM, str(cp), MM + ".Call", timeout=1)
                status["calls"].append({"path": str(cp), "number": text(c.get("Number", ""), 64),
                                        "state": CALL_STATES.get(int(c.get("State", 0)), "unknown"),
                                        "state_code": int(c.get("State", 0)), "direction": int(c.get("Direction", 0))})
            except Exception:
                # A call can disappear between GetManagedObjects and GetAll.
                continue
        for sp in list(objects.get(MODEM + ".Messaging", {}).get("Messages", []))[-64:]:
            try:
                s = self.t.props(MM, str(sp), MM + ".Sms", timeout=1)
                status["messages"].append({"path": str(sp), "number": text(s.get("Number", ""), 64),
                                           "text": text(s.get("Text", ""), 4096), "state": int(s.get("State", 0)),
                                           "timestamp": text(s.get("Timestamp", ""), 64)})
            except Exception:
                continue
        for item in status["calls"] + status["messages"]:
            try:
                item["display_name"] = text(self.contact_resolver(item["number"]), 64) if self.contact_resolver else ""
            except Exception:
                item["display_name"] = ""
        return status

    def status(self):
        result = {"battery": self.battery(), "storage": {"persistent": False}}
        for key, fn in (("wifi", self.network_status), ("phone", self.phone_status)):
            try:
                result[key] = fn()
            except DeviceError as e:
                result[key] = {"available": False, "error": text(e)}
            except Exception:
                result[key] = {"available": False, "error": "Service temporarily unavailable. See Diagnostics."}
        try:
            result["storage"] = json.loads(self._read(self.run / "mixos-data/status.json", 2048))
        except ValueError:
            pass
        result["services"] = self._read(self.run / "diagnostics/services-state.json", 8192)
        return result

    def scan(self):
        self.t.call(WPA, self.wifi(), WI, "Scan", self.t.dictionary({"Type": "active"}))
        return {"requested": True}  # completion is observed through Scanning/BSSs

    def _install_network(self, config):
        path = self.wifi()
        values = {"ssid": self.t.byte_array(ssid_bytes(config["ssid"])), "key_mgmt": config["key_mgmt"], "scan_ssid": 1}
        if "psk" in config:
            # A D-Bus string is quoted by wpa_supplicant as a passphrase.
            # The derived 64-hex PSK must instead use its 32-byte ay form.
            values["psk"] = self.t.byte_array(bytes.fromhex(config["psk"]))
        net = str(self.t.call(WPA, path, WI, "AddNetwork", self.t.dictionary(values)))
        try:
            self.t.call(WPA, path, WI, "SelectNetwork", self.t.object_path(net))
        except Exception:
            self.t.call(WPA, path, WI, "RemoveNetwork", self.t.object_path(net))
            raise
        old = self._owned_networks.get(config["ssid"])
        self._owned_networks[config["ssid"]] = net
        if old and old != net:
            self.t.call(WPA, path, WI, "RemoveNetwork", self.t.object_path(old))

    def connect(self, args):
        config = wifi_config(args.get("ssid_hex"), args.get("security"), args.get("password", ""))
        self._install_network(config)
        self.save_network(config)
        return {"requested": True, "message": "Connection requested. Association and address status update below."}

    def save_network(self, config):
        self.state.mkdir(mode=0o700, parents=True, exist_ok=True)
        destination = self.state / "wifi.json"
        temporary = self.state / "wifi.json.new"
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w") as f:
                json.dump(config, f)
                f.flush()
                os.fsync(f.fileno())
            os.replace(temporary, destination)
        finally:
            try: temporary.unlink()
            except FileNotFoundError: pass

    def restore_network(self):
        path = self.state / "wifi.json"
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 2048:
            return False
        config = json.loads(path.read_text())
        validated = wifi_config(config.get("ssid"), "open" if config.get("key_mgmt") == "NONE" else "wpa-psk", config.get("psk", ""))
        self._install_network(validated)
        return True

    def disconnect(self):
        self.t.call(WPA, self.wifi(), WI, "Disconnect")
        return {"requested": True}

    def forget(self):
        path = self.wifi()
        try:
            self.t.call(WPA, path, WI, "Disconnect")
        except Exception as e:
            name = getattr(e, "get_dbus_name", None)
            if not callable(name) or name() != WPA + ".NotConnected":
                raise
        for net in list(self._owned_networks.values()):
            self.t.call(WPA, path, WI, "RemoveNetwork", self.t.object_path(net))
        self._owned_networks.clear()
        (self.state / "wifi.json").unlink(missing_ok=True)
        return {"forgotten": True}

    def enable_modem(self):
        path, _ = self.modem()
        self.t.call(MM, path, MODEM, "Enable", True, timeout=30)
        self._managed_at = 0
        return {"requested": True}

    def unlock_sim(self, args):
        pin = args.get("pin", "")
        if not isinstance(pin, str) or not re.fullmatch(r"[0-9]{4,8}", pin):
            raise DeviceError("A SIM PIN contains 4–8 digits.")
        _, interfaces = self.modem()
        if int(interfaces[MODEM].get("UnlockRequired", 0)) != 2:
            raise DeviceError("The SIM is not asking for a PIN. A PUK or another lock must be handled separately.")
        sim = str(interfaces[MODEM].get("Sim", "/"))
        if not re.fullmatch(re.escape(MP) + r"/SIM/[0-9]+", sim):
            raise DeviceError("No SIM object is available.")
        self.t.call(MM, sim, MM + ".Sim", "SendPin", pin)
        self._managed_at = 0
        return {"requested": True}

    def dial(self, args):
        num = number(args.get("number"))
        path, interfaces = self.modem()
        if MODEM + ".Voice" not in interfaces:
            raise DeviceError("This modem has not exposed voice calls.")
        call = str(self.t.call(MM, path, MODEM + ".Voice", "CreateCall", self.t.dictionary({"number": num})))
        self.t.call(MM, call, MM + ".Call", "Start", timeout=30)
        self._managed_at = 0
        return {"path": call, "requested": True}

    def call_action(self, action, args):
        _, interfaces = self.modem()
        path = args.get("path")
        calls = [str(p) for p in interfaces.get(MODEM + ".Voice", {}).get("Calls", [])]
        if not isinstance(path, str) or path not in calls:
            raise DeviceError("That call is no longer owned by the selected modem.")
        if action == "dtmf":
            tone = args.get("tone", "")
            if not isinstance(tone, str) or not re.fullmatch(r"[0-9A-D*#]", tone):
                raise DeviceError("Choose a single DTMF key.")
            self.t.call(MM, path, MM + ".Call", "SendDtmf", tone)
        else:
            self.t.call(MM, path, MM + ".Call", "Accept" if action == "answer" else "Hangup")
        self._managed_at = 0
        return {"requested": True}

    def send_sms(self, args):
        num, body = number(args.get("number")), args.get("text", "")
        if not isinstance(body, str) or not 1 <= len(body) <= 1600 or "\0" in body:
            raise DeviceError("Enter a message of 1–1600 characters.")
        path, interfaces = self.modem()
        if MODEM + ".Messaging" not in interfaces:
            raise DeviceError("This modem has not exposed SMS messaging.")
        sms = str(self.t.call(MM, path, MODEM + ".Messaging", "Create", self.t.dictionary({"number": num, "text": body})))
        self.t.call(MM, sms, MM + ".Sms", "Send", timeout=45)
        self._managed_at = 0
        return {"path": sms, "sent": True}

    def dispatch(self, method, args):
        if not isinstance(args, dict) or len(args) > 8:
            raise DeviceError("Invalid request arguments.")
        handlers = {"status": lambda: self.status(), "wifi.scan": lambda: self.scan(),
                    "wifi.connect": lambda: self.connect(args), "wifi.disconnect": lambda: self.disconnect(),
                    "wifi.forget": lambda: self.forget(), "phone.enable": lambda: self.enable_modem(),
                    "phone.unlock": lambda: self.unlock_sim(args), "phone.dial": lambda: self.dial(args),
                    "phone.answer": lambda: self.call_action("answer", args),
                    "phone.hangup": lambda: self.call_action("hangup", args),
                    "phone.dtmf": lambda: self.call_action("dtmf", args), "phone.sms": lambda: self.send_sms(args)}
        if method not in handlers:
            raise DeviceError("Unknown device operation.")
        return handlers[method]()
