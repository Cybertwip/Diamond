# SPDX-License-Identifier: GPL-2.0-only
"""Measured board wiring and capture-bound PM8916 charging prerequisites."""
from __future__ import annotations

import hashlib
import struct

WLAN = "/soc/qcom,wcnss-wlan@0a000000"
PRONTO = "/soc/qcom,pronto@a21b000"
PMIC = "/soc/qcom,spmi@200f000/qcom,pm8916@0"
VADC = PMIC + "/vadc@3100"
BATTERY = "/qcom,battery-data"
IMU = "/soc/i2c@78b6000/mpu6050@68"
KIONIX = "/soc/i2c@78b6000/kionix@e"
PON = PMIC + "/qcom,power-on@800"
SOUND = "/soc/sound"
CODEC = "/soc/qcom,spmi@200f000/qcom,pm8916@1/msm8x16_wcd_codec@f000"
CDC_PINS = "/soc/pinctrl@1000000/cdc-pdm-lines"


def cells(value: bytes) -> list[int]:
    if len(value) % 4:
        raise ValueError("hardware DT cell array is truncated")
    return list(struct.unpack(">" + "I" * (len(value) // 4), value))


def one(properties: dict, name: str) -> int:
    values = cells(properties.get(name, b""))
    if len(values) != 1:
        raise ValueError("hardware DT needs one cell: " + name)
    return values[0]


def string(value: bytes) -> str:
    if not value.endswith(b"\0") or b"\0" in value[:-1]:
        raise ValueError("hardware DT needs one string")
    return value[:-1].decode("ascii")


def capture_hardware(entries: list[dict]) -> dict:
    nodes = entries[0]["nodes"]
    paths = [WLAN, PRONTO, IMU, KIONIX, VADC + "/chan@6", VADC + "/chan@30", VADC + "/chan@31", BATTERY,
             PON, PON + "/qcom,pon_1", SOUND, CODEC, CDC_PINS,
             PMIC + "/qcom,charger", PMIC + "/qcom,vmbms",
             "/memory/pheripheral_region@0"]
    paths += [p for p in nodes if p.startswith(BATTERY + "/")]
    for path in paths:
        if path not in nodes or any(e["nodes"].get(path) != nodes[path] for e in entries[1:]):
            raise ValueError("captured hardware entries disagree: " + path)
    handles = {one(p, "phandle"): name for name, p in nodes.items() if "phandle" in p}
    pon, powerkey = nodes[PON], nodes[PON + "/qcom,pon_1"]
    if (pon.get("compatible") != b"qcom,qpnp-power-on\0" or cells(pon.get("reg", b"")) != [0x800, 0x100]
            or "qcom,system-reset" not in pon or one(powerkey, "qcom,s1-timer") != 10256
            or one(powerkey, "qcom,s2-timer") != 2000 or one(powerkey, "qcom,s2-type") != 7):
        raise ValueError("captured PM8916 system reset / power-key policy differs")
    sound, codec = nodes[SOUND], nodes[CODEC]
    if (sound.get("compatible") != b"qcom,msm8x16-audio-codec\0"
            or sound.get("qcom,msm-codec-type") != b"internal\0"
            or sound.get("qcom,msm-ext-pa") != b"primary\0"
            or one(sound, "qcom,msm-mclk-freq") != 9600000
            or one(sound, "qcom,msm-mbhc-hphl-swh") != 1
            or one(sound, "qcom,msm-mbhc-gnd-swh") != 0
            or any(k in sound for k in ("qcom,msm-spk-ext-pa", "qcom,msm-micbias1-ext-cap", "qcom,msm-micbias2-ext-cap"))):
        raise ValueError("captured internal audio codec / primary MI2S wiring differs")
    audio_supplies = {}
    for key, expected in (("cdc-vdda-cp", "8916_s4"), ("cdc-vdd-px", "8916_s4"),
                          ("cdc-vdda-h", "8916_l5"), ("cdc-vdd-pa", "8916_l5"),
                          ("cdc-vdd-mic-bias", "8916_l13")):
        path = handles.get(one(codec, key + "-supply"), "")
        prop = nodes.get(path, {})
        if string(prop.get("regulator-name", b"")) != expected:
            raise ValueError("captured internal audio supply differs: " + key)
        if any(e["nodes"].get(path) != prop for e in entries[1:]):
            raise ValueError("captured audio supply entries disagree: " + key)
        audio_supplies[key] = expected
    pdm = nodes[CDC_PINS]
    if cells(pdm.get("qcom,pins", b""))[1::2] != [63, 64, 65, 66, 67, 68]:
        raise ValueError("captured audio PDM GPIOs differ")
    routes = sound.get("qcom,audio-routing", b"").rstrip(b"\0").decode("ascii").split("\0")
    expected_mics = {("AMIC1", "MIC BIAS External"), ("AMIC2", "MIC BIAS External2"),
                     ("AMIC3", "MIC BIAS External")}
    if len(routes) % 2 or not expected_mics.issubset(set(zip(routes[::2], routes[1::2]))):
        raise ValueError("captured audio microphone routes differ")
    imu = nodes[IMU]
    if (string(imu["compatible"]) != "invn,mpu6050" or one(imu, "reg") != 0x68
            or cells(imu["interrupts"]) != [115, 2]
            or string(imu["invn,place"]) != "Portrait Down Back Side"):
        raise ValueError("captured IMU wiring/orientation differs")
    for key, regulator in (("vdd", "8916_l17"), ("vlogic", "8916_l16"), ("vi2c", "8916_l6")):
        props = nodes.get(handles.get(one(imu, key + "-supply"), ""), {})
        if string(props.get("regulator-name", b"")) != regulator:
            raise ValueError("captured MPU6050 supply differs: " + key)
    kionix = nodes[KIONIX]
    if (string(kionix["compatible"]) != "kionix,kxtj9" or one(kionix, "reg") != 0x0e
            or cells(kionix["interrupts"]) != [115, 2]
            or [one(kionix, "kionix,axis-map-" + axis) for axis in "xyz"] != [1, 0, 2]
            or "kionix,negate-z" not in kionix
            or any("kionix,negate-" + axis in kionix for axis in "xy")
            or "kionix,res-12bit" not in kionix or one(kionix, "kionix,g-range") != 2):
        raise ValueError("captured Kionix wiring/orientation differs")
    for key, regulator in (("vdd", "8916_l17"), ("vio", "8916_l6")):
        props = nodes.get(handles.get(one(kionix, key + "-supply"), ""), {})
        if string(props.get("regulator-name", b"")) != regulator:
            raise ValueError("captured Kionix supply differs: " + key)
    wlan, pronto = nodes[WLAN], nodes[PRONTO]
    if (string(pronto["qcom,firmware-name"]) != "wcnss" or one(pronto, "qcom,pas-id") != 6
            or handles.get(one(pronto, "linux,contiguous-region")) != "/memory/pheripheral_region@0"
            or "qcom,has-pronto-hw" not in wlan or "qcom,is-pronto-vt" not in wlan):
        raise ValueError("captured WCNSS does not match Pronto/PAS6/fixed peripheral memory")
    pins = cells(wlan["gpios"])
    if len(pins) != 15 or pins[1::3] != [40, 41, 42, 43, 44] or any(pins[2::3]):
        raise ValueError("captured WCNSS five-wire GPIOs differ")
    supplies = {}
    for key, expected in (("pronto-vddpx", "8916_l7"), ("iris-vddxo", "8916_l7"),
                          ("iris-vddrfa", "8916_s3"), ("iris-vddpa", "8916_l9"),
                          ("iris-vdddig", "8916_l5")):
        path = handles.get(one(wlan, "qcom," + key + "-supply"), "")
        regulator = nodes.get(path, {})
        if string(regulator.get("regulator-name", b"")) != expected:
            raise ValueError("captured WCNSS supply differs: " + key)
        if any(e["nodes"].get(path) != regulator for e in entries[1:]):
            raise ValueError("captured WCNSS supply entries disagree: " + key)
        supplies[key] = {"regulator": expected,
                         "min_microvolt": one(regulator, "regulator-min-microvolt"),
                         "max_microvolt": one(regulator, "regulator-max-microvolt")}
    for channel, divider, calibration, settle, scale in ((6, 1, "absolute", 0, 0),
                                                        (0x30, 0, "ratiometric", 11, 1),
                                                        (0x31, 0, "ratiometric", 11, 0)):
        prop = nodes[VADC + f"/chan@{channel:x}"]
        if (one(prop, "reg") != channel or one(prop, "qcom,pre-div-channel-scaling") != divider
                or one(prop, "qcom,scale-function") != scale or one(prop, "qcom,decimation") != 0
                or one(prop, "qcom,hw-settle-time") != settle or one(prop, "qcom,fast-avg-setup") != 0
                or string(prop["qcom,calibration-type"]) != calibration):
            raise ValueError("captured PM8916 ADC channel differs: " + str(channel))
    battery = nodes[BATTERY]
    if one(battery, "qcom,rpull-up-kohm") != 100 or one(battery, "qcom,vref-batt-therm") != 1800000:
        raise ValueError("captured battery-ID divider differs")
    profiles = []
    for path in paths:
        prop = nodes[path]
        if "qcom,battery-type" not in prop:
            continue
        profiles.append({"node": path, "type": string(prop["qcom,battery-type"]),
                         "id_kohm": cells(prop["qcom,batt-id-kohm"]),
                         "design_capacity_mah": one(prop, "qcom,fcc-mah")})
    if not profiles:
        raise ValueError("captured battery profiles are absent")
    charger = nodes[PMIC + "/qcom,charger"]
    charger_limits = {"qcom,vddmax-mv": 4225, "qcom,vddsafe-mv": 4225, "qcom,vinmin-mv": 4225,
                      "qcom,ibatsafe-ma": 1440, "qcom,cool-bat-decidegc": 100,
                      "qcom,warm-bat-decidegc": 450, "qcom,cold-bat-decidegc": 0,
                      "qcom,overheat-bat-decidegc": 550, "qcom,cool-bat-mv": 4100,
                      "qcom,warm-bat-mv": 4100, "qcom,ibatmax-warm-ma": 360,
                      "qcom,ibatmax-cool-ma": 360, "qcom,batt-hot-percentage": 25,
                      "qcom,batt-cold-percentage": 80, "qcom,tchg-mins": 232}
    if (any(one(charger, key) != value for key, value in charger_limits.items())
            or charger.get("qcom,bpd-detection") != b"bpd_id\0"
            or any(key in charger for key in ("qcom,btc-disabled", "qcom,charging-disabled",
                                              "qcom,float-charge", "qcom,use-external-charger"))):
        raise ValueError("captured charger safety/thermal policy differs")
    matching = [nodes[p["node"]] for p in profiles if p["type"] == "tcp032b2_3240mah"]
    if len(matching) != 1:
        raise ValueError("captured TCP032B2 charging profile is not unique")
    profile = matching[0]
    if (cells(profile["qcom,batt-id-kohm"]) != [100] or one(profile, "qcom,fcc-mah") != 3240
            or one(profile, "qcom,max-voltage-uv") != 4200000
            or one(profile, "qcom,v-cutoff-uv") != 3450000
            or one(profile, "qcom,chg-term-ua") != 200000):
        raise ValueError("captured TCP032B2 charging profile differs")
    return {
        "schema": "diamond.pixi7.hardware-wiring.v1",
        "poweroff": {"pmic_node": PON, "ps_hold_type": 4,
                     "hardware_long_hold": {"s1_ms": 10256, "s2_ms": 2000, "s2_reset_type": 7},
                     "long_hold_policy_changed": False},
        "audio": {"transport": "QDSP6 APR", "media_card_model": "Diamond-Pixi7",
                  "codec": "MSM8916 digital / PM8916 analog", "playback_backend": "PRIMARY_MI2S_RX",
                  "capture_backend": "TERTIARY_MI2S_TX", "mclk_hz": 9600000,
                  "pdm_gpios": [63, 64, 65, 66, 67, 68], "supplies": audio_supplies,
                  "stock_routes": list(map(list, zip(routes[::2], routes[1::2]))),
                  "micbias_voltage_override": None, "voice_call_routing_verified": False,
                  "physical_media_audio_verified": False},
        "orientation": {"compatible": "invensense,mpu6050", "i2c_address": 0x68,
                        "interrupt_gpio": 115, "stock_placement": "Portrait Down Back Side",
                        "accelerometer_mount_matrix": [1, 0, 0, 0, -1, 0, 0, 0, -1],
                        "evidence": "captured DT plus vendor mpu6050_accel_axis_remap_tab P6",
                        "physical_axes_verified": False,
                        "alternative": {"compatible": "kionix,kxtj21009", "stock_compatible": "kionix,kxtj9",
                                        "i2c_address": 0x0e,
                                        "interrupt_gpio": 115, "supplies": ["8916_l17", "8916_l6"],
                                        "accelerometer_mount_matrix": [0, 1, 0, 1, 0, 0, 0, 0, -1],
                                        "evidence": "captured stock Kionix wiring/matrix; live WHO_AM_I 0x09 matches KXTJ2-1009 specification rev. 9 p. 21",
                                        "supported_who_am_i": [9],
                                        "physical_axes_verified": False},
                        "policy": "Use one successfully bound IIO sensor; permit only opposite landscape sides."},
        "wifi": {"firmware": "wcnss.mdt", "pas_id": 6, "five_wire_gpios": pins[1::3],
                 "supplies": supplies, "nv_firmware": "wlan/prima/WCNSS_qcom_wlan_nv.bin",
                 "iris_compatible": "qcom,wcn3620",
                 "iris_selection": "MSM8916 RF reference design and captured supply wiring; live RF chip ID not yet verified",
                 "hardware_verified": False},
        "battery": {"monitor_only": False, "writes_charging_registers": True,
                    "capacity_estimated": False, "selected_profile": None,
                    "eligible_charging_profile": "tcp032b2_3240mah",
                    "profile_selection": "Only when live measured battery ID is 95000..105000 ohms; unknown and other profiles stay disabled.",
                    "stock_charger_limits": charger_limits,
                    "native_policy": {"normal_target_microvolt": 4200000,
                                      "maximum_programmed_ibat_microamp": 450000,
                                      "host_usb_budget_required": True,
                                      "powered_gadget_budget_microamp": 100000,
                                      "usb_input_current_measured_or_proven": False,
                                      "hardware_timer_minutes": 232,
                                      "software_timeout_includes_suspended_time": True,
                                      "bms_discharge_cutoff_microvolt": 3450000,
                                      "bms_discharge_cutoff_is_charge_gate": False,
                                      "weak_battery_handling": "PMIC native; threshold not reprogrammed",
                                      "physical_charging_verified": False},
                    "id_pullup_ohms": 100000, "id_reference_microvolt": 1800000,
                    "profiles": profiles,
                    "voltage_channel": {"number": 6, "prescale": [1, 3], "calibration": "absolute"},
                    "id_channel": {"number": 49, "prescale": [1, 1], "calibration": "ratiometric",
                                   "settle_microseconds": 2000},
                    "thermistor_channel": {"number": 48, "prescale": [1, 1], "calibration": "ratiometric",
                                           "settle_microseconds": 2000, "vendor_scale_function": 1,
                                           "table": "qpnp-adc-common.c adcmap_btm_threshold"}},
    }


def validate_media_audio_routes(value: bytes) -> None:
    """Validate mainline DAPM sink/source edges, not legacy codec routes."""
    audio_routes = value.rstrip(b"\0").decode("ascii").split("\0")
    routes = set(zip(audio_routes[::2], audio_routes[1::2]))
    required = {("Headphone Jack", "HPH_L"), ("Headphone Jack", "HPH_R")}
    for pin, mic, bias in (
            ("AMIC1", "Handset Mic", "MIC BIAS External1"),
            ("AMIC2", "Headset Mic", "MIC BIAS External2"),
            ("AMIC3", "Secondary Mic", "MIC BIAS External1"),
            ("DMIC1", "Digital Mic1", "MIC BIAS Internal1"),
            ("DMIC2", "Digital Mic2", "MIC BIAS Internal1")):
        required.update(((pin, mic), (mic, bias)))
    if any(sink.startswith("MIC BIAS ") and not source.startswith("MIC BIAS ")
           for sink, source in routes):
        raise ValueError("compiled audio route feeds microphone signal into a bias supply")
    if len(audio_routes) % 2 or len(routes) != len(audio_routes) // 2 or not required.issubset(routes):
        raise ValueError("compiled media analog microphone / headphone routes differ")


def validate_hardware_dtb(dtb: bytes, parse_fdt) -> dict:
    nodes = parse_fdt(dtb)
    handles = {one(p, "phandle"): (path, p) for path, p in nodes.items() if "phandle" in p}

    def unique(compatible, enabled=True):
        matches = [(path, p) for path, p in nodes.items()
                   if compatible.encode() in p.get("compatible", b"").split(b"\0")]
        if len(matches) != 1:
            raise ValueError("hardware DT needs exactly one " + compatible)
        path, prop = matches[0]
        if enabled:
            check = path
            while check:
                if nodes.get(check, {}).get("status", b"okay\0") not in (b"okay\0", b"ok\0"):
                    raise ValueError("hardware DT node is disabled: " + check)
                check = (check.rsplit("/", 1)[0] or "/") if check != "/" else ""
        return path, prop

    wcn_path, wcn = unique("qcom,pronto-v2-pil")
    sound_path, sound = unique("qcom,msm8916-qdsp6-sndcard")
    if sound.get("model") != b"Diamond-Pixi7\0":
        raise ValueError("compiled media sound card identity differs")
    unique("qcom,apr-v2")
    digital_path, _ = unique("qcom,msm8916-wcd-digital-codec")
    analog_path, codec = unique("qcom,pm8916-wcd-analog-codec")
    afe_path, _ = unique("qcom,q6afe-dais")
    if ("qcom,hphl-jack-type-normally-open" not in codec
            or any(k in codec for k in ("qcom,gnd-jack-type-normally-open", "qcom,micbias1-ext-cap", "qcom,micbias2-ext-cap", "qcom,micbias-lvl"))):
        raise ValueError("compiled audio jack / micbias wiring differs")
    _, direct_lpass = unique("qcom,apq8016-lpass-cpu", enabled=False)
    if direct_lpass.get("status") != b"reserved\0":
        raise ValueError("QDSP6 must own LPASS; direct CPU audio cannot be enabled")
    for name, port, stream in (("backend0-dai-link", 16, 0), ("backend1-dai-link", 21, 1)):
        backend = sound_path + "/" + name
        cpu = cells(nodes.get(backend + "/cpu", {}).get("sound-dai", b""))
        codecs = cells(nodes.get(backend + "/codec", {}).get("sound-dai", b""))
        if (len(cpu) != 2 or cpu[1] != port or handles.get(cpu[0], ("",))[0] != afe_path
                or len(codecs) != 4 or codecs[1::2] != [stream, stream]
                or [handles.get(c, ("",))[0] for c in codecs[::2]] != [digital_path, analog_path]):
            raise ValueError("compiled media primary/tertiary MI2S path differs")
    validate_media_audio_routes(sound.get("audio-routing", b""))
    if not any(p.get("compatible") == b"qcom,prng\0" and cells(p.get("reg", b"")) == [0x22000, 0x200]
               for p in nodes.values()) or any(b"qcom,trng" in p.get("compatible", b"") for p in nodes.values()):
        raise ValueError("MSM8916 PRNG must not be relabeled as a TRNG")
    if wcn.get("firmware-name") != b"wcnss.mdt\0":
        raise ValueError("WCNSS must request this device's OEM firmware")
    mem_path, mem = handles.get(one(wcn, "memory-region"), ("", {}))
    expected = [0, 0x8bd00000, 0, 0x600000]
    if cells(mem.get("reg", b"")) != expected or mem.get("status") != b"okay\0" or "size" in mem:
        raise ValueError("WCNSS must use the captured fixed peripheral carveout")
    if sum(cells(p.get("reg", b"")) == expected for path, p in nodes.items()
           if path.startswith("/reserved-memory/")) != 1:
        raise ValueError("WCNSS memory is reserved more than once")
    unique("qcom,wcn3620")
    imu_path, imu = unique("invensense,mpu6050")
    if (cells(imu.get("reg", b"")) != [0x68] or cells(imu.get("interrupts", b"")) != [115, 2]
            or imu.get("mount-matrix") != b"1\0" + b"0\0" * 3 + b"-1\0" + b"0\0" * 3 + b"-1\0"):
        raise ValueError("compiled IMU wiring/mounting matrix differs from captured board")
    kionix_path, kionix = unique("kionix,kxtj21009")
    matrix = b"\0".join(str(v).encode() for v in [0, 1, 0, 1, 0, 0, 0, 0, -1]) + b"\0"
    if (cells(kionix.get("reg", b"")) != [0x0e] or cells(kionix.get("interrupts", b"")) != [115, 2]
            or kionix.get("mount-matrix") != matrix or kionix_path.rsplit("/", 1)[0] != imu_path.rsplit("/", 1)[0]):
        raise ValueError("compiled Kionix wiring/mounting matrix differs from captured board")
    for key, suffix in (("vdd-supply", "/l17"), ("vddio-supply", "/l6")):
        supply_path, _ = handles.get(one(kionix, key), ("", {}))
        if not supply_path.endswith(suffix):
            raise ValueError("compiled Kionix supply differs from captured board")
    _, ctrl = unique("qcom,wcnss")
    if ctrl.get("firmware-name") != b"wlan/prima/WCNSS_qcom_wlan_nv.bin\0":
        raise ValueError("WCNSS board NV path changed")
    path, monitor = unique("alcatel,9006w-pm8916-power-monitor")
    poweroff_path, _ = unique("alcatel,9006w-pm8916-poweroff")
    if poweroff_path.rsplit("/", 1)[0] != path.rsplit("/", 1)[0]:
        raise ValueError("power-off and monitor must share the captured PM8916 parent")
    if one(monitor, "alcatel,battery-id-pullup-ohms") != 100000 or one(monitor, "alcatel,battery-id-reference-microvolt") != 1800000:
        raise ValueError("compiled battery-ID divider differs from the capture")
    if monitor.get("alcatel,charging-profile") != b"tcp032b2_3240mah\0":
        raise ValueError("compiled charging profile differs from captured TCP032B2")
    for compatible in ("qcom,pm8916-lbc", "qcom,pm8916-bms-vm"):
        _, prop = unique(compatible, enabled=False)
        if prop.get("status") != b"disabled\0":
            raise ValueError("unverified PM8916 charging/BMS policy was enabled")
    io = cells(monitor.get("io-channels", b""))
    if len(io) != 6 or len(set(io[0::2])) != 1 or io[1::2] != [6, 49, 48]:
        raise ValueError("power policy needs captured VBAT, BAT_ID and BATT_THERM ADC channels")
    if monitor.get("io-channel-names") != b"vbat\0battery-id\0battery-therm\0":
        raise ValueError("power policy ADC channel names/order changed")
    adc_path, adc = handles.get(io[0], ("", {}))
    if b"qcom,spmi-vadc" not in adc.get("compatible", b"").split(b"\0"):
        raise ValueError("power monitor ADC is not the captured PM8916 VADC")
    vb = nodes.get(adc_path + "/channel@6", {})
    bi = nodes.get(adc_path + "/channel@31", {})
    bt = nodes.get(adc_path + "/channel@30", {})
    if (cells(vb.get("qcom,pre-scaling", b"")) != [1, 3] or "qcom,ratiometric" in vb
            or cells(bi.get("qcom,pre-scaling", b"")) != [1, 1] or "qcom,ratiometric" not in bi
            or one(bi, "qcom,hw-settle-time") != 2000
            or cells(bt.get("qcom,pre-scaling", b"")) != [1, 1] or "qcom,ratiometric" not in bt
            or one(bt, "qcom,hw-settle-time") != 2000):
        raise ValueError("compiled ADC scaling/calibration differs from captured wiring")
    for channel, number, settle in ((vb, 6, 0), (bi, 49, 2000), (bt, 48, 2000)):
        if (one(channel, "reg") != number or one(channel, "qcom,decimation") != 512
                or one(channel, "qcom,avg-samples") != 1
                or one(channel, "qcom,hw-settle-time") != settle):
            raise ValueError("compiled ADC scaling/calibration differs from captured wiring")
    return {"validated": True, "wcnss_node": wcn_path, "wcnss_memory": mem_path,
            "monitor_node": path, "poweroff_node": poweroff_path, "media_sound_node": sound_path,
            "generic_charging_policy_disabled": True,
            "board_charging_policy": "TCP032B2 only, runtime ID/thermistor/USB/protection gates",
            "dtb_sha256": hashlib.sha256(dtb).hexdigest()}
