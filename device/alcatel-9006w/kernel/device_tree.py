#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Bounded FDT/QCDT inspection and exact captured battery-data reconstruction."""
from __future__ import annotations

import hashlib
import itertools
from pathlib import Path
import re
import struct
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from boot_image import align, parse_stock, validate_fdt, validate_qcdt

MAX_DTB = 4 * 1024 * 1024
NAME = re.compile(r"[A-Za-z0-9,._+@#?-]+")
BATTERY_FILES = {
    "batterydata-scud-4v2-3240mah.dtsi": "/qcom,battery-data/qcom,scud-4v2-3240mAh-data",
    "batterydata-tcp046a2-1678260-vbms.dtsi": "/qcom,battery-data/qcom,tcp046a2-1678260-vbms-data",
    "batterydata-tcp046a1-1678261-vbms.dtsi": "/qcom,battery-data/qcom,tcp046a1-1678261-vbms-data",
}
HANDLE_PROPERTIES = {"phandle", "linux,phandle"}


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def parse_fdt(data: bytes) -> dict[str, dict[str, bytes]]:
    if len(data) > MAX_DTB:
        raise ValueError("DTB exceeds inspection limit")
    validate_fdt(data)
    _, total, start, strings, _, _, _, _, strings_size, structure_size = struct.unpack_from(">10I", data)
    end = start + structure_size
    string_end = strings + strings_size
    nodes: dict[str, dict[str, bytes]] = {}
    stack: list[str] = []
    position = start
    while position + 4 <= end:
        token, = struct.unpack_from(">I", data, position)
        position += 4
        if token == 1:
            zero = data.find(b"\0", position, end)
            if zero < 0 or len(stack) >= 64:
                raise ValueError("unterminated or excessively nested DT node")
            name = data[position:zero].decode("ascii")
            if (not stack and name) or (stack and not NAME.fullmatch(name)):
                raise ValueError("invalid DT node name")
            stack.append(name)
            path = "/" + "/".join(stack[1:])
            if path in nodes or len(nodes) >= 8192:
                raise ValueError("duplicate DT node or node limit exceeded")
            nodes[path] = {}
            position = align(zero + 1, 4)
        elif token == 2:
            if not stack:
                raise ValueError("unbalanced DT node end")
            stack.pop()
        elif token == 3:
            if not stack or position + 8 > end:
                raise ValueError("invalid DT property")
            length, name_offset = struct.unpack_from(">II", data, position)
            position += 8
            name_start = strings + name_offset
            zero = data.find(b"\0", name_start, string_end) if name_start < string_end else -1
            if zero < 0 or position + length > end:
                raise ValueError("DT property exceeds block bounds")
            name = data[name_start:zero].decode("ascii")
            if not NAME.fullmatch(name):
                raise ValueError("invalid DT property name")
            properties = nodes["/" + "/".join(stack[1:])]
            if name in properties:
                raise ValueError("duplicate DT property")
            properties[name] = data[position:position + length]
            position = align(position + length, 4)
        elif token == 4:
            pass
        elif token == 9:
            if stack or "/" not in nodes:
                raise ValueError("incomplete DT structure")
            return nodes
        else:
            raise ValueError(f"unknown DT structure token {token}")
    raise ValueError("DT structure has no final token")


def qcdt_entries(data: bytes) -> list[dict]:
    if validate_qcdt(data) != 3:
        raise ValueError("9006W source build requires captured QCDT version 3")
    count, = struct.unpack_from("<I", data, 8)
    if count > 64:
        raise ValueError("too many board selection entries")
    result = []
    for index in range(count):
        values = struct.unpack_from("<10I", data, 12 + 40 * index)
        offset, size = values[-2:]
        blob = data[offset:offset + size]
        total = validate_fdt(blob)
        blob = blob[:total]
        result.append({"ids": values[:8], "dtb": blob, "nodes": parse_fdt(blob)})
    if len({entry["ids"] for entry in result}) != len(result):
        raise ValueError("duplicate QCDT selection IDs")
    return result


def stock_tree(stock: bytes) -> tuple[dict, bytes, list[dict]]:
    metadata = parse_stock(stock)
    if metadata["kernel_arch"] != "arm" or metadata["dt_version"] != 3:
        raise ValueError("requires the actual ARM32 9006W stock boot with separate QCDTv3")
    qcdt = stock[metadata["dt_offset"]:metadata["dt_offset"] + metadata["dt_size"]]
    return metadata, qcdt, qcdt_entries(qcdt)


def subtree(nodes: dict, prefix: str) -> dict[str, dict[str, bytes]]:
    if prefix not in nodes:
        raise ValueError(f"captured board data is missing {prefix}")
    selected = {path[len(prefix):]: {key: value for key, value in properties.items()
                                  if key not in HANDLE_PROPERTIES}
                for path, properties in nodes.items()
                if path == prefix or path.startswith(prefix + "/")}
    # These calibration tables contain only value arrays and strings. A raw
    # phandle reference would need a symbolic binding, not a copied integer.
    for properties in selected.values():
        if any(key.endswith(("-supply", "-gpios")) or key in ("interrupt-parent", "clocks")
               for key in properties):
            raise ValueError("battery subtree contains an unexpected hardware reference")
    return selected


