# SPDX-License-Identifier: GPL-2.0-only
"""Translate the measured OEM remote-filesystem buffer without overlapping TZ."""
from __future__ import annotations

import struct

STOCK_RMTFS = "/soc/rmtfs_sharedmem"
STOCK_RFSA = ("/soc/qcom,dsp_sharedmem@8e6e0000", "/soc/qcom,mdm_sharedmem@8e6e0000")
BASE = 0x86680000
SIZE = 0x160000
CLIENT = 1


def cells(data):
    if len(data) % 4:
        raise ValueError("RMTFS memory property is not a complete cell array")
    return list(struct.unpack(">" + "I" * (len(data) // 4), data))


def capture_radio_memory(entries):
    if not entries:
        raise ValueError("captured RMTFS board entries are absent")
    nodes = entries[0]["nodes"]
    paths = [STOCK_RMTFS, *STOCK_RFSA, "/memory/external_image__region@0", "/memory/modem_adsp_region@0"]
    for path in paths:
        if path not in nodes or any(e["nodes"].get(path) != nodes[path] for e in entries[1:]):
            raise ValueError("captured RMTFS memory entries disagree or are absent: " + path)
    rmtfs = nodes[STOCK_RMTFS]
    if (rmtfs.get("compatible") != b"qcom,sharedmem-uio\0"
            or cells(rmtfs.get("reg", b"")) != [BASE, SIZE]
            or cells(rmtfs.get("qcom,client-id", b"")) != [CLIENT]):
        raise ValueError("captured RMTFS address, size or client differs from the reviewed layout")
    if any(cells(nodes[path].get("reg", b"")) != [BASE + SIZE, 0x20000] for path in STOCK_RFSA):
        raise ValueError("captured RFSA boundary differs from the RMTFS buffer end")
    if (cells(nodes["/memory/external_image__region@0"].get("reg", b"")) != [0, 0x86000000, 0, 0x800000]
            or cells(nodes["/memory/modem_adsp_region@0"].get("reg", b""))[:2] != [0, 0x86800000]):
        raise ValueError("captured trusted-memory/MPSS boundary differs")
    return {"source_node": STOCK_RMTFS, "base": BASE, "size": SIZE, "client_id": CLIENT,
            "rfsa_start": BASE + SIZE, "mpss_start": 0x86800000,
            "replaces_upstream_reservations": ["reserved@86680000", "rmtfs@86700000"],
            "hardware_modem_boot_verified": False, "writes_oem_nv": False}


def reserved_memory_dtsi(report):
    if report.get("base") != BASE or report.get("size") != SIZE or report.get("client_id") != CLIENT:
        raise ValueError("RMTFS rendering requires the reviewed captured memory contract")
    return ["\t\t/* Stock client1 needs 0x160000, exceeding the upstream 0xe0000. */",
            "\t\t/delete-node/ reserved@86680000;", "\t\t/delete-node/ rmtfs@86700000;",
            "\t\trmtfs@86680000 {", '\t\t\tcompatible = "qcom,rmtfs-mem";',
            "\t\t\treg = <0 0x86680000 0 0x160000>;", "\t\t\tno-map;",
            "\t\t\tqcom,client-id = <1>;", "\t\t};"]


def validate_radio_memory_dtb(dtb, parse_fdt):
    nodes = parse_fdt(dtb)
    matches = [(path, p) for path, p in nodes.items()
               if b"qcom,rmtfs-mem" in p.get("compatible", b"").split(b"\0")]
    if len(matches) != 1:
        raise ValueError("compiled DT needs exactly one RMTFS memory device")
    path, rmtfs = matches[0]
    if (path != "/reserved-memory/rmtfs@86680000" or rmtfs.get("status", b"okay\0") not in (b"okay\0", b"ok\0")
            or cells(rmtfs.get("reg", b"")) != [0, BASE, 0, SIZE]
            or cells(rmtfs.get("qcom,client-id", b"")) != [CLIENT] or "no-map" not in rmtfs
            or any(k in rmtfs for k in ("qcom,use-guard-pages", "qcom,vmid", "size"))):
        raise ValueError("compiled RMTFS memory does not match the captured buffer")
    for other_path, props in nodes.items():
        if other_path == path or not other_path.startswith("/reserved-memory/") or "reg" not in props:
            continue
        values = cells(props["reg"])
        if len(values) % 4:
            raise ValueError("reserved memory uses unexpected address/size cells")
        for i in range(0, len(values), 4):
            address = (values[i] << 32) | values[i + 1]
            length = (values[i + 2] << 32) | values[i + 3]
            if address < BASE + SIZE and BASE < address + length:
                raise ValueError("compiled RMTFS reservation overlaps " + other_path)
    rfsa = nodes.get("/reserved-memory/rfsa@867e0000", {})
    if cells(rfsa.get("reg", b"")) != [0, BASE + SIZE, 0, 0x20000]:
        raise ValueError("compiled RFSA reservation no longer follows RMTFS")
    return {"validated": True, "base": BASE, "size": SIZE, "client_id": CLIENT,
            "overlap_checked": True, "hardware_modem_boot_verified": False}
