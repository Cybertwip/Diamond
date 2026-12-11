#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Read camera metadata from a saved stock 9006W BOOT or stock ADB sysfs."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import struct
import subprocess
import sys

from kernel.device_tree import stock_tree
from kernel_config import extract_kernel_config

HERE = Path(__file__).resolve().parent
BOOT_LIMIT = 64 * 1024 * 1024
LIVE_LIMIT = 32 * 1024
SENSOR_COMPATIBLE = re.compile(
    r"^(?:[a-z0-9_.+-]+,)?(?:ov|gc|hi|imx|s5k|sp|mt9|hm|ar)[0-9][a-z0-9_.+-]*$",
    re.I,
)
CAMERA_PATH = re.compile(
    r"^(?:qcom,)?(?:camera|camss|cci|csid|csiphy|ispif|vfe|cam_sensor|"
    r"camera-eeprom|camera-actuator|camera-led-flash)(?:[@_-]|$)", re.I,
)
NAME = re.compile(r"^[a-z0-9_.+ -]{1,100}$", re.I)
NODE_NAME = re.compile(r"^(?:video|v4l-subdev)[0-9]{1,3}$")
OF_PATH = re.compile(r"^(?:/?|(?:\.\./)*)[a-zA-Z0-9,._+@/:-]{1,350}$")

# Fixed read-only paths. No event injection, broad logs/dumpsys, /dev/camera
# opens, picture streams, configuration changes, root or privilege escalation.
ADB_READ = r'''
model=$(getprop ro.product.model)
device=$(getprop ro.product.device)
case "$model:$device" in
    9006[Ww]:*|*' 9006'[Ww]:*|*:pixi2_7_tmo) ;;
    *) exit 44 ;;
esac
printf 'model\t%s\n' "$model"
printf 'device\t%s\n' "$device"
count=0
for node in /sys/class/video4linux/v4l-subdev* /sys/class/video4linux/video*; do
    [ -r "$node/name" ] || continue
    count=$((count+1)); [ "$count" -le 64 ] || break
    IFS= read -r name <"$node/name" || :
    of=$(readlink "$node/device/of_node" 2>/dev/null)
    printf 'video\t%s\t%s\t%s\n' "${node##*/}" "$name" "$of"
done
'''.strip()

TEXT = frozenset({
    "compatible", "status", "label", "clock-names", "pinctrl-names", "regulator-name",
    "qcom,sensor-name", "qcom,special-support-sensors", "qcom,cam-vreg-name",
    "qcom,gpio-req-tbl-label",
})
CELLS = frozenset({
    "reg", "cell-index", "clock-frequency", "rotation", "orientation", "data-lanes",
    "clock-lanes", "bus-type", "qcom,slave-id", "qcom,cci-master",
    "qcom,csiphy-sd-index", "qcom,csid-sd-index", "qcom,mount-angle",
    "qcom,sensor-position", "qcom,sensor-mode", "qcom,csi-lane-assign",
    "qcom,csi-lane-mask", "qcom,gpio-reset", "qcom,gpio-standby",
    "qcom,gpio-req-tbl-num", "qcom,gpio-req-tbl-flags", "qcom,gpio-set-tbl-num",
    "qcom,gpio-set-tbl-flags", "qcom,gpio-set-tbl-delay", "qcom,cam-vreg-type",
    "qcom,cam-vreg-min-voltage", "qcom,cam-vreg-max-voltage", "qcom,cam-vreg-op-mode",
    "regulator-min-microvolt", "regulator-max-microvolt",
})
REF_COUNT = {"clocks": "#clock-cells", "gpios": "#gpio-cells", "resets": "#reset-cells"}


def strings(blob: bytes) -> list[str]:
    if not blob or len(blob) > 512 or not blob.endswith(b"\0"):
        return []
    values = blob[:-1].decode("ascii", errors="replace").split("\0")
    return values if all(value and value.isascii() and value.isprintable() for value in values) else []


