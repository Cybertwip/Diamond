#!/usr/bin/env python3
"""Read-only verifier for the pinned, publicly collected Pixi2-7TMO loader.

Requires Python 3 and cryptography. Does not contact a device or modify input.
Qualcomm signature encoding reference: Secure Boot and Image Authentication,
2016 technical overview, pages 11-13.
"""
import argparse
import hashlib
import json
from pathlib import Path
import struct

from cryptography import x509
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.x509.oid import NameOID

EXPECTED_FILE_SHA256 = "9da07dbe925d832a93a9aae02b7a3f1837adce443f8af4833d38d65c606c74c4"
EXPECTED_ROOT_SHA256 = "56b7ce50c89798f11269c4c036176acb33e49eb64abb9a168eba81d19c0572b7"
SOURCE_COMMIT = "16dec5ec2bac1900f4c410d2e7c72a2df8945759"
SOURCE_PATH = "Pixi2-7TMO/PIXI2-7TMO_NPRG.bin"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def verify(path):
    data = path.read_bytes()
    file_hash = hashlib.sha256(data).hexdigest()
    require(file_hash == EXPECTED_FILE_SHA256, "Input is not the pinned loader")
    require(data[:6] == b"\x7fELF\x01\x01", "Expected ELF32 little-endian image")
    require(struct.unpack_from("<H", data, 18)[0] == 40, "Expected ARM ELF")
    phoff = struct.unpack_from("<I", data, 28)[0]
    phentsize, phnum = struct.unpack_from("<HH", data, 42)
    require(phentsize == 32 and phnum == 3, "Unexpected ELF program-header layout")
    phdrs = [struct.unpack_from("<8I", data, phoff + i * phentsize) for i in range(phnum)]
    hash_offset, hash_physical = phdrs[1][1], phdrs[1][3]
    header = struct.unpack_from("<10I", data, hash_offset)
    image_id, version, _, dest, total, hash_bytes, sig_addr, sig_size, cert_addr, cert_size = header
    require(image_id == 13 and version == 3, "Unexpected MBN image/version")
    require(hash_bytes == phnum * 32 and sig_size == 256, "Unexpected hash/signature sizes")
    require(total == hash_bytes + sig_size + cert_size, "Inconsistent MBN total size")
    require(dest == hash_physical + 40, "Inconsistent MBN destination address")
    sig_offset = hash_offset + 40 + hash_bytes
    cert_offset = sig_offset + sig_size
    require(sig_addr == hash_physical + sig_offset - hash_offset, "Inconsistent signature address")
    require(cert_addr == hash_physical + cert_offset - hash_offset, "Inconsistent certificate address")
    require(cert_offset + cert_size <= len(data), "Certificate region out of bounds")

    certs, cert_entries = [], []
    cursor = cert_offset
    for index in range(3):
        require(data[cursor:cursor + 2] == b"\x30\x82", "Unexpected DER certificate prefix")
        length = int.from_bytes(data[cursor + 2:cursor + 4], "big") + 4
        require(cursor + length <= cert_offset + cert_size, "DER certificate out of bounds")
        der = data[cursor:cursor + length]
        cert = x509.load_der_x509_certificate(der)
        certs.append(cert)
        cert_entries.append({
            "index": index,
            "role": ["attestation", "intermediate", "root"][index],
            "file_offset": cursor,
            "file_offset_hex": hex(cursor),
            "der_length": length,
            "der_sha256": hashlib.sha256(der).hexdigest(),
            "subject": cert.subject.rfc4514_string(),
            "issuer": cert.issuer.rfc4514_string(),
            "signature_hash": cert.signature_hash_algorithm.name,
            "not_before": cert.not_valid_before_utc.isoformat(),
            "not_after": cert.not_valid_after_utc.isoformat(),
        })
        cursor += length

    for index, issuer_index in [(0, 1), (1, 2), (2, 2)]:
        cert = certs[index]
        issuer = certs[issuer_index]
        require(cert.issuer == issuer.subject, "Certificate issuer name mismatch")
        issuer.public_key().verify(cert.signature, cert.tbs_certificate_bytes,
                                   padding.PKCS1v15(), cert.signature_hash_algorithm)
        cert_entries[index]["signature_verified"] = True
        cert_entries[index]["verified_against_certificate_index"] = issuer_index
    require(cert_entries[2]["der_sha256"] == EXPECTED_ROOT_SHA256,
            "Root certificate differs from the independently published 9006W hash")

    ou_fields = {}
    for item in certs[0].subject.get_attributes_for_oid(NameOID.ORGANIZATIONAL_UNIT_NAME):
        parts = item.value.split()
        if len(parts) == 3:
            ou_fields[parts[2]] = parts[1]
    sw_id = int(ou_fields["SW_ID"], 16)
    hw_id = int(ou_fields["HW_ID"], 16)
    require(sw_id == 3 and hw_id == 0x007050E100420015, "Unexpected signed software/hardware identity")
    require(int(ou_fields["SW_SIZE"], 16) == 40 + hash_bytes, "Signed size metadata mismatch")

    segment_checks = []
    for index in range(phnum):
        embedded = data[hash_offset + 40 + index * 32:hash_offset + 72 + index * 32]
        if index == 1:
            require(embedded == bytes(32), "Hash segment self-entry must be zero")
            segment_checks.append({"program_header_index": index, "kind": "hash-segment self-entry",
                                   "result": "zero entry validated"})
            continue
        offset, size = phdrs[index][1], phdrs[index][4]
        require(offset + size <= len(data), "ELF segment out of bounds")
        computed = hashlib.sha256(data[offset:offset + size]).digest()
        require(computed == embedded, "ELF segment hash mismatch")
        segment_checks.append({"program_header_index": index, "file_offset": offset,
                               "file_length": size, "sha256": computed.hex(), "result": "passed"})

    # Qualcomm's legacy PKCS1-v1.5 variant: SHA256(SW_ID/HW_ID-bound hash)
    # with EM = 00 01 FF...FF 00 HM, without an ASN.1 DigestInfo prefix.
    signed_region = data[hash_offset:sig_offset]
    h0 = hashlib.sha256(signed_region).digest()
    h1 = hashlib.sha256((sw_id ^ 0x3636363636363636).to_bytes(8, "big") + h0).digest()
    hm = hashlib.sha256((hw_id ^ 0x5c5c5c5c5c5c5c5c).to_bytes(8, "big") + h1).digest()
    pub = certs[0].public_key().public_numbers()
    encoded_message = pow(int.from_bytes(data[sig_offset:cert_offset], "big"), pub.e, pub.n).to_bytes(sig_size, "big")
    expected_message = b"\x00\x01" + b"\xff" * (sig_size - 3 - len(hm)) + b"\x00" + hm
    require(encoded_message == expected_message, "Qualcomm hash-segment signature mismatch")

    return {
        "source_repository": "https://github.com/programmer-collection/alcatel",
        "source_commit": SOURCE_COMMIT,
        "source_file": SOURCE_PATH,
        "source_url": f"https://github.com/programmer-collection/alcatel/blob/{SOURCE_COMMIT}/{SOURCE_PATH}",
        "file_size": len(data), "file_sha256": file_hash,
        "format": "ELF32 little-endian ARM EABI5",
        "mbn_hash_header_offset": hash_offset, "mbn_version": version,
        "sahara_image_id": image_id, "signed_region_size": len(signed_region),
        "signature_offset": sig_offset, "signature_size": sig_size,
        "signed_identities": ou_fields,
        "hw_id_canonical": f"{hw_id:016X}",
        "hw_id_reversed_byte_display": hw_id.to_bytes(8, "big")[::-1].hex().upper(),
        "root_certificate_sha256": EXPECTED_ROOT_SHA256,
        "certificates": cert_entries, "segment_hash_checks": segment_checks,
        "qualcomm_hash_segment_signature": {"result": "passed", "hash": "sha256",
                                             "signed_digest": hm.hex()},
        "independent_device_log_url": "https://forum.gsmhosting.com/vbb/f826/report-bugs-issues-nck-box-dongle-premium-v2-here-1331248-print/index82.html",
        "independent_log_model": "9006W-2ATBUS1",
        "signature_specification_url": "https://www.qualcomm.com/content/dam/qcomm-martech/dm-assets/documents/secure-boot-image-authentication_11.30.16.pdf",
        "signature_specification_pages": [11, 12, 13],
        "hardware_execution_tested": False,
        "measured_partition_geometry_available": False,
        "compatibility_conclusion": "Cryptographically intact loader whose signed hardware identity and root certificate match the cited 9006W-2ATBUS1 report; not yet executed on the user's unit.",
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("loader", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = json.dumps(verify(args.loader), indent=2) + "\n"
    if args.output:
        with args.output.open("x", encoding="utf-8") as out:
            out.write(report)
    else:
        print(report, end="")
