# SPDX-License-Identifier: GPL-2.0-only
"""Match the captured A306 to upstream Adreno clocks, IOMMU and firmware."""
import struct

STOCK_GPU = "/soc/qcom,kgsl-3d0@01c00000"
GPU_DEVFREQ_REQUIRED = (
    "CONFIG_PM_DEVFREQ", "CONFIG_DEVFREQ_GOV_SIMPLE_ONDEMAND", "CONFIG_DEVFREQ_THERMAL",
)


def cells(value):
    if len(value) % 4:
        raise ValueError("GPU DT cell array is truncated")
    return list(struct.unpack(">" + "I" * (len(value) // 4), value))


def validate_gpu_config(config):
    """MSM requests simple_ondemand by name; the driver does not select it."""
    missing = [name for name in GPU_DEVFREQ_REQUIRED if config.get(name) != "y"]
    if missing:
        raise ValueError("Adreno GPU devfreq/cooling options must be built in: " + ", ".join(missing))
    return {"validated": True, "required_options": {name: "y" for name in GPU_DEVFREQ_REQUIRED},
            "governor": "simple_ondemand", "voltage_overrides": False}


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
    handles = {cells(p["phandle"])[0]: name for name, p in nodes.items() if "phandle" in p}
    supply = cells(gpu.get("vdd-supply", b""))
    power_path = handles.get(supply[0], "") if len(supply) == 1 else ""
    power = nodes.get(power_path, {})
    if (power.get("compatible") != b"qcom,gdsc\0"
            or power.get("regulator-name") != b"gdsc_oxili_gx\0"
            or cells(power.get("reg", b"")) != [0x185901c, 4]
            or any(entry["nodes"].get(power_path) != power for entry in entries[1:])):
        raise ValueError("captured GPU power is not the OXILI GDSC")
    return {"stock_node": STOCK_GPU, "chip_id": "0x03000600", "family": "Adreno 306",
            "captured_clock_hz": [r[0] for r in rates],
            "upstream_compatible": "qcom,adreno-306.0",
            "firmware": ["qcom/a300_pfp.fw", "qcom/a300_pm4.fw"],
            "power": {"stock_vdd_node": power_path, "stock_vdd_kind": "OXILI GDSC",
                      "upstream": "GCC OXILI_GDSC power domain", "voltage_override": None},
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
    power = cells(gpu.get("power-domains", b""))
    provider_path, provider = handles.get(power[0], ("", {})) if len(power) == 2 else ("", {})
    # Linux's qcom,gcc-msm8916.h assigns OXILI_GDSC index 5. The captured
    # downstream vdd-supply names this same GDSC rather than a PMIC rail.
    if (len(power) != 2 or power[1] != 5
            or provider.get("compatible") != b"qcom,gcc-msm8916\0"
            or cells(provider.get("#power-domain-cells", b"")) != [1]):
        raise ValueError("GPU must retain the upstream GCC OXILI GDSC power domain")
    if "vdd-supply" in gpu or "vddcx-supply" in gpu:
        raise ValueError("GPU named regulator overrides are not supported by the captured OXILI GDSC")
    table = cells(gpu.get("operating-points-v2", b""))
    if len(table) != 1 or table[0] not in handles:
        raise ValueError("GPU operating point table is missing")
    opp_path, _ = handles[table[0]]
    rates = sorted(struct.unpack(">Q", p["opp-hz"])[0] for n, p in nodes.items()
                   if n.startswith(opp_path + "/") and len(p.get("opp-hz", b"")) == 8)
    if rates != [19200000, 400000000]:
        raise ValueError("GPU must use the upstream rates within the captured 400 MHz ceiling")
    if any("opp-microvolt" in p for n, p in nodes.items() if n.startswith(opp_path + "/")):
        raise ValueError("GPU operating point voltages must not be guessed")
    return {"validated": True, "gpu_node": path, "opp_hz": rates,
            "power_domain_provider": provider_path, "power_domain": "OXILI_GDSC", "voltage_overrides": False,
            "presentation": "native EGL/GBM framebuffer, completed KMS page flips",
            "hardware_context_and_display_tested": False}