def cells(blob: bytes) -> list[int]:
    if len(blob) > 512 or len(blob) % 4:
        return []
    return list(struct.unpack(f">{len(blob)//4}I", blob))


def enabled(path: str, nodes: dict) -> bool:
    while path:
        if nodes.get(path, {}).get("status", b"okay\0") not in (b"ok\0", b"okay\0"):
            return False
        if path == "/":
            return True
        path = path.rsplit("/", 1)[0] or "/"
    return False


def references(nodes: dict, handles: dict, key: str, raw: bytes) -> list[dict]:
    numbers = cells(raw)
    found = []
    arg_property = REF_COUNT.get(key)
    if key.endswith("-gpios"):
        arg_property = "#gpio-cells"
    while numbers:
        number, numbers = numbers[0], numbers[1:]
        path = handles.get(number)
        if not path:
            return found + [{"unresolved_cells": [number, *numbers]}]
        arguments = []
        if arg_property:
            count = cells(nodes[path].get(arg_property, b""))
            if len(count) != 1 or count[0] > len(numbers) or count[0] > 16:
                return found + [{"unresolved_cells": [number, *numbers]}]
            arguments, numbers = numbers[:count[0]], numbers[count[0]:]
        evidence = {"provider": path, "arguments": arguments}
        if key.endswith("-supply"):
            evidence.update({"name": strings(nodes[path].get("regulator-name", b"")),
                             "min_microvolt": cells(nodes[path].get("regulator-min-microvolt", b"")),
                             "max_microvolt": cells(nodes[path].get("regulator-max-microvolt", b""))})
        found.append(evidence)
    return found


def graph(nodes: dict) -> list[dict]:
    handles = {}
    for path, props in nodes.items():
        for key in ("phandle", "linux,phandle"):
            raw = cells(props.get(key, b""))
            if len(raw) == 1:
                number = raw[0]
                if number in handles and handles[number] != path:
                    raise ValueError("ambiguous camera DT phandle")
                handles[number] = path
    result = []
    for path, props in sorted(nodes.items()):
        compat = strings(props.get("compatible", b""))
        if not (any(CAMERA_PATH.match(part) for part in path.split("/")) or
                any(CAMERA_PATH.match(tag) or SENSOR_COMPATIBLE.fullmatch(tag) for tag in compat) or
                "qcom,sensor-name" in props):
            continue
        if len(result) >= 128 or len(path) > 512:
            raise ValueError("camera DT inventory exceeds board evidence limit")
        fields = {}
        for key, raw in sorted(props.items()):
            if key in TEXT:
                fields[key] = strings(raw)
            elif key in CELLS:
                fields[key] = cells(raw)  # Report the raw binding cells, not an inferred address.
            elif key == "link-frequencies" and len(raw)<=512 and len(raw)%8==0:
                fields[key] = list(struct.unpack(f">{len(raw)//8}Q", raw))
            elif re.fullmatch(r"qcom,mclk-\d+",key) and not raw:
                fields[key] = True  # Vendor 3.10 encodes fixed clock options as flags.
            elif (key in REF_COUNT or key.endswith(("-supply", "-gpios")) or
                  key == "remote-endpoint" or re.fullmatch(r"pinctrl-\d+", key)):
                fields[key] = references(nodes, handles, key, raw)
        result.append({"path": path, "enabled": enabled(path, nodes), "properties": fields})
    return result


