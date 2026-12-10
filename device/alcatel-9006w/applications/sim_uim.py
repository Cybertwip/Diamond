#!/usr/bin/python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Private, finite SIM-phonebook helper using the installed libqmi transport.

Only the broker invokes this process. No arbitrary QMI/AT/APDU is exposed to
clients. QMI wire fields follow libqmi 1.38.0 data/qmi-service-uim.json; generic
qmi_message_* / qmi_device_command_full APIs are supported by packaged 1.36.
The broker kills the helper on its overall deadline; no retry follows a write.
"""
import ctypes as C
import json
import os
from pathlib import Path
import re
import stat
import struct
import sys
import time

from device_api import DeviceError
from sim_records import decode_adn, decode_bcd, encode_adn, pbr_banks


class UimError(DeviceError):
    def __init__(self, message="SIM phonebook access is unavailable or was rejected.", *, uncertain=False, completed=0):
        super().__init__(message)
        self.uncertain = uncertain
        self.completed = completed


def file_tlv(path, fid):
    # QMI path words are little endian, as in upstream qmicli's
    # get_sim_file_id_and_path_with_separator().
    raw = b"".join(struct.pack("<H", word) for word in path)
    return struct.pack("<HB", fid, len(raw)) + raw


class Cursor:
    def __init__(self, value):
        self.value, self.pos = value, 0
    def take(self, length):
        if length < 0 or self.pos + length > len(self.value):
            raise UimError("The modem returned an incomplete SIM response.")
        value = self.value[self.pos:self.pos + length]
        self.pos += length
        return value
    def byte(self):
        return self.take(1)[0]
    def word(self):
        return int.from_bytes(self.take(2), "little")


def primary_application(value):
    cursor = Cursor(value)
    primary = cursor.word()
    cursor.take(6)
    count = cursor.byte()
    if count > 5 or primary == 0xFFFF:
        raise UimError("The modem has no active primary SIM application.")
    selected = None
    for card in range(count):
        state = cursor.byte()
        cursor.take(4)
        apps = cursor.byte()
        if apps > 16:
            raise UimError("The modem returned too many SIM applications.")
        for index in range(apps):
            kind, ready = cursor.byte(), cursor.byte()
            cursor.take(4)
            aid_size = cursor.byte()
            if aid_size > 32:
                raise UimError("The SIM application identifier is unsupported.")
            aid = cursor.take(aid_size)
            cursor.take(7)
            if card == primary >> 8 and index == primary & 255:
                selected = (state, kind, ready, aid)
    if selected is None or selected[0] != 1 or selected[1] not in (1, 2) or selected[2] != 7:
        raise UimError("Unlock the active SIM before reading its contacts; PINs are never retried automatically.")
    return {"kind": selected[1], "aid": selected[3]}


def attributes(value, expected):
    if len(value) < 26:
        raise UimError("The SIM file attributes are incomplete.")
    size, fid, kind, record_size, count = struct.unpack_from("<HHBHH", value)
    if fid != expected or kind != 2 or not 1 <= record_size <= 255 or not 1 <= count <= 512 or size != record_size * count:
        raise UimError("This SIM phonebook file layout is unsupported.")
    # QMI security logic 0=always, 1=never, 2=AND, 3=OR; only PIN1 is
    # accepted for a writable public phonebook. Never attempt PIN2/ADM.
    logic, mask = value[12], int.from_bytes(value[13:15], "little")
    writable = logic == 0 or (logic in (2, 3, 4) and mask == 1)
    return {"size": record_size, "count": count, "writable": writable}


class Libqmi:
    """ABI declarations from upstream public qmi-device/client/message headers.

    This object runs only in a short-lived helper process. Each asynchronous
    call finishes on its private GLib context, retaining its callback until
    completion. The parent process supplies the independent hard deadline.
    """
    PTR = C.c_void_p
    CALLBACK = C.CFUNCTYPE(None, C.c_void_p, C.c_void_p, C.c_void_p)

    def bind(self, library, name, result, *args):
        fn = getattr(library, name)
        fn.restype, fn.argtypes = result, list(args)
        setattr(self, name, fn)
        return fn

    def __init__(self, endpoint):
        P, PP, I, U = self.PTR, C.POINTER(self.PTR), C.c_int, C.c_uint
        self.gl = C.CDLL("libglib-2.0.so.0")
        self.go = C.CDLL("libgobject-2.0.so.0")
        self.gio = C.CDLL("libgio-2.0.so.0")
        self.qmi = C.CDLL("libqmi-glib.so.5")
        self.bind(self.gl, "g_main_context_new", P)
        self.bind(self.gl, "g_main_context_push_thread_default", None, P)
        self.bind(self.gl, "g_main_context_pop_thread_default", None, P)
        self.bind(self.gl, "g_main_context_iteration", I, P, I)
        self.bind(self.gl, "g_main_context_unref", None, P)
        self.bind(self.gl, "g_error_free", None, P)
        self.bind(self.go, "g_object_unref", None, P)
        self.bind(self.gio, "g_file_new_for_path", P, C.c_char_p)
        self.bind(self.qmi, "qmi_device_new", None, P, P, self.CALLBACK, P)
        self.bind(self.qmi, "qmi_device_new_finish", P, P, PP)
        self.bind(self.qmi, "qmi_device_open", None, P, I, U, P, self.CALLBACK, P)
        self.bind(self.qmi, "qmi_device_open_finish", I, P, P, PP)
        self.bind(self.qmi, "qmi_device_allocate_client", None, P, I, C.c_ubyte, U, P, self.CALLBACK, P)
        self.bind(self.qmi, "qmi_device_allocate_client_finish", P, P, P, PP)
        self.bind(self.qmi, "qmi_device_release_client", None, P, P, I, U, P, self.CALLBACK, P)
        self.bind(self.qmi, "qmi_device_release_client_finish", I, P, P, PP)
        self.bind(self.qmi, "qmi_device_close_async", None, P, U, P, self.CALLBACK, P)
        self.bind(self.qmi, "qmi_device_close_finish", I, P, P, PP)
        self.bind(self.qmi, "qmi_client_get_cid", C.c_ubyte, P)
        self.bind(self.qmi, "qmi_client_get_next_transaction_id", C.c_ushort, P)
        self.bind(self.qmi, "qmi_message_new", P, I, C.c_ubyte, C.c_ushort, C.c_ushort)
        self.bind(self.qmi, "qmi_message_add_raw_tlv", I, P, C.c_ubyte, P, C.c_size_t, PP)
        self.bind(self.qmi, "qmi_message_get_raw_tlv", P, P, C.c_ubyte, C.POINTER(C.c_size_t))
        self.bind(self.qmi, "qmi_message_unref", None, P)
        self.bind(self.qmi, "qmi_device_command_full", None, P, P, P, U, P, self.CALLBACK, P)
        self.bind(self.qmi, "qmi_device_command_full_finish", P, P, P, PP)
        self.context = self.g_main_context_new()
        self.g_main_context_push_thread_default(self.context)
        self.device = self.client = self.bus = None
        self.started = time.monotonic()
        try:
            if endpoint.startswith("qrtr://") and re.fullmatch(r"qrtr://[0-9]{1,10}", endpoint):
                node_id = int(endpoint[7:])
                if node_id >= 0xFFFFFFFE:
                    raise UimError("The selected modem's QRTR identity is invalid.")
                self.qrtr = C.CDLL("libqrtr-glib.so.0")
                self.bind(self.qrtr, "qrtr_bus_new", None, U, P, self.CALLBACK, P)
                self.bind(self.qrtr, "qrtr_bus_new_finish", P, P, PP)
                self.bind(self.qrtr, "qrtr_bus_peek_node", P, P, C.c_uint32)
                self.bind(self.qmi, "qmi_device_new_from_node", None, P, P, self.CALLBACK, P)
                self.bind(self.qmi, "qmi_device_new_from_node_finish", P, P, PP)
                self.bus = self.run(self.qrtr_bus_new, (1500, None), self.qrtr_bus_new_finish, ())
                node = self.qrtr_bus_peek_node(self.bus, node_id)
                if not node:
                    raise UimError("The selected modem is not present on the QRTR bus.")
                self.device = self.run(self.qmi_device_new_from_node, (node, None), self.qmi_device_new_from_node_finish, ())
                flags = 0
            elif re.fullmatch(r"wwan[0-9]{1,3}qmi[0-9]{1,3}", endpoint):
                path = Path("/dev") / endpoint
                if not stat.S_ISCHR(path.lstat().st_mode) or (Path("/sys/class/wwan") / endpoint / "type").read_text().strip() != "QMI":
                    raise UimError("The selected modem control node is not a kernel QMI port.")
                file = self.g_file_new_for_path(os.fsencode(path))
                try:
                    self.device = self.run(self.qmi_device_new, (file, None), self.qmi_device_new_finish, ())
                finally:
                    self.g_object_unref(file)
                flags = 1 << 6  # QMI_DEVICE_OPEN_FLAGS_PROXY; preserve MM ownership.
            else:
                raise UimError("The selected modem has no supported shared QMI contact transport.")
            self.run(self.qmi_device_open, (self.device, flags, 5, None), self.qmi_device_open_finish, (self.device,))
            self.client = self.run(self.qmi_device_allocate_client, (self.device, 11, 0, 5, None),
                                   self.qmi_device_allocate_client_finish, (self.device,))
        except Exception:
            self.close()
            raise

    def run(self, begin, args, finish, finish_args):
        completed, output = [], []
        @self.CALLBACK
        def callback(_source, result, _data):
            error = self.PTR()
            value = finish(*finish_args, result, C.byref(error))
            if error.value:
                self.g_error_free(error)
                output.append(None)
            else:
                output.append(value)
            completed.append(True)
        begin(*args, callback, None)
        while not completed:
            self.g_main_context_iteration(self.context, 1)
        if not output[0]:
            raise UimError()
        return output[0]

    def exchange(self, command, tlvs):
        if command not in (0x20, 0x21, 0x23, 0x24, 0x2F) or set(tlvs) - {1, 2, 3}:
            raise UimError("Unsupported SIM phonebook request.")
        if time.monotonic() - self.started > 100:
            raise UimError("SIM contact access timed out; refresh before making changes.")
        message = self.qmi_message_new(11, self.qmi_client_get_cid(self.client),
                                       self.qmi_client_get_next_transaction_id(self.client), command)
        response = None
        try:
            for kind, raw in tlvs.items():
                if len(raw) > 300:
                    raise UimError("SIM request is too large.")
                buffer = C.create_string_buffer(raw)
                error = self.PTR()
                ok = self.qmi_message_add_raw_tlv(message, kind, buffer, len(raw), C.byref(error))
                if error.value:
                    self.g_error_free(error)
                if not ok:
                    raise UimError()
            response = self.run(self.qmi_device_command_full, (self.device, message, None, 4, None),
                                 self.qmi_device_command_full_finish, (self.device,))
            values = {}
            for kind in (2, 0x10, 0x11, 0x12):
                size = C.c_size_t()
                pointer = self.qmi_message_get_raw_tlv(response, kind, C.byref(size))
                if pointer:
                    if size.value > 8192:
                        raise UimError("The SIM response exceeds its bound.")
                    values[kind] = C.string_at(pointer, size.value)
            if values.get(2) != b"\x00\x00\x00\x00":
                raise UimError()
            # Successful UIM status words; 91xx means normal completion with
            # a proactive command pending. No proactive command is executed.
            card_result = values.get(0x10)
            if command != 0x2F and card_result is not None and (len(card_result) != 2 or card_result[0] not in (0x90, 0x91)):
                raise UimError()
            return values
        finally:
            if response:
                self.qmi_message_unref(response)
            self.qmi_message_unref(message)

    def close(self):
        if self.client:
            try:
                self.run(self.qmi_device_release_client, (self.device, self.client, 1, 2, None),
                         self.qmi_device_release_client_finish, (self.device,))
            except Exception:
                pass
            self.g_object_unref(self.client)
            self.client = None
        if self.device:
            try:
                self.run(self.qmi_device_close_async, (self.device, 2, None), self.qmi_device_close_finish, (self.device,))
            except Exception:
                pass
            self.g_object_unref(self.device)
            self.device = None
        if self.bus:
            self.g_object_unref(self.bus)
            self.bus = None
        if self.context:
            self.g_main_context_pop_thread_default(self.context)
            self.g_main_context_unref(self.context)
            self.context = None


class Phonebook:
    def __init__(self, transport, iccid):
        if not isinstance(iccid, str) or not re.fullmatch(r"[0-9]{18,22}", iccid):
            raise UimError("The modem has not exposed a verifiable SIM identity.")
        self.t, self.iccid = transport, iccid
        self.session = b"\x00\x00"  # active primary GW, no application selection.
        self.application = primary_application(self.t.exchange(0x2F, {})[0x10])
        self.verify()

    def request(self, operation, path, fid, data=None):
        values = {1: self.session, 2: file_tlv(path, fid)}
        if data is not None:
            values[3] = data
        return self.t.exchange(operation, values)

    def result_bytes(self, values):
        data = values.get(0x11, b"")
        if len(data) < 2 or int.from_bytes(data[:2], "little") != len(data) - 2:
            raise UimError("The SIM returned an incomplete record.")
        return data[2:]

    def verify(self):
        raw = self.result_bytes(self.request(0x20, (0x3F00,), 0x2FE2, struct.pack("<HH", 0, 10)))
        if len(raw) != 10 or decode_bcd(raw) != self.iccid:
            raise UimError("The active SIM changed; refresh contacts before continuing.")

    def info(self, path, fid):
        return attributes(self.request(0x24, path, fid).get(0x11, b""), fid)

    def record(self, path, fid, index, size):
        if not 1 <= index <= 512 or not 1 <= size <= 255:
            raise UimError("Invalid SIM record bounds.")
        result = self.result_bytes(self.request(0x21, path, fid, struct.pack("<HH", index, size)))
        if len(result) != size:
            raise UimError("The SIM record size changed; refresh contacts.")
        return result

    def banks(self):
        if self.application["kind"] == 1:
            return [((0x3F00, 0x7F10), 0x6F3A, self.info((0x3F00, 0x7F10), 0x6F3A))], True
        # Prefer the USIM application phonebook; then the standard global
        # phonebook. These are documented paths, not a filesystem/SIM scan.
        for path in ((0x3F00, 0x7FFF, 0x5F3A), (0x3F00, 0x7F10, 0x5F3A)):
            try:
                info = self.info(path, 0x4F30)
            except UimError:
                continue
            if info["count"] > 8:
                raise UimError("This USIM has more phonebook banks than this interface supports.")
            fids = []
            for index in range(1, info["count"] + 1):
                for fid in pbr_banks(self.record(path, 0x4F30, index, info["size"])):
                    if fid not in fids:
                        fids.append(fid)
            if fids:
                return [(path, fid, self.info(path, fid)) for fid in fids], False
        raise UimError("This USIM has no supported standard phonebook references.")

    def read(self):
        banks, classic = self.banks()
        rows, empty, total = [], [], 0
        if sum(info["count"] for _, _, info in banks) > 512:
            raise UimError("This SIM phonebook exceeds the 512-entry bound.")
        for path, fid, info in banks:
            if info["size"] < 14:
                raise UimError("This SIM phonebook record format is unsupported.")
            for index in range(1, info["count"] + 1):
                raw = self.record(path, fid, index, info["size"])
                total += 1
                value = decode_adn(raw)
                if value is None:
                    empty.append(index)
                    continue
                if not value["callable"]:
                    value["number"] = ""  # Never dial a truncated extended number.
                rows.append({**value, "slot": index, "file": fid})
        self.verify()
        writable = classic and banks[0][2]["writable"]
        return {"entries": rows, "capacity": total, "used": total - len(empty), "free": len(empty),
                "can_add": writable, "record_size": banks[0][2]["size"] if writable else 0,
                "status": "Contacts are stored on the SIM." if writable else
                    "SIM contacts are readable; this USIM layout requires association metadata that this release does not write."}

    def add(self, name, number):
        return self.add_many([{"name": name, "number": number}])

    def add_many(self, records):
        if not isinstance(records, list) or not 1 <= len(records) <= 256 or any(not isinstance(row, dict) for row in records):
            raise UimError("Add 1–256 SIM contacts at a time.")
        banks, classic = self.banks()
        if not classic or len(banks) != 1 or not banks[0][2]["writable"]:
            raise UimError("This SIM phonebook layout is read-only; no contact was changed.")
        path, fid, info = banks[0]
        desired = [encode_adn(row.get("name"), row.get("number"), info["size"]) for row in records]
        chosen = []
        for index in range(1, info["count"] + 1):
            raw = self.record(path, fid, index, info["size"])
            if raw == b"\xff" * info["size"]:
                chosen.append(index)
                if len(chosen) == len(desired):
                    break
        if len(chosen) < len(desired):
            raise UimError("The SIM phonebook does not have enough empty slots; no contact was changed.")
        # Empty-slot append only. No existing record, extension file, security
        # policy, PIN, provisioning session or application is modified.
        completed = 0
        for index, raw in zip(chosen, desired):
            try:
                self.verify()
                if self.record(path, fid, index, info["size"]) != b"\xff" * info["size"]:
                    raise UimError()
                self.request(0x23, path, fid, struct.pack("<HH", index, len(raw)) + raw)
                self.verify()
                if self.record(path, fid, index, info["size"]) != raw:
                    raise UimError()
                completed += 1
            except Exception:
                raise UimError("A SIM write may be incomplete; refresh and check the card before trying again.",
                               uncertain=True, completed=completed) from None
        return {"completed": completed}


def main():
    if os.getuid() != 0 or os.geteuid() != 0:
        raise SystemExit(1)
    transport = None
    try:
        raw = sys.stdin.buffer.readline(262145)
        if len(raw) > 262144:
            raise UimError("The SIM contact batch is too large.")
        request = json.loads(raw)
        if not isinstance(request, dict) or set(request) - {"op", "endpoint", "iccid", "name", "number", "records"}:
            raise UimError("Invalid SIM contact request.")
        if request.get("op") not in ("read", "add", "add_many"):
            raise UimError("Unknown SIM contact operation.")
        transport = Libqmi(request.get("endpoint", ""))
        book = Phonebook(transport, request.get("iccid"))
        result = (book.read() if request["op"] == "read" else
                  book.add(request.get("name"), request.get("number")) if request["op"] == "add" else
                  book.add_many(request.get("records")))
        reply = {"ok": True, "result": result}
    except UimError as error:
        reply = {"ok": False, "error": str(error), "uncertain": error.uncertain, "completed": error.completed}
    except DeviceError as error:
        reply = {"ok": False, "error": str(error), "uncertain": False}
    except Exception:
        reply = {"ok": False, "error": "SIM contact transport is unavailable.", "uncertain": False}
    finally:
        if transport:
            transport.close()
    print(json.dumps(reply, ensure_ascii=True, separators=(",", ":")))


if __name__ == "__main__":
    main()