def subtree_hash(selected: dict) -> str:
    data = bytearray()
    for path, properties in sorted(selected.items()):
        data.extend(path.encode() + b"\0")
        for key, value in sorted(properties.items()):
            data.extend(key.encode() + b"\0" + struct.pack(">I", len(value)) + value)
    return digest(bytes(data))


def battery_includes(entries: list[dict], stock_sha256: str) -> dict[str, tuple[str, str]]:
    result = {}
    for filename, prefix in BATTERY_FILES.items():
        selected = subtree(entries[0]["nodes"], prefix)
        expected_hash = subtree_hash(selected)
        if any(subtree_hash(subtree(entry["nodes"], prefix)) != expected_hash for entry in entries[1:]):
            raise ValueError("captured QCDT entries disagree about battery calibration")
        lines = ["/* Generated from the user's captured stock QCDT, not guessed battery data.",
                 f" * Stock boot SHA256: {stock_sha256}",
                 f" * Subtree: {prefix}", f" * Property SHA256: {expected_hash}",
                 " * Numeric phandle definitions are omitted; no references are present.",
                 " */"]

        def emit(relative: str, level: int):
            name = prefix.rsplit("/", 1)[1] if not relative else relative.rsplit("/", 1)[1]
            lines.append("\t" * level + name + " {")
            for key, value in selected[relative].items():
                indent = "\t" * (level + 1)
                if not value:
                    lines.append(indent + key + ";")
                else:
                    lines.append(indent + key + " = [")
                    for offset in range(0, len(value), 24):
                        lines.append(indent + "\t" + value[offset:offset + 24].hex(" "))
                    lines.append(indent + "];")
            children = [path for path in selected if path and path.rsplit("/", 1)[0] == relative]
            for child in children:
                emit(child, level + 1)
            lines.append("\t" * level + "};")
        emit("", 0)
        result[filename] = ("\n".join(lines) + "\n", expected_hash)
    return result


def cells(value: bytes, width: int) -> list[tuple[int, ...]]:
    if not value or len(value) % (4 * width):
        raise ValueError("invalid board identification cells")
    return list(struct.iter_unpack(">" + "I" * width, value))


def build_qcdt(dtb: bytes, page: int, captured_entries: list[dict]) -> tuple[bytes, dict]:
    if page < 512 or page > 65536 or page & (page - 1):
        raise ValueError("invalid QCDT page size")
    if not captured_entries:
        raise ValueError("captured QCDT has no board selection entries")
    nodes = parse_fdt(dtb)
    root = nodes["/"]
    msm_ids = cells(root["qcom,msm-id"], 2)
    board_ids = cells(root["qcom,board-id"], 2)
    pmic_ids = cells(root["qcom,pmic-id"], 4) if "qcom,pmic-id" in root else [(0, 0, 0, 0)]
    ids = sorted((chip, board, subtype, revision, *pmic)
                 for (chip, revision), (board, subtype), pmic
                 in itertools.product(msm_ids, board_ids, pmic_ids))
    captured_ids = sorted(entry["ids"] for entry in captured_entries)
    if ids != captured_ids:
        raise ValueError(f"source DT selection IDs differ from captured QCDT: {ids!r} != {captured_ids!r}")
    reference = captured_entries[0]["nodes"]
    comparisons = []
    for path, properties in reference.items():
        if "hx8279a" in path:
            keys = ("qcom,mdss-dsi-panel-width", "qcom,mdss-dsi-panel-height",
                    "qcom,mdss-dsi-panel-type", "qcom,mdss-dsi-panel-name")
        elif path.endswith("/goodix@5d"):
            keys = ("compatible", "reg", "goodix,panel-coords", "goodix,display-coords", "goodix,product-id")
        else:
            continue
        for key in keys:
            if key in properties:
                same = nodes.get(path, {}).get(key) == properties[key]
                comparisons.append({"node": path, "property": key, "matches_stock": same})
                if not same:
                    raise ValueError(f"source DT differs in required panel/touch property {path}:{key}")
    if not comparisons:
        raise ValueError("captured DT has no expected panel/touch evidence")
    for prefix in BATTERY_FILES.values():
        if subtree_hash(subtree(nodes, prefix)) != subtree_hash(subtree(reference, prefix)):
            raise ValueError(f"rebuilt battery data differs from captured properties: {prefix}")
    offset = align(12 + 40 * len(ids), page)
    image = bytearray(offset)
    struct.pack_into("<4sII", image, 0, b"QCDT", 3, len(ids))
    for index, entry in enumerate(ids):
        # Qualcomm dtbTool v3 records each slot's page-aligned size. The FDT
        # header retains the exact payload size; preserve both conventions.
        struct.pack_into("<10I", image, 12 + 40 * index, *entry, offset, align(len(dtb), page))
    image.extend(dtb)
    image.extend(bytes(align(len(image), page) - len(image)))
    validate_qcdt(bytes(image))
    return bytes(image), {"selection_ids": ids, "selection_ids_match_stock": True,
                          "panel_touch_comparisons": comparisons, "battery_property_bytes_match_stock": True,
                          "compiled_dtb_sha256": digest(dtb), "compiled_dtb_bytes": len(dtb),
                          "compiled_dtb_matches_all_captured_payloads": all(dtb == entry["dtb"] for entry in captured_entries)}
