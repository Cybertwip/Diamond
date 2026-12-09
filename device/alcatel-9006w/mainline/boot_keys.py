# SPDX-License-Identifier: GPL-2.0-only
"""Capture-bound physical volume keys and OEM EDL resource validation."""
from __future__ import annotations

import hashlib
import struct

STOCK_KEYS = "/soc/gpio_keys"
STOCK_PINS = "/soc/pinctrl@1000000/tlmm_gpio_key"
STOCK_PON = "/soc/qcom,spmi@200f000/qcom,pm8916@0/qcom,power-on@800"
STOCK_RESTART = "/soc/restart@4ab000"
EDL_TCSR = 0x0193D100


def cells(data: bytes) -> list[int]:
    if len(data) % 4:
        raise ValueError("boot key DT cell array is truncated")
    return list(struct.unpack(">" + "I" * (len(data) // 4), data))


def one(prop: dict, key: str) -> int:
    value = cells(prop.get(key, b""))
    if len(value) != 1:
        raise ValueError("boot key DT property requires one cell: " + key)
    return value[0]


def capture_boot_recovery(entries: list[dict]) -> dict:
    if not entries:
        raise ValueError("boot key capture is empty")
    nodes = entries[0]["nodes"]
    paths = (STOCK_KEYS, STOCK_KEYS + "/vol_up", STOCK_PINS,
             STOCK_PINS + "/gpio_key_active", STOCK_PINS + "/gpio_key_suspend",
             STOCK_PON, STOCK_PON + "/qcom,pon_2", STOCK_RESTART)
    for path in paths:
        if path not in nodes or any(e["nodes"].get(path) != nodes[path] for e in entries[1:]):
            raise ValueError("captured boot key/restart entries disagree: " + path)
    handles = {one(p, "phandle"): name for name, p in nodes.items() if "phandle" in p}
    up = nodes[STOCK_KEYS + "/vol_up"]
    pins = cells(up.get("gpios", b""))
    controller = handles.get(pins[0], "") if len(pins) == 3 else ""
    gp = nodes.get(controller, {})
    if (nodes[STOCK_KEYS].get("compatible") != b"gpio-keys\0" or pins[1:] != [107, 1]
            or gp.get("compatible") != b"qcom,msm-tlmm-gp\0" or "gpio-controller" not in gp
            or one(gp, "#gpio-cells") != 2 or one(up, "linux,code") != 115
            or one(up, "linux,input-type") != 1 or one(up, "debounce-interval") != 100
            or "gpio-key,wakeup" not in up):
        raise ValueError("captured Volume Up wiring differs")
    key_pins = cells(nodes[STOCK_PINS].get("qcom,pins", b""))
    if (len(key_pins) != 4 or key_pins[1::2] != [107, 108]
            or handles.get(key_pins[0]) != "/soc/pinctrl@1000000/gp"
            or key_pins[0] != key_pins[2]):
        raise ValueError("captured volume-key pin group differs")
    for prop, path in (("pinctrl-0", STOCK_PINS + "/gpio_key_active"),
                       ("pinctrl-1", STOCK_PINS + "/gpio_key_suspend")):
        state = nodes[path]
        if (handles.get(one(nodes[STOCK_KEYS], prop)) != path
                or one(state, "drive-strength") != 2 or "bias-pull-up" not in state):
            raise ValueError("captured Volume Up pull/debounce policy differs")
    down = nodes[STOCK_PON + "/qcom,pon_2"]
    if (nodes[STOCK_PON].get("compatible") != b"qcom,qpnp-power-on\0"
            or cells(nodes[STOCK_PON].get("reg", b"")) != [0x800, 0x100]
            or one(down, "qcom,pon-type") != 1 or one(down, "linux,code") != 114
            or one(down, "qcom,pull-up") != 1):
        raise ValueError("captured Volume Down RESIN wiring differs")
    if (nodes[STOCK_RESTART].get("compatible") != b"qcom,pshold\0"
            or cells(nodes[STOCK_RESTART].get("reg", b"")) != [0x004AB000, 4, EDL_TCSR, 4]):
        raise ValueError("captured EDL TCSR restart resource differs")
    return {
        "schema": "diamond.pixi7.boot-recovery-wiring.v1",
        "volume_up": {"stock_node": STOCK_KEYS + "/vol_up", "gpio": 107,
                      "active_low": True, "key_code": 115, "debounce_ms": 100,
                      "pull_up": True, "drive_strength_ma": 2},
        "volume_down": {"stock_node": STOCK_PON + "/qcom,pon_2",
                        "pmic_input": "RESIN", "key_code": 114, "pull_up": True},
        "edl": {"captured_tcsr_address": EDL_TCSR, "request_value": 1,
                "access": "SCM IO write only after supported-call query",
                "fallback_only_when_boot_call_unavailable": True,
                "changes_smc_convention": False, "raw_tcsr_mmio": False},
        "requires_booted_kernel_and_initramfs": True,
        "bootrom_key_handler_modified": False, "hardware_roundtrip_verified": False,
    }


def validate_boot_recovery_dtb(dtb: bytes, parse_fdt) -> dict:
    nodes = parse_fdt(dtb)
    root_compat = nodes["/"].get("compatible", b"").split(b"\0")
    if not {b"alcatel,9006w", b"qcom,msm8916"}.issubset(root_compat):
        raise ValueError("compiled boot keys require the captured 9006W board")
    handles = {one(p, "phandle"): (name, p) for name, p in nodes.items() if "phandle" in p}

    def unique(compatible):
        found = [(name, p) for name, p in nodes.items() if compatible in p.get("compatible", b"").split(b"\0")]
        if len(found) != 1:
            raise ValueError("compiled boot keys require one " + compatible.decode())
        name, prop = found[0]
        current = name
        while current:
            if nodes.get(current, {}).get("status", b"okay\0") not in (b"okay\0", b"ok\0"):
                raise ValueError("compiled boot key/provider disabled: " + current)
            current = (current.rsplit("/", 1)[0] or "/") if current != "/" else ""
        return name, prop

    name, keys = unique(b"gpio-keys")
    up = nodes.get(name + "/volume-up", {})
    if (name != "/gpio-keys" or keys.get("label") != b"Diamond Pixi7 volume keys\0"
            or keys.get("pinctrl-names") != b"default\0sleep\0"
            or keys.get("pinctrl-0") != keys.get("pinctrl-1")
            or one(up, "linux,code") != 115 or one(up, "linux,input-type") != 1
            or one(up, "debounce-interval") != 100 or "wakeup-source" not in up):
        raise ValueError("compiled Volume Up input contract differs")
    gpio = cells(up.get("gpios", b""))
    gpio_provider = handles.get(gpio[0], ("", {}))[1] if len(gpio) == 3 else {}
    if (len(gpio) != 3 or gpio[1:] != [107, 1] or "gpio-controller" not in gpio_provider
            or b"qcom,msm8916-pinctrl" not in gpio_provider.get("compatible", b"").split(b"\0")):
        raise ValueError("compiled Volume Up must use active-low TLMM GPIO107")
    state = handles.get(one(keys, "pinctrl-0"), ("", {}))[1]
    if (state.get("pins") != b"gpio107\0" or state.get("function") != b"gpio\0"
            or one(state, "drive-strength") != 2 or "bias-pull-up" not in state):
        raise ValueError("compiled Volume Up pin configuration differs")
    down_name, down = unique(b"qcom,pm8941-resin")
    if (down_name != "/soc@0/spmi@200f000/pmic@0/pon@800/resin"
            or one(down, "linux,code") != 114 or "bias-pull-up" not in down):
        raise ValueError("compiled Volume Down RESIN contract differs")
    _, scm = unique(b"qcom,scm-msm8916")
    address = cells(scm.get("qcom,dload-mode", b""))
    tcsr = handles.get(address[0], ("", {}))[1] if len(address) == 2 else {}
    if (len(address) != 2 or address[1] != 0x6100
            or b"qcom,tcsr-msm8916" not in tcsr.get("compatible", b"").split(b"\0")
            or cells(tcsr.get("reg", b"")) != [0x01937000, 0x30000]
            or 0x01937000 + address[1] != EDL_TCSR):
        raise ValueError("compiled SCM EDL fallback differs from captured TCSR")
    return {"validated": True, "dtb_sha256": hashlib.sha256(dtb).hexdigest(),
            "volume_up_node": name + "/volume-up", "volume_up_name": "Diamond Pixi7 volume keys",
            "volume_up_phys": "gpio-keys/input0", "volume_down_node": down_name,
            "volume_down_name": "pm8941_resin", "volume_down_phys": "pm8941_resin/input0",
            "edl_tcsr_address": EDL_TCSR, "hardware_roundtrip_verified": False}
