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
USSD = MODEM + ".Modem3gpp.Ussd"
SIM = MM + ".Sim"
REGISTRATION = {0: "Idle", 1: "Home", 2: "Searching", 3: "Denied", 4: "Unknown",
                5: "Roaming", 6: "Home (SMS only)", 7: "Roaming (SMS only)",
                8: "Emergency only", 9: "Home (CSFB not preferred)",
                10: "Roaming (CSFB not preferred)", 11: "Restricted services"}
SIM_STATES = frozenset(("unknown", "detected", "pin1-or-upin-pin-required",
                        "puk1-or-upin-puk-required", "check-personalization-state",
                        "pin1-blocked", "illegal", "ready"))
WPA = "fi.w1.wpa_supplicant1"
WP = "/fi/w1/wpa_supplicant1"
WI = WPA + ".Interface"
PROPS = "org.freedesktop.DBus.Properties"
STATES = {-1: "failed", 0: "unknown", 1: "initializing", 2: "SIM locked",
          3: "disabled", 4: "disabling", 5: "enabling", 6: "enabled",
          7: "searching", 8: "registered", 9: "disconnecting",
          10: "connecting", 11: "connected"}
CALL_STATES = {0: "unknown", 1: "dialing", 2: "ringing_out", 3: "incoming",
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


def sim_status_label(presence, lock):
    """Do not infer an inactive subscription or carrier lock from signal."""
    if presence.get("sim_card_present") is False:
        return "SIM absent"
    state = presence.get("sim_application_state")
    if state == "illegal":
        return "SIM rejected by modem/network"
    if state == "pin1-blocked":
        return "SIM PIN blocked"
    if state == "puk1-or-upin-puk-required" or lock == 4:
        return "SIM PUK required"
    if state == "pin1-or-upin-pin-required" or lock == 2:
        return "SIM PIN required"
    if state == "check-personalization-state":
        return "Carrier personalization check required"
    if state == "ready":
        return "SIM ready"
    return "SIM state unknown"


def is_registered(modem, radio):
    # 3GPP state is more specific than Modem.State; for other modem types
    # or an unavailable/unknown 3GPP report, use the overall modem state.
    registration = bounded_integer(radio.get("RegistrationState"), 0, 11)
    if registration is not None and registration != 4:
        return registration in (1, 5, 6, 7, 9, 10)
    return bounded_integer(modem.get("State"), -1, 11) in (8, 9, 10, 11)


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
    def __init__(self, transport, *, state=Path("/run/diamond-data/system"),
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

    def device_identity(self):
        """Return only the live 3GPP equipment identity to the private UI.

        No SIM identity, registration, radio action, NV read or persistent cache.
        Missing, ambiguous and malformed identities are deliberately unavailable.
        """
        try:
            objects = self.t.objects(timeout=1)
            if not isinstance(objects, dict) or len(objects) > 512:
                return {"imei": None}
            matches = [v for v in objects.values() if isinstance(v, dict) and MODEM in v]
            if len(matches) != 1:
                return {"imei": None}
            radio = matches[0].get(MODEM + ".Modem3gpp")
            if not isinstance(radio, dict):
                return {"imei": None}
            value = radio.get("Imei")
            if isinstance(value, str) and re.fullmatch(r"[0-9]{15}", value) and value != "0" * 15:
                return {"imei": str(value)}
        except Exception:
            pass  # Never publish a transport error containing identifiers.
        return {"imei": None}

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
            matches = [interfaces for interfaces in objects.values() if MODEM in interfaces]
            if len(matches) == 1:
                modem = matches[0][MODEM]
                result["available"] = True
                result["registered"] = is_registered(modem, matches[0].get(MODEM + ".Modem3gpp", {}))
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

    def sim_presence(self):
        # The private, read-only UIM monitor is independent of ModemManager's
        # cached SIM object. Never let a stale snapshot claim a card is present.
        result = {"sim_card_present": None, "sim_application_state": "unknown"}
        try:
            sample = json.loads(self._read(self.run / "diagnostics/sim-presence.json", 2048))
            now = time.clock_gettime_ns(time.CLOCK_BOOTTIME) // 1_000_000
            stamp = bounded_integer(sample.get("updated_boottime_ms"), 0, 2**63-1)
            if stamp is None or not -1000 <= now - stamp <= 45000:
                return result
            value = sample.get("card_present")
            if type(value) is bool:
                result["sim_card_present"] = value
            state = sample.get("application_state")
            if isinstance(state, str) and state in SIM_STATES:
                result["sim_application_state"] = state
        except (ValueError, TypeError, AttributeError, OSError):
            pass
        return result

    def phone_status(self):
        path, objects = self.modem()
        modem, radio = objects[MODEM], objects.get(MODEM + ".Modem3gpp", {})
        # ModemManager properties are live capabilities, not assumptions from the board.
        quality = modem.get("SignalQuality")
        recent = (isinstance(quality, (tuple, list)) and len(quality) == 2
                  and isinstance(quality[1], int) and quality[1] == 1)
        signal = bounded_integer(quality[0], 0, 100) if recent else None
        sim_path = str(modem.get("Sim", "/"))
        sim_object = bool(re.fullmatch(re.escape(MP) + r"/SIM/[0-9]+", sim_path))
        presence = self.sim_presence()
        # OwnNumbers is an array of MSISDNs, not IMSI/ICCID or an inferred number.
        numbers = modem.get("OwnNumbers", [])
        own_numbers = []
        if isinstance(numbers, (list, tuple)):
            for item in numbers[:16]:
                if isinstance(item, str) and re.fullmatch(r"\+?[0-9]{1,32}", item) and item not in own_numbers:
                    own_numbers.append(str(item))
        sim_props = {}
        if sim_object:
            try:
                sim_props = self.t.props(MM, sim_path, SIM, timeout=1)
                if not isinstance(sim_props, dict):
                    sim_props = {}
            except Exception:
                pass
        # A verified absent card overrides a stale cached ModemManager object.
        if presence["sim_card_present"] is False:
            own_numbers, sim_props = [], {}
        registration = bounded_integer(radio.get("RegistrationState"), 0, 11)
        registered = is_registered(modem, radio)
        sim_label = sim_status_label(presence, bounded_integer(modem.get("UnlockRequired"), 0, 32))
        if presence.get("sim_card_present") is False or presence.get("sim_application_state") == "illegal":
            registered = False
        ussd = objects.get(USSD, {})
        if not isinstance(ussd, dict):
            ussd = {}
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
                  "registration_state": registration,
                  "registration_label": ("SIM rejected" if presence.get("sim_application_state") == "illegal"
                                         else "SIM absent" if presence.get("sim_card_present") is False
                                         else REGISTRATION.get(registration, "Unknown")),
                  "sim_status_label": sim_label,
                  "registered": registered,
                  "sim_present": presence["sim_card_present"] if presence["sim_card_present"] is not None else sim_object,
                  "sim_object_available": sim_object,
                  **presence,
                  "own_numbers": own_numbers,
                  "sim_operator": text(sim_props.get("OperatorName", ""), 128),
                  "sim_operator_code": text(sim_props.get("OperatorIdentifier", ""), 16),
                  "ussd_supported": USSD in objects,
                  "ussd_state": bounded_integer(ussd.get("State"), 0, 3),
                  "ussd_prompt": text(ussd.get("NetworkRequest", ""), 2048),
                  "data_supported": MODEM + ".Simple" in objects,
                  "operator": text(radio.get("OperatorName", ""), 128),
                  "voice_supported": MODEM + ".Voice" in objects,
                  "sms_supported": MODEM + ".Messaging" in objects,
                  "calls": [], "messages": [],
                  "audio_route_ready": self._read(self.run / "diamond-audio/voice-ready", 64) == "ready"}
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
        if not result["phone"].get("available"):
            result["phone"].update(self.sim_presence())
        try:
            result["storage"] = json.loads(self._read(self.run / "diamond-data/status.json", 2048))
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

    @staticmethod
    def phone_operation_error(error, operation):
        # Report only a bounded D-Bus error category. The raw service reply may
        # include a phone number or subscriber identifier. Never retry here.
        name = getattr(error, "get_dbus_name", None)
        try:
            category = str(name()).rsplit(".", 1)[-1] if callable(name) else "Unavailable"
        except Exception:
            category = "Unavailable"
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,47}", category):
            category = "Unavailable"
        return DeviceError(f"{operation}: {category}. Check SIM and network registration before retrying.")

    def ussd(self, action, args):
        path, interfaces = self.modem()
        if USSD not in interfaces:
            raise DeviceError("This modem has not exposed USSD service. Check SIM and network registration.")
        props = interfaces[USSD]
        state = bounded_integer(props.get("State"), 0, 3)
        if action == "initiate":
            value = number(args.get("number"))
            if not re.fullmatch(r"[*#][0-9*#]{0,30}#", value) or not any(c.isdigit() for c in value):
                raise DeviceError("Enter a carrier service code beginning with * or # and ending in #.")
            # Device-local MMI and SIM PIN/PUK operations are not USSD.
            if value == "*#06#" or value.startswith(("**04", "**05")):
                raise DeviceError("This is a device or SIM security code, not a carrier USSD request. Use SIM settings.")
            if state != 1:
                raise DeviceError("USSD is not idle. Open the service-code screen to finish or cancel the existing session.")
            method, params = "Initiate", (value,)
        elif action == "respond":
            value = args.get("response")
            if state != 3:
                raise DeviceError("The network is not awaiting a USSD reply.")
            if not isinstance(value, str) or not 1 <= len(value) <= 182 or any(ord(c) < 32 or ord(c) == 127 for c in value):
                raise DeviceError("Enter a reply of 1–182 printable characters.")
            method, params = "Respond", (value,)
        elif action == "cancel":
            if state == 1:
                return {"kind": "ussd", "cancelled": True, "message": "No active service-code session."}
            if state not in (2, 3):
                raise DeviceError("USSD session state is unavailable.")
            method, params = "Cancel", ()
        else:
            raise DeviceError("Unknown USSD operation.")
        try:
            reply = self.t.call(MM, path, USSD, method, *params, timeout=40)
        except Exception as error:
            self._managed_at = 0
            raise self.phone_operation_error(error, "Service-code request failed or was not confirmed") from None
        self._managed_at = 0
        return {"kind": "ussd", "reply": text(reply, 4096) if reply is not None else "",
                "cancelled": action == "cancel", "message": "Service-code session cancelled." if action == "cancel" else "Network response received."}

    def dial(self, args):
        num = number(args.get("number"))
        if "*" in num or "#" in num:
            return self.ussd("initiate", args)
        path, interfaces = self.modem()
        if MODEM + ".Voice" not in interfaces:
            raise DeviceError("This modem has not exposed voice calls.")
        try:
            call = str(self.t.call(MM, path, MODEM + ".Voice", "CreateCall", self.t.dictionary({"number": num})))
            if not re.fullmatch(re.escape(MP) + r"/Call/[0-9]+", call):
                raise DeviceError("Modem returned an invalid call object.")
            self.t.call(MM, call, MM + ".Call", "Start", timeout=30)
        except DeviceError:
            raise
        except Exception as error:
            raise self.phone_operation_error(error, "Call failed or was not confirmed") from None
        finally:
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
                    "phone.ussd.respond": lambda: self.ussd("respond", args),
                    "phone.ussd.cancel": lambda: self.ussd("cancel", args),
                    "phone.answer": lambda: self.call_action("answer", args),
                    "phone.hangup": lambda: self.call_action("hangup", args),
                    "phone.dtmf": lambda: self.call_action("dtmf", args), "phone.sms": lambda: self.send_sms(args)}
        if method not in handlers:
            raise DeviceError("Unknown device operation.")
        return handlers[method]()
