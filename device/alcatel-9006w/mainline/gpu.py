# SPDX-License-Identifier: GPL-2.0-only
"""Match the captured A306 to upstream Adreno clocks, IOMMU and firmware."""
import struct

STOCK_GPU = "/soc/qcom,kgsl-3d0@01c00000"


def cells(value):
    if len(value) % 4:
        raise ValueError("GPU DT cell array is truncated")
    return list(struct.unpack(">" + "I" * (len(value) // 4), value))


def capture_gpu(entries):
    paths = [STOCK_GPU] + [STOCK_GPU + "/qcom,gpu-pwrlevels/qcom,gpu-pwrlevel@" + str(i) for i in range(4)]
    nodes = entries[0]["nodes"]
    for path in paths:
        if path not in nodes or any(entry["nodes"].get(path) != nodes[path] for entry in entries[1:]):
            raise ValueError("captured board GPU variants disagree: " + path)
    gpu = nodes[STOCK_GPU]
    rates = [cells(nodes[path].get("qcom,gpu-freq", b"")) for path in paths[1:]]
    if (cells(gpu.get("qcom,chipid", b"")) != [0x03000600]
            or cells(gpu.get("reg", b"")) != [0x1c00000, 0x10000, 0x1c10000, 0x10000]
            or rates != [[400000000], [310000000], [200000000], [19200000]]):
        raise ValueError("GPU is not the measured A306 / 400 MHz 9006W profile")
    return {"stock_node": STOCK_GPU, "chip_id": "0x03000600", "family": "Adreno 306",
            "captured_clock_hz": [r[0] for r in rates],
            "upstream_compatible": "qcom,adreno-306.0",
            "firmware": ["qcom/a300_pfp.fw", "qcom/a300_pm4.fw"],
            "kernel_source": "Linux 6.12 msm8916.dtsi and adreno/a3xx_catalog.c",
            "hardware_tested": False}


def validate_gpu_dtb(dtb, parse_fdt):
    nodes = parse_fdt(dtb)
    candidates = [(path, prop) for path, prop in nodes.items()
                  if b"qcom,adreno-306.0" in prop.get("compatible", b"").split(b"\0")]
    if len(candidates) != 1:
        raise ValueError("compiled DT needs exactly one captured Adreno 306")
    path, gpu = candidates[0]
    check = path
    while check:
        if nodes.get(check, {}).get("status", b"okay\0") not in (b"okay\0", b"ok\0"):
            raise ValueError("Adreno or its parent remains disabled: " + check)
        check = check.rsplit("/", 1)[0] or "/" if check != "/" else ""
    if cells(gpu.get("reg", b"")) != [0x1c00000, 0x20000] or len(cells(gpu.get("iommus", b""))) != 4:
        raise ValueError("compiled GPU register/IOMMU wiring differs from MSM8916")
    handles = {cells(p["phandle"])[0]: (name, p) for name, p in nodes.items() if "phandle" in p}
    table = cells(gpu.get("operating-points-v2", b""))
    if len(table) != 1 or table[0] not in handles:
        raise ValueError("GPU operating point table is missing")
    opp_path, _ = handles[table[0]]
    rates = sorted(struct.unpack(">Q", p["opp-hz"])[0] for n, p in nodes.items()
                   if n.startswith(opp_path + "/") and len(p.get("opp-hz", b"")) == 8)
    if rates != [19200000, 400000000]:
        raise ValueError("GPU must use the upstream rates within the captured 400 MHz ceiling")
    return {"validated": True, "gpu_node": path, "opp_hz": rates,
            "presentation": "native EGL/GBM framebuffer, completed KMS page flips",
            "hardware_context_and_display_tested": False}
