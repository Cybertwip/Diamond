#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Translate bounded, measured 9006W data into upstream DT and DRM inputs."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import struct
import sys

from hardware import capture_hardware
from boot_keys import capture_boot_recovery
from gpu import capture_gpu
from touch import capture_touch_mount
from radio_memory import capture_radio_memory, reserved_memory_dtsi

BOARD = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BOARD / "kernel"))
from device_tree import parse_fdt, stock_tree
sys.path.insert(0, str(BOARD))
from boot_image import align, validate_qcdt

PANEL_PREFIX = "/soc/qcom,mdss_mdp@1a00000/"
PANEL_PATHS = {
    "hx8279a": PANEL_PREFIX + "qcom,mdss_dsi_hx8279a_wsvga_video",
    "txd-boe": PANEL_PREFIX + "qcom,mdss_dsi_hx8279a_txd_boe_wsvga_video",
}
CTRL_PATH = "/soc/qcom,mdss_dsi@1a98000"
TOUCH_PATH = "/soc/i2c@78b9000/goodix@5d"
PANEL_POWER_GPIOS = {"power-gpios": 119, "bias-positive-gpios": 113, "bias-negative-gpios": 114}


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def u32(data: bytes) -> list[int]:
    if len(data) % 4:
        raise ValueError("captured DT property is not a cell array")
    return list(struct.unpack(">" + "I" * (len(data) // 4), data))


def text(data: bytes) -> str:
    if not data.endswith(b"\0") or b"\0" in data[:-1]:
        raise ValueError("expected one captured DT string")
    return data[:-1].decode("ascii")


def scalar(properties: dict, name: str) -> int:
    result = u32(properties[name])
    if len(result) != 1:
        raise ValueError(f"expected one cell for {name}")
    return result[0]


def dcs_commands(data: bytes) -> list[dict]:
    """Decode only the DCS short writes actually used by these two panels."""
    if not data or len(data) > 65536:
        raise ValueError("invalid captured panel command stream length")
    result = []
    cursor = 0
    while cursor < len(data):
        if cursor + 7 > len(data):
            raise ValueError("truncated MDSS DSI command header")
        kind, last, channel, ack, delay, size = struct.unpack_from(">5BH", data, cursor)
        cursor += 7
        if kind not in (0x05, 0x15) or last not in (0, 1) or channel or ack or size != 2:
            raise ValueError("panel stream uses an unsupported DSI packet; do not guess its translation")
        if cursor + size > len(data):
            raise ValueError("truncated MDSS DSI command payload")
        payload = data[cursor:cursor + size]
        cursor += size
        if kind == 0x05 and payload[1] != 0:
            raise ValueError("DCS short-write padding is not zero")
        # The vendor encodes DCS no-parameter writes as command + zero pad.
        payload = payload[:1] if kind == 0x05 else payload
        result.append({"packet_type": kind, "bytes": list(payload), "delay_ms": delay})
    if len(result) > 1024:
        raise ValueError("too many captured panel commands")
    return result


def render_panel_header(stock_sha, panel_name, init_delay_us, dimensions, commands, reset):
    hdisplay = dimensions["panel-width"]
    hstart = hdisplay + dimensions["h-front-porch"]
    hend = hstart + dimensions["h-pulse-width"]
    htotal = hend + dimensions["h-back-porch"]
    vdisplay = dimensions["panel-height"]
    vstart = vdisplay + dimensions["v-front-porch"]
    vend = vstart + dimensions["v-pulse-width"]
    vtotal = vend + dimensions["v-back-porch"]
    pixel_hz = htotal * vtotal * dimensions["panel-framerate"]
    header = ["/* Generated from captured stock boot; do not hand-edit. */",
              f"/* Stock SHA256: {stock_sha} */",
              f"#define DIAMOND_HX_PANEL_NAME {json.dumps(panel_name)}",
              f"#define DIAMOND_HX_INIT_DELAY_US {init_delay_us}"]
    for state in ("on", "off"):
        records = commands[state]
        header.append(f"static const struct diamond_hx_command diamond_hx_{state}[] = {{")
        for record in records:
            payload = ", ".join(f"0x{value:02x}" for value in record["bytes"])
            header.append(f"\t{{ {len(record['bytes'])}, {record['delay_ms']}, {{ {payload} }} }},")
        header.append("};")
    header += ["static const struct diamond_hx_reset diamond_hx_reset_sequence[] = {"]
    header += [f"\t{{ {level}, {delay} }}," for level, delay in reset]
    header += ["};", "static const struct drm_display_mode diamond_hx_mode = {",
               f"\t.clock = {(pixel_hz + 500) // 1000},",
               f"\t.hdisplay = {hdisplay}, .hsync_start = {hstart}, .hsync_end = {hend}, .htotal = {htotal},",
               f"\t.vdisplay = {vdisplay}, .vsync_start = {vstart}, .vsync_end = {vend}, .vtotal = {vtotal},",
               "};"]
    return "\n".join(header) + "\n", pixel_hz


def render_memory_dtsi(memory, radio_memory):
    if memory["external"] != {"base": 0x86000000, "size": 0x800000} or memory["modem"]["base"] != 0x86800000:
        raise ValueError("capture does not match the upstream MSM8916 trusted-memory layout")
    dtsi = ["/* Generated from captured 9006W board selection and memory. */", "/ {",
            "\tqcom,msm-id = <206 0>, <248 0>, <249 0>, <250 0>;",
            "\tqcom,board-id = <8 0>;", "\tqcom,pmic-id = <0 0 0 0>;",
            "\treserved-memory {"]
    dtsi += reserved_memory_dtsi(radio_memory)
    # The stock peripheral reservation belongs to WCNSS. Keep one reservation,
    # bind it to remoteproc, and do not allocate a second overlapping region.
    for key in ("splash",):
        base, size = memory[key]["base"], memory[key]["size"]
        dtsi += [f"\t\t{key}@{base:x} {{", f"\t\t\treg = <0 0x{base:x} 0 0x{size:x}>;",
                 "\t\t\tno-map;", "\t\t};"]
    dtsi += ["\t};", "};", "&mpss_mem {",
             f"\treg = <0 0x{memory['modem']['base']:x} 0 0x{memory['modem']['size']:x}>;", "};"]
    if memory["peripheral"] != {"base": 0x8bd00000, "size": 0x600000}:
        raise ValueError("captured WCNSS memory needs a new reviewed translation")
    dtsi += ["&wcnss_mem {", "\t/delete-property/ size;", "\t/delete-property/ alignment;",
             "\t/delete-property/ alloc-ranges;", "\treg = <0 0x8bd00000 0 0x600000>;",
             '\tstatus = "okay";', "};", "&pm8916_0 {", "\tpower-monitor {",
             "\t\talcatel,battery-id-pullup-ohms = <100000>;",
             "\t\talcatel,battery-id-reference-microvolt = <1800000>;", "\t};", "};"]
    return "\n".join(dtsi) + "\n"


def generate(stock: bytes, panel_choice: str = "preferred") -> tuple[str, str, dict, dict, list[dict]]:
    meta, qcdt, entries = stock_tree(stock)
    touch_mount = capture_touch_mount(stock)
    nodes = entries[0]["nodes"]
    hardware = capture_hardware(entries)
    radio_memory = capture_radio_memory(entries)
    gpu = capture_gpu(entries)
    boot_recovery = capture_boot_recovery(entries)
    if sorted(entry["ids"] for entry in entries) != [
            (chip, 8, 0, 0, 0, 0, 0, 0) for chip in (206, 248, 249, 250)]:
        raise ValueError("stock QCDT does not have the captured 9006W board selection tuples")
    required = [CTRL_PATH, TOUCH_PATH, *PANEL_PATHS.values(),
                "/soc/usb@78d9000", "/memory/modem_adsp_region@0",
                "/memory/pheripheral_region@0", "/memory/external_image__region@0",
                "/memory/splash_region@83000000"]
    for path in required:
        if path not in nodes or any(entry["nodes"].get(path) != nodes[path] for entry in entries[1:]):
            raise ValueError(f"captured board entries disagree or lack required wiring: {path}")
    handles = {scalar(props, "phandle"): path for path, props in nodes.items() if "phandle" in props}
    ctrl = nodes[CTRL_PATH]
    touch = nodes[TOUCH_PATH]
    preferred_path = handles.get(scalar(ctrl, "qcom,dsi-pref-prim-pan"))
    if preferred_path not in PANEL_PATHS.values():
        raise ValueError("captured preferred panel is not one of the verified 9006W variants")
    preferred = next(name for name, path in PANEL_PATHS.items() if path == preferred_path)
    if panel_choice == "preferred":
        panel_choice = preferred
    if panel_choice not in PANEL_PATHS:
        raise ValueError("panel must be preferred, hx8279a, or txd-boe")
    panel = nodes[PANEL_PATHS[panel_choice]]
    if (text(touch["goodix,product-id"]) != "967" or scalar(touch, "reg") != 0x5d
            or u32(touch["interrupts"]) != [117, 2]
            or u32(touch["goodix,display-coords"]) != [0, 0, 600, 1024]):
        raise ValueError("stock touchscreen does not match the supported GT967 wiring")
    gpios = {}
    for label, properties, key, expected in [
            ("panel_reset", ctrl, "qcom,platform-reset-gpio", 25),
            ("panel_power", ctrl, "qcom,platform-power-en-gpio", 119),
            ("panel_bias_positive", ctrl, "qcom,platform-bias-enp-gpio", 113),
            ("panel_bias_negative", ctrl, "qcom,platform-bias-enn-gpio", 114),
            ("touch_reset", touch, "reset-gpios", 12),
            ("touch_interrupt", touch, "interrupt-gpios", 117)]:
        values = u32(properties[key])
        if len(values) != 3 or values[1:] != [expected, 0]:
            raise ValueError(f"unexpected captured GPIO wiring: {key}")
        controller = handles.get(values[0], "")
        if not controller.endswith("/pinctrl@1000000") and not controller.endswith("/gpio@1000000"):
            # The original Qualcomm node is named qcom,msm-gpio@1000000.
            if "1000000" not in controller or "gpio" not in controller:
                raise ValueError(f"captured {key} does not reference TLMM")
        gpios[label] = {"controller": controller, "pin": values[1], "flags": values[2]}
    if scalar(ctrl, "vdd-supply") != scalar(touch, "vdd-supply"):
        raise ValueError("captured panel and touch no longer share L17")
    for key, expected in [("vdd-supply", "l17"), ("vddio-supply", "l6"), ("vdda-supply", "l2")]:
        regulator_path = handles.get(scalar(ctrl, key), "")
        properties = nodes.get(regulator_path, {})
        regulator_name = properties.get("regulator-name", b"")
        if expected.encode() not in regulator_path.encode() and expected.encode() not in regulator_name:
            raise ValueError(f"captured DSI supply {key} is not PM8916 {expected}")
    if u32(nodes["/soc/usb@78d9000"]["qcom,hsusb-otg-phy-init-seq"]) != [
            0x44, 0x80, 0x62, 0x81, 0x24, 0x82, 0x13, 0x83, 0xffffffff]:
        raise ValueError("captured USB PHY settings require a new reviewed translation")
    dimensions = {name: scalar(panel, "qcom,mdss-dsi-" + name) for name in (
        "panel-width", "panel-height", "h-front-porch", "h-back-porch", "h-pulse-width",
        "v-front-porch", "v-back-porch", "v-pulse-width", "panel-framerate", "bpp")}
    if (dimensions["panel-width"], dimensions["panel-height"], dimensions["bpp"]) != (600, 1024, 24):
        raise ValueError("unsupported panel geometry or pixel format")
    if (text(panel["qcom,mdss-dsi-panel-type"]) != "dsi_video_mode"
            or text(panel["qcom,mdss-dsi-traffic-mode"]) != "burst_mode"
            or text(panel["qcom,mdss-dsi-lane-map"]) != "lane_map_0123"
            or scalar(panel, "qcom,mdss-dsi-h-sync-pulse") != 1
            or "qcom,mdss-dsi-bllp-eof-power-mode" not in panel
            or "qcom,mdss-dsi-bllp-power-mode" not in panel
            or any("qcom,mdss-dsi-lane-" + str(lane) + "-state" not in panel for lane in range(4))):
        raise ValueError("unsupported DSI transfer configuration")
    if (text(panel["qcom,mdss-dsi-bl-pmic-control-type"]) != "bl_ctrl_pwm"
            or scalar(panel, "qcom,mdss-dsi-bl-pmic-pwm-frequency") != 33
            or scalar(panel, "qcom,mdss-dsi-bl-pmic-bank-select") != 0
            or u32(panel["qcom,mdss-dsi-pwm-gpio"])[1:] != [4, 0]):
        raise ValueError("captured backlight requires a new reviewed translation")
    if scalar(panel, "qcom,mdss-dsi-init-delay-us") > 1000000:
        raise ValueError("captured panel initialization delay exceeds its bound")
    for state in ("on", "off"):
        if text(panel[f"qcom,mdss-dsi-{state}-command-state"]) != "dsi_lp_mode":
            raise ValueError("panel command mode must be low-power DSI")
    commands = {state: dcs_commands(panel[f"qcom,mdss-dsi-{state}-command"])
                for state in ("on", "off")}
    reset_cells = u32(panel["qcom,mdss-dsi-reset-sequence"])
    if len(reset_cells) < 2 or len(reset_cells) > 32 or len(reset_cells) % 2:
        raise ValueError("invalid captured reset sequence")
    reset = list(zip(reset_cells[::2], reset_cells[1::2]))
    if any(level not in (0, 1) or delay > 1000 for level, delay in reset):
        raise ValueError("unsupported reset level or delay")
    panel_name = text(panel["qcom,mdss-dsi-panel-name"])
    header, pixel_hz = render_panel_header(sha(stock), panel_name, scalar(panel, "qcom,mdss-dsi-init-delay-us"), dimensions, commands, reset)
    memory = {}
    for name, path in [("external", "/memory/external_image__region@0"),
                       ("modem", "/memory/modem_adsp_region@0"),
                       ("peripheral", "/memory/pheripheral_region@0"),
                       ("splash", "/memory/splash_region@83000000")]:
        values = u32(nodes[path]["reg"])
        if len(values) != 4 or values[0] or values[2] or not values[3]:
            raise ValueError("unsupported captured memory carveout")
        memory[name] = {"base": values[1], "size": values[3]}
    captured_dtsi = render_memory_dtsi(memory, radio_memory)
    power_evidence_bytes = Path(__file__).with_name("panel-power-evidence.json").read_bytes()
    power_evidence = json.loads(power_evidence_bytes)
    report = {
        "schema": "diamond.alcatel9006w.mainline-captured.v1", "stock_boot_sha256": sha(stock),
        "stock_qcdt_sha256": sha(qcdt), "selection_ids": [list(entry["ids"]) for entry in entries],
        "panel_variant": panel_choice, "captured_preferred_panel_variant": preferred,
        "panel_variant_selection": "captured preferred phandle" if panel_choice == preferred else "explicit override",
        "live_bootloader_panel_selection_verified": False,
        "panel_name": panel_name, "panel_node": PANEL_PATHS[panel_choice], "panel_timings": dimensions,
        "panel_pixel_clock_hz": pixel_hz, "panel_clock_khz_rounded": (pixel_hz + 500) // 1000,
        "panel_command_counts": {key: len(value) for key, value in commands.items()},
        "panel_command_sha256": {state: sha(panel[f"qcom,mdss-dsi-{state}-command"]) for state in commands},
        "panel_reset_physical_levels_ms": reset, "gpios": gpios, "memory": memory,
        "unmanaged_panel_power_bias_pins": [],
        "panel_power_sequence": {
            "source": "Recovered mdss_dsi_panel_power_ctrl in the actual captured stock kernel; see panel-power-evidence.json.",
            "evidence_sha256": sha(power_evidence_bytes),
            "evidence_stock_boot_sha256": power_evidence["captured_inputs"]["stock_boot_sha256"],
            "evidence_stock_boot_matches_input": sha(stock) == power_evidence["captured_inputs"]["stock_boot_sha256"],
            "probe_policy": "GPIOD_ASIS; no probe-time change to bootloader-active levels",
            "enable_after_regulators": [
                {"gpio": 119, "physical_level": 1}, {"minimum_delay_us": 10000},
                {"gpio": 113, "physical_level": 1}, {"gpio": 114, "physical_level": 1},
                {"minimum_delay_us": 10000}],
            "disable_after_reset_before_regulators": [
                {"gpio": 114, "physical_level": 0}, {"gpio": 113, "physical_level": 0},
                {"gpio": 119, "physical_level": 0}],
            "hardware_validated": False,
            "r14_black_screen_cause_proven": False,
        },
        "touch_driver": "upstream goodix,gt967; captured AVDD28=L17; VDDIO wiring was not specified by vendor DT",
        "touch_mount": touch_mount,
        "hardware_wiring": hardware,
        "radio_memory": radio_memory,
        "gpu": gpu,
        "boot_recovery": boot_recovery,
        "battery_charging": "The TCP032B2 policy uses live ID, voltage and temperature, captured limits, hardware protections and a 232-minute timer. The powered USB gadget starts at 100 mA until a later USB event changes the budget. Generic LBC/BMS stay disabled. Physical charging is unverified.",
        "telephony": "Upstream modem transport drivers compile; OEM firmware, remote filesystem service and telephony userspace are separate.",
        "hardware_boot_tested": False,
    }
    return header, captured_dtsi, report, meta, entries


def generate_from_profile(path, panel_choice="preferred"):
    """Render the same panel/DT inputs from reviewed model facts, without firmware."""
    import copy
    from device_profile import load_device, boot_metadata, binding
    model = load_device(path)
    preferred = model["preferred_panel"]
    if panel_choice == "preferred":
        panel_choice = preferred
    if panel_choice not in model["panels"]:
        raise ValueError("unsupported model panel variant")
    panel = model["panels"][panel_choice]
    facts = copy.deepcopy(model["hardware"])
    stock_sha = model["provenance"]["stock_boot_sha256"]
    header, pixel_hz = render_panel_header(stock_sha, panel["name"], panel["init_delay_us"],
                                           panel["timings"], panel["commands"], panel["reset"])
    dtsi = render_memory_dtsi(facts["memory"], facts["radio_memory"])
    report = {
        "schema": "diamond.alcatel9006w.mainline-captured.v1",
        **facts, **binding(path), "stock_boot_sha256": stock_sha,
        "stock_qcdt_sha256": model["provenance"]["stock_qcdt_sha256"],
        "panel_variant": panel_choice, "captured_preferred_panel_variant": preferred,
        "panel_variant_selection": "captured preferred phandle" if panel_choice == preferred else "explicit override",
        "live_bootloader_panel_selection_verified": False,
        "panel_name": panel["name"], "panel_node": panel["node"], "panel_timings": panel["timings"],
        "panel_pixel_clock_hz": pixel_hz, "panel_clock_khz_rounded": (pixel_hz + 500) // 1000,
        "panel_command_counts": {key: len(value) for key, value in panel["commands"].items()},
        "panel_command_sha256": panel["command_sha256"],
        "panel_reset_physical_levels_ms": panel["reset"], "unmanaged_panel_power_bias_pins": [],
        "hardware_boot_tested": False,
        "model_profile_note": "Model facts imported from validated firmware evidence; no stock image or unit calibration is an input to this build.",
    }
    entries = [{"ids": tuple(ids)} for ids in facts["selection_ids"]]
    return header, dtsi, report, boot_metadata(model), entries


def validate_panel_power_dtb(dtb: bytes) -> dict:
    """Require the compiled panel's three active-high pins on MSM8916 TLMM."""
    nodes = parse_fdt(dtb)
    panels = [(path, props) for path, props in nodes.items()
              if b"alcatel,9006w-hx8279a" in props.get("compatible", b"").split(b"\0")]
    if len(panels) != 1:
        raise ValueError("compiled DT must contain exactly one 9006W panel")
    path, panel = panels[0]
    handles = {scalar(props, "phandle"): props for props in nodes.values() if "phandle" in props}
    validated = {}
    for name, pin in PANEL_POWER_GPIOS.items():
        cells = u32(panel.get(name, b""))
        if len(cells) != 3 or cells[1:] != [pin, 0]:
            raise ValueError(f"compiled panel {name} must be active-high TLMM GPIO{pin}")
        controller = handles.get(cells[0], {})
        if (b"qcom,msm8916-pinctrl" not in controller.get("compatible", b"").split(b"\0")
                or "gpio-controller" not in controller
                or controller.get("#gpio-cells") != struct.pack(">I", 2)):
            raise ValueError(f"compiled panel {name} must reference the MSM8916 TLMM GPIO controller")
        validated[name] = {"pin": pin, "flags": 0}
    return {"panel_path": path, "gpio_properties": validated, "validated": True}


def qcdt_image(dtb: bytes, page: int, entries: list[dict]) -> bytes:
    nodes = parse_fdt(dtb)
    root = nodes["/"]
    if b"alcatel,9006w\0" not in root.get("compatible", b""):
        raise ValueError("compiled DT does not describe the 9006W mainline board")
    if any(key not in root for key in ("qcom,msm-id", "qcom,board-id", "qcom,pmic-id")):
        raise ValueError("compiled mainline DT has no complete board selectors")
    msm = u32(root["qcom,msm-id"])
    board = u32(root["qcom,board-id"])
    pmic = u32(root["qcom,pmic-id"])
    if len(msm) % 2 or board != [8, 0] or pmic != [0, 0, 0, 0]:
        raise ValueError("compiled mainline DT has invalid board selectors")
    ids = sorted((msm[i], board[0], board[1], msm[i + 1], *pmic) for i in range(0, len(msm), 2))
    if ids != sorted(entry["ids"] for entry in entries):
        raise ValueError("compiled mainline DT selectors differ from the captured device")
    compatibles = [props.get("compatible", b"") for props in nodes.values()]
    for required in (b"goodix,gt967\0", b"alcatel,9006w-hx8279a\0", b"qcom,ci-hdrc\0"):
        if not any(required in value for value in compatibles):
            raise ValueError(f"compiled DT lacks required mainline device {required!r}")
    validate_panel_power_dtb(dtb)
    offset = align(12 + len(ids) * 40, page)
    image = bytearray(offset)
    struct.pack_into("<4sII", image, 0, b"QCDT", 3, len(ids))
    for index, entry in enumerate(ids):
        struct.pack_into("<10I", image, 12 + 40 * index, *entry, offset, align(len(dtb), page))
    image.extend(dtb)
    image.extend(bytes(align(len(image), page) - len(image)))
    validate_qcdt(bytes(image))
    return bytes(image)
