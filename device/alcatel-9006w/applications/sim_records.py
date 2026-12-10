# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Bounded SIM ADN and vCard codecs. No address-book persistence.

Record layout: ETSI TS 151 011 section 10.5.1 and Annex B.
USIM references: ETSI TS 131 102 section 4.4.2.1 (EF_PBR).
"""
import re

from device_api import DeviceError, number as phone_number

GSM = ("@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞ\x1bÆæßÉ"
       " !\"#¤%&'()*+,-./0123456789:;<=>?¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§"
       "¿abcdefghijklmnopqrstuvwxyzäöñüà")
GSM_EXT = {0x0A: "\f", 0x14: "^", 0x28: "{", 0x29: "}", 0x2F: "\\",
           0x3C: "[", 0x3D: "~", 0x3E: "]", 0x40: "|", 0x65: "€"}
BCD = "0123456789*#abc"
VCARD_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_. -]{0,59}\.vcf", re.IGNORECASE)


def contact_name(value):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= 64:
        raise DeviceError("Enter a contact name of 1–64 characters.")
    value = value.strip()
    if any(ord(char) < 32 or ord(char) == 127 or 0xD800 <= ord(char) <= 0xDFFF for char in value):
        raise DeviceError("The contact name contains an unsupported character.")
    return value


def gsm_decode(data):
    result, escape = [], False
    for char in data:
        if escape:
            if char not in GSM_EXT:
                raise DeviceError("The SIM name uses an unsupported alphabet extension.")
            result.append(GSM_EXT[char])
            escape = False
        elif char == 0x1B:
            escape = True
        elif char < len(GSM):
            result.append(GSM[char])
        else:
            raise DeviceError("The SIM name has an invalid alphabet byte.")
    if escape:
        raise DeviceError("The SIM name ends in an incomplete alphabet extension.")
    return "".join(result)


def decode_alpha(data):
    if not data or data[0] == 0xFF:
        return ""
    if data[0] == 0x80:
        payload = data[1:]
        end = len(payload) // 2 * 2
        while end and payload[end - 2:end] == b"\xff\xff":
            end -= 2
        if len(payload) % 2 and payload[-1] != 0xFF:
            raise DeviceError("The SIM name has incomplete UCS-2 data.")
        try:
            return payload[:end].decode("utf-16-be")
        except UnicodeError:
            raise DeviceError("The SIM name has invalid UCS-2 data.") from None
    if data[0] in (0x81, 0x82):
        header = 3 if data[0] == 0x81 else 4
        if len(data) < header or data[1] > len(data) - header:
            raise DeviceError("The SIM name has invalid compressed UCS-2 data.")
        base = data[2] << 7 if header == 3 else int.from_bytes(data[2:4], "big")
        result, pending = [], bytearray()
        for char in data[header:header + data[1]]:
            if char & 0x80:
                if pending:
                    result.append(gsm_decode(pending)); pending.clear()
                value = base + (char & 0x7F)
                if value > 0xFFFF or 0xD800 <= value <= 0xDFFF:
                    raise DeviceError("The SIM name has invalid UCS-2 data.")
                result.append(chr(value))
            else:
                pending.append(char)
        if pending:
            result.append(gsm_decode(pending))
        return "".join(result)
    return gsm_decode(data.rstrip(b"\xff"))


def encode_alpha(name, length):
    name = contact_name(name)
    reverse, extensions = {v: i for i, v in enumerate(GSM)}, {v: k for k, v in GSM_EXT.items()}
    output = bytearray()
    for char in name:
        if char in reverse and char != "\x1b":
            output.append(reverse[char])
        elif char in extensions:
            output.extend((0x1B, extensions[char]))
        else:
            try:
                if any(ord(c) > 0xFFFF for c in name):
                    raise UnicodeError()
                output = bytearray(b"\x80" + name.encode("utf-16-be"))
            except UnicodeError:
                raise DeviceError("This SIM cannot store that character in a contact name.") from None
            break
    if len(output) > length:
        raise DeviceError("The name is too long for this SIM record; shorten it before saving.")
    return bytes(output).ljust(length, b"\xff")


def decode_bcd(data):
    result, padded = [], False
    for byte in data:
        for value in (byte & 15, byte >> 4):
            if value == 15:
                padded = True
            elif padded or value >= len(BCD):
                raise DeviceError("The SIM number contains an invalid BCD digit.")
            else:
                result.append(BCD[value])
    return "".join(result)


def decode_adn(raw):
    if not 14 <= len(raw) <= 255:
        raise DeviceError("This SIM phonebook record size is unsupported.")
    if all(value == 0xFF for value in raw):
        return None
    alpha = len(raw) - 14
    length = raw[alpha]
    name = decode_alpha(raw[:alpha])
    if length == 0xFF or length == 0:
        number = ""
    elif not 1 <= length <= 11:
        raise DeviceError("The SIM number length is invalid.")
    else:
        number = decode_bcd(raw[alpha + 2:alpha + 1 + length])
        if (raw[alpha + 1] & 0x70) == 0x10 and number:
            number = "+" + number
    extension = raw[-1]
    return {"name": name[:64], "number": number, "extension": extension,
            "callable": extension == 0xFF and bool(re.fullmatch(r"\+?[0-9*#]{1,64}", number))}


def encode_adn(name, number, record_size):
    if not 14 <= record_size <= 255:
        raise DeviceError("This SIM phonebook record size is unsupported.")
    number = phone_number(number)
    digits = number[1:] if number.startswith("+") else number
    if "+" in digits or len(digits) > 20:
        raise DeviceError("This SIM entry supports up to 20 digits; extended records are not changed.")
    encoded = bytearray()
    for index in range(0, len(digits), 2):
        low = BCD.index(digits[index])
        high = BCD.index(digits[index + 1]) if index + 1 < len(digits) else 15
        encoded.append(low | high << 4)
    return (encode_alpha(name, record_size - 14)
            + bytes((len(encoded) + 1, 0x91 if number.startswith("+") else 0x81))
            + bytes(encoded).ljust(10, b"\xff") + b"\xff\xff")


def pbr_banks(data):
    """Read only standard Type-1 ADN references; never guess a writable USIM.

    UID/PBC/ANR/EMAIL association and synchronisation metadata are not modified.
    The UI reports these phonebooks read-only until those update semantics are
    implemented. Classic EF_ADN may be appended safely in empty slots.
    """
    def tlvs(value):
        pos = 0
        while pos < len(value) and value[pos] != 0xFF:
            if pos + 2 > len(value):
                raise DeviceError("This USIM phonebook reference is malformed.")
            tag, length = value[pos], value[pos + 1]
            pos += 2
            if length & 0x80 or pos + length > len(value):
                raise DeviceError("This USIM phonebook reference format is unsupported.")
            yield tag, value[pos:pos + length]
            pos += length
    result = []
    for tag, nested in tlvs(data):
        if tag != 0xA8:
            continue
        for inner, value in tlvs(nested):
            if inner == 0xC0:
                if len(value) not in (2, 3):
                    raise DeviceError("This USIM ADN reference format is unsupported.")
                fid = int.from_bytes(value[:2], "big")
                if not 0x4F00 <= fid <= 0x4FFF or fid == 0x4F30:
                    raise DeviceError("This USIM ADN file identifier is unsupported.")
                result.append(fid)
    return result


def vcard_escape(value):
    return value.replace("\\", "\\\\").replace("\n", "\\n").replace(";", "\\;").replace(",", "\\,")


def vcard_unescape(value):
    result, escape = [], False
    for char in value:
        if escape:
            if char not in ("n", "N", "\\", ";", ","):
                raise DeviceError("The vCard uses an unsupported escape.")
            result.append("\n" if char in ("n", "N") else char)
            escape = False
        elif char == "\\":
            escape = True
        else:
            result.append(char)
    if escape:
        raise DeviceError("The vCard has an incomplete escape.")
    return "".join(result)


def export_vcards(contacts):
    if not contacts:
        raise DeviceError("There are no SIM contacts to export.")
    lines = []
    for row in contacts:
        if not row.get("callable") or not row.get("name"):
            raise DeviceError("Some SIM entries use extended or unsupported records; export would be incomplete.")
        lines.extend(("BEGIN:VCARD", "VERSION:3.0", "FN:" + vcard_escape(row["name"]),
                      "TEL;TYPE=CELL:" + row["number"], "END:VCARD"))
    # Fold UTF-8 at whole code points, at most 75 octets per physical line.
    folded = []
    for line in lines:
        part = ""
        for char in line:
            if len((part + char).encode("utf-8")) > 75:
                folded.append(part); part = " "
            part += char
        folded.append(part)
    return ("\r\n".join(folded) + "\r\n").encode("utf-8")


def import_vcards(data):
    if not isinstance(data, bytes) or not 1 <= len(data) <= 262144:
        raise DeviceError("Choose a vCard file no larger than 256 KiB.")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeError:
        raise DeviceError("The vCard must be UTF-8 encoded.") from None
    lines = []
    for line in text.splitlines():
        if line.startswith((" ", "\t")):
            if not lines:
                raise DeviceError("The vCard begins with an invalid continuation.")
            lines[-1] += line[1:]
        else:
            lines.append(line)
        if lines and len(lines[-1]) > 4096:
            raise DeviceError("The vCard has an oversized field.")
    rows, current = [], None
    for line in lines:
        if line == "BEGIN:VCARD":
            if current is not None:
                raise DeviceError("The vCard contains nested records.")
            current = {}
        elif line == "END:VCARD":
            if not current or current.get("version") not in ("3.0", "4.0") or "name" not in current or "number" not in current:
                raise DeviceError("Each vCard must be version 3.0/4.0 with one FN name and one TEL number.")
            rows.append({"name": contact_name(current["name"]), "number": phone_number(current["number"])})
            current = None
            if len(rows) > 256:
                raise DeviceError("Import at most 256 contacts at a time.")
        elif not line:
            continue
        elif current is None or ":" not in line:
            raise DeviceError("The vCard contains data outside a contact.")
        else:
            key, value = line.split(":", 1)
            kind = key.split(";", 1)[0].upper()
            field = {"VERSION": "version", "FN": "name", "TEL": "number"}.get(kind)
            if not field:
                continue
            if "ENCODING=" in key.upper() or "CHARSET=" in key.upper() or field in current:
                raise DeviceError("Use one UTF-8 name and one number per vCard; encoded or multiple fields are unsupported.")
            value = vcard_unescape(value)
            if kind == "TEL" and value.lower().startswith("tel:"):
                value = value[4:]
            current[field] = value
    if current is not None or not rows:
        raise DeviceError("The vCard is empty or incomplete.")
    return rows
