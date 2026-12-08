#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Read embedded IKCONFIG without executing a kernel or external programs.

Supports an uncompressed kernel/IKCONFIG section and gzip streams embedded in
an ARM zImage. Gzip trailers and zImage/DT framing are kept separate. Unsupported
compression or a valid image without an identifiable section returns None.
An identified damaged section, conflicting configurations, or an inspection
resource limit raises ValueError. Returned text is not normalized.
"""
from __future__ import annotations

import re
import struct
import zlib

MAX_IMAGE_BYTES = 128 * 1024 * 1024
MAX_KERNEL_BYTES = 128 * 1024 * 1024
MAX_CONFIG_BYTES = 1024 * 1024
MAX_GZIP_CANDIDATES = 64
MAX_CONFIG_SECTIONS = 16
MAX_GZIP_HEADER_BYTES = 64 * 1024

_START = b"IKCFG_ST"
_END = b"IKCFG_ED"
_GZIP = b"\x1f\x8b\x08"
_SETTING = re.compile(r"CONFIG_[A-Za-z0-9_]+=.+")
_UNSET = re.compile(r"# CONFIG_[A-Za-z0-9_]+ is not set")


class _GzipProblem(ValueError):
    def __init__(self, message: str, decoded: bytes | bytearray = b"", oversized: bool = False,
                 expanded_bytes: int | None = None):
        super().__init__(message)
        self.has_config = _START in decoded
        self.expanded_bytes = len(decoded) if expanded_bytes is None else expanded_bytes
        self.oversized = oversized


def _gunzip(data: bytes, start: int, limit: int) -> tuple[bytes, int]:
    """Inflate one bounded member, checking header/footer CRCs and size.

    Parse framing separately from raw deflate so a damaged gzip footer cannot
    hide an already identifiable IKCONFIG section in the decoded payload.
    """
    header_end = min(len(data), start + MAX_GZIP_HEADER_BYTES)
    if start + 10 > len(data):
        raise _GzipProblem("truncated gzip header")
    if data[start:start + 3] != _GZIP or data[start + 3] & 0xE0:
        raise _GzipProblem("invalid gzip header")
    flags = data[start + 3]
    pos = start + 10
    if flags & 4:  # FEXTRA
        if pos + 2 > header_end:
            raise _GzipProblem("truncated gzip extra header")
        length = struct.unpack_from("<H", data, pos)[0]
        pos += 2 + length
        if pos > header_end:
            raise _GzipProblem("gzip extra header is truncated or exceeds header limit")
    for flag in (8, 16):  # FNAME, FCOMMENT
        if flags & flag:
            end = data.find(b"\0", pos, header_end)
            if end < 0:
                raise _GzipProblem("gzip name/comment is truncated or exceeds header limit")
            pos = end + 1
    if flags & 2:  # FHCRC is the low 16 bits of the header CRC32.
        if pos + 2 > header_end:
            raise _GzipProblem("truncated gzip header checksum")
        expected = struct.unpack_from("<H", data, pos)[0]
        if zlib.crc32(memoryview(data)[start:pos]) & 0xFFFF != expected:
            raise _GzipProblem("invalid gzip header checksum")
        pos += 2
    inflater = zlib.decompressobj(-zlib.MAX_WBITS)
    decoded = bytearray()
    pending = b""
    while not inflater.eof:
        if not pending and pos < len(data):
            end = min(pos + 64 * 1024, len(data))
            pending = memoryview(data)[pos:end]
            pos = end
        capacity = min(64 * 1024, limit - len(decoded) + 1)
        try:
            chunk = inflater.decompress(pending, capacity)
        except zlib.error as exc:
            # zlib may produce data internally before an error, without
            # returning it. Charge this call's output cap to the shared
            # budget, so repeated corrupt candidates cannot evade bounds.
            charged = len(decoded) + capacity
            raise _GzipProblem("invalid gzip deflate data", decoded,
                               charged > limit, charged) from exc
        decoded.extend(chunk)
        pending = inflater.unconsumed_tail
        if len(decoded) > limit:
            raise _GzipProblem("gzip expansion exceeds inspection limit", decoded, True)
        if not inflater.eof and not chunk and not pending and pos >= len(data):
            raise _GzipProblem("truncated gzip deflate data", decoded)
    footer = pos - len(inflater.unused_data)
    if footer + 8 > len(data):
        raise _GzipProblem("truncated gzip footer", decoded)
    crc, size = struct.unpack_from("<II", data, footer)
    if crc != zlib.crc32(decoded) & 0xFFFFFFFF:
        raise _GzipProblem("invalid gzip payload checksum", decoded)
    if size != len(decoded) & 0xFFFFFFFF:
        raise _GzipProblem("invalid gzip payload length", decoded)
    return bytes(decoded), footer + 8


def _config_text(data: bytes) -> str:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("IKCONFIG payload is not valid UTF-8 text") from exc
    if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", text):
        raise ValueError("IKCONFIG payload contains invalid control bytes")
    found = False
    for line in text.splitlines():
        if _SETTING.fullmatch(line) or _UNSET.fullmatch(line):
            found = True
        elif line.strip() and not line.startswith("#"):
            raise ValueError("IKCONFIG payload contains an invalid configuration line")
    if not found:
        raise ValueError("IKCONFIG payload has no kernel configuration settings")
    return text


def _sections(data: bytes) -> list[tuple[str, int, int]]:
    results: list[tuple[str, int, int]] = []
    pos = 0
    while (start := data.find(_START, pos)) >= 0:
        if len(results) >= MAX_CONFIG_SECTIONS:
            raise ValueError("too many embedded IKCONFIG sections")
        try:
            config, end = _gunzip(data, start + len(_START), MAX_CONFIG_BYTES)
        except _GzipProblem as exc:
            raise ValueError(f"malformed IKCONFIG section at offset {start}: {exc}") from exc
        if data[end:end + len(_END)] != _END:
            raise ValueError(f"IKCONFIG section at offset {start} has a missing or truncated end marker")
        pos = end + len(_END)
        results.append((_config_text(config), start, pos))
    return results


def extract_kernel_config(data: bytes) -> str | None:
    """Return the exact embedded .config, None if absent, or ValueError.

    The 128 MiB kernel expansion budget is shared across candidate gzip
    members; each config is limited to 1 MiB. Inspect only one outer gzip
    layer: IKCONFIG's own gzip section is decoded by its explicit markers.
    """
    if not isinstance(data, bytes):
        raise TypeError("kernel image must be bytes")
    if len(data) > MAX_IMAGE_BYTES:
        raise ValueError("kernel image exceeds inspection input limit")
    direct = _sections(data)
    result: str | None = None
    section_count = 0

    def accept(sections: list[tuple[str, int, int]]) -> None:
        nonlocal result, section_count
        section_count += len(sections)
        if section_count > MAX_CONFIG_SECTIONS:
            raise ValueError("too many embedded IKCONFIG sections")
        for text, _, _ in sections:
            if result is not None and result != text:
                raise ValueError("ambiguous kernel image contains differing IKCONFIG configurations")
            result = text

    accept(direct)
    remaining = MAX_KERNEL_BYTES
    pos = candidates = 0
    while (pos := data.find(_GZIP, pos)) >= 0:
        # A marker-identified config is not a second outer kernel container.
        enclosing = next((end for _, start, end in direct if start <= pos < end), None)
        if enclosing is not None:
            pos = enclosing
            continue
        candidates += 1
        if candidates > MAX_GZIP_CANDIDATES:
            raise ValueError("too many gzip candidates in kernel image")
        try:
            kernel, _ = _gunzip(data, pos, remaining)
        except _GzipProblem as exc:
            remaining -= exc.expanded_bytes
            if exc.oversized:
                raise ValueError("kernel gzip expansion exceeds inspection limit") from exc
            if exc.has_config:
                raise ValueError(f"malformed gzip kernel containing IKCONFIG: {exc}") from exc
            # A gzip signature can occur incidentally in binary code/data.
            pos += len(_GZIP)
            continue
        remaining -= len(kernel)
        accept(_sections(kernel))
        pos += len(_GZIP)
    return result