def inspect_boot(stock: bytes) -> dict:
    meta, qcdt, variants = stock_tree(stock)
    kernel = stock[meta["page_size"]:meta["page_size"]+meta["kernel_size"]]
    config = extract_kernel_config(kernel)
    marker = "CONFIG_TCT_8X16_PIXI2_7_TMO=y"
    if config is None or marker not in config.splitlines():
        raise ValueError("stock boot does not identify the 9006W/Pixi2_7_TMO kernel")
    groups = {}
    for variant in variants:
        digest = hashlib.sha256(variant["dtb"]).hexdigest()
        if digest not in groups:
            groups[digest] = {"dtb_sha256": digest, "selection_ids": [],
                              "nodes": graph(variant["nodes"])}
        groups[digest]["selection_ids"].append(list(variant["ids"]))
    reference = json.loads((HERE / "device.json").read_text())["provenance"]
    kernel_options = sorted(line for line in config.splitlines() if re.match(
        r"^(?:# )?CONFIG_(?:MSMB_CAMERA|MSM_(?:CAMERA_SENSOR|CCI|CSIPHY|CSID|ISPIF)|"
        r"(?:OV|GC|HI|IMX|S5K|SP|MT9|HM)[0-9])",line))
    sha = hashlib.sha256(stock).hexdigest()
    return {"boot_sha256": sha, "matches_reference_stock_boot": sha == reference["stock_boot_sha256"],
            "qcdt_sha256": hashlib.sha256(qcdt).hexdigest(), "identity": marker,
            "kernel_options": kernel_options, "variants": list(groups.values()),
            "note": "DT entries are board descriptions or candidates; they do not prove that a sensor probed."}


def read_boot(path: Path) -> bytes:
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(path, flags), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= BOOT_LIMIT:
            raise ValueError("stock boot input must be a bounded regular file")
        data = stream.read(BOOT_LIMIT+1)
        if len(data) != info.st_size:
            raise ValueError("stock boot input changed during inspection")
        return data


def parse_live(raw: bytes) -> dict:
    if len(raw) > LIVE_LIMIT:
        raise ValueError("ADB camera metadata exceeds size limit")
    identity, nodes = {}, {}
    for line in raw.decode("ascii", errors="replace").splitlines():
        key, sep, body = line.partition("\t")
        if not sep:
            continue
        if key in ("device", "model") and NAME.fullmatch(body):
            identity[key] = body
        elif key == "video":
            records = body.split("\t")
            if len(records) != 3:
                continue
            node, name, path = records
            if not NODE_NAME.fullmatch(node) or not NAME.fullmatch(name):
                continue
            if node in nodes:
                raise ValueError("duplicate video4linux node from ADB")
            nodes[node] = {"node": node, "name": name, "of_node": path if OF_PATH.fullmatch(path) else None,
                           "sensor_name_candidate": bool(node.startswith("v4l-subdev") and SENSOR_COMPATIBLE.fullmatch(name))}
    is_pixi = (re.sub(r"[^a-z0-9]", "", identity.get("model", "").casefold()).endswith("9006w")
               or identity.get("device", "").casefold() == "pixi2_7_tmo")
    if not is_pixi:
        raise ValueError("ADB target does not report the stock 9006W/Pixi2_7_TMO identity")
    return {"identity": identity, "video4linux_sysfs": list(nodes.values()),
            "note": "Only existing sysfs names were read. No capture/device-control call was made; empty or generic entries do not establish hardware is absent."}


def inspect_live() -> dict:
    process = subprocess.run(["adb", "shell", ADB_READ], capture_output=True, timeout=15)
    if process.returncode == 44:
        raise ValueError("ADB target does not report the stock 9006W/Pixi2_7_TMO identity")
    if process.returncode:
        raise ValueError("ADB shell unavailable; connect only the stock 9006W and authorize normal USB debugging")
    return parse_live(process.stdout)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--boot", type=Path, help="Inspect a locally saved stock 9006W boot.img; no device required")
    parser.add_argument("--adb", action="store_true", help="Passively inspect a connected stock 9006W over authorized ADB")
    args = parser.parse_args()
    if not args.boot and not args.adb:
        parser.error("specify --boot, --adb, or both")
    report = {"schema": "diamond.alcatel9006w.camera-evidence.v1", "camera_opened": False}
    try:
        if args.boot:
            report["stock_boot"] = inspect_boot(read_boot(args.boot))
        if args.adb:
            report["stock_live"] = inspect_live()
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(2, f"Camera evidence: {error}\n")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
