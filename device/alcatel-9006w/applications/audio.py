#!/usr/bin/python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Control only the compiled Diamond-Pixi7 MSM8916/PM8916 ALSA card.

Media routing is based on the captured primary-MI2S/internal codec wiring and
Linux 6.12's driver controls. This does not install a modem voice DSP route.
"""
import fcntl
from contextlib import contextmanager, ExitStack
import json
import os
from pathlib import Path
import re
import signal
import stat
import struct
import subprocess
import sys
import time

RUN = Path("/run/diamond-audio")
STATE = Path("/run/diamond-data/system/audio.json")
PROC_CARDS = Path("/proc/asound/cards")
SOUND_DEVICES = Path("/dev/snd")
REMOTEPROC = Path("/sys/class/remoteproc")
APR_DEVICES = Path("/sys/bus/apr/devices")
# Linux UAPI snd_ctl_card_info is 376 bytes on ARM32 and ARM64. Its read-only
# CARD_INFO ioctl identifies a card without depending on CONFIG_SND_PROC_FS.
CARD_INFO = struct.Struct("=ii16s16s32s80s16s80s128s")
CARD_INFO_IOCTL = 0x80000000 | (CARD_INFO.size << 16) | (ord("U") << 8) | 1
DIGITAL = ("RX1 Digital Volume", "RX2 Digital Volume", "RX3 Digital Volume")
MUTE = ("RX1 Mute Switch", "RX2 Mute Switch", "RX3 Mute Switch")
# SOC_SINGLE_S8_TLV(-84,40), TLV -8400 + 100*N: ALSA value84 is0dB.
MAX_ZERO_DB, STEP, INITIAL = 84, 4, 60


def control_card(path):
    fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        if not stat.S_ISCHR(os.fstat(fd).st_mode):
            raise RuntimeError("ALSA control path is not a character device")
        data = bytearray(CARD_INFO.size)
        fcntl.ioctl(fd, CARD_INFO_IOCTL, data, True)
        info = CARD_INFO.unpack(data)
        return info[0], info[4].split(b"\0", 1)[0].decode("ascii", "strict")
    finally:
        os.close(fd)


def dependency_status():
    """Bounded, read-only evidence; a missing card does not imply bad firmware."""
    processors = []
    for path in sorted(REMOTEPROC.glob("remoteproc*"))[:8]:
        try:
            processors.append({"name": (path / "name").read_text()[:128].strip(),
                               "state": (path / "state").read_text()[:32].strip()})
        except OSError:
            continue
    return {"alsa_proc_available": PROC_CARDS.is_file(),
            "control_devices": [p.name for p in sorted(SOUND_DEVICES.glob("controlC*"))[:32]],
            "remote_processors": processors,
            "apr_devices": [p.name for p in sorted(APR_DEVICES.glob("*"))[:32]]}


def card():
    matches = set()
    try:
        for line in PROC_CARDS.read_text()[:16384].splitlines():
            m = re.match(r"\s*([0-9]{1,2})\s+\[[^]]+\].* - Diamond-Pixi7\s*$", line)
            if m:
                matches.add(int(m[1]))
    except (OSError, UnicodeError):
        pass
    # Also cover an older kernel with ALSA proc disabled. Do not select an
    # unrelated card merely because it is the first device or has a similar ID.
    for path in sorted(SOUND_DEVICES.glob("controlC*"))[:32]:
        m = re.fullmatch(r"controlC([0-9]{1,2})", path.name)
        if not m:
            continue
        try:
            index, name = control_card(path)
        except (OSError, RuntimeError, UnicodeError, ValueError):
            continue
        if index == int(m[1]) and name == "Diamond-Pixi7":
            matches.add(index)
    if len(matches) == 1:
        return matches.pop()
    if matches:
        raise RuntimeError("More than one Diamond-Pixi7 sound card is registered.")
    if not PROC_CARDS.is_file():
        raise RuntimeError("ALSA proc interface is unavailable and no Diamond-Pixi7 control device was found; "
                           "use a kernel with CONFIG_SND_PROC_FS=y, then check modem/QDSP6/APR startup.")
    raise RuntimeError("Diamond-Pixi7 sound card has not registered; check modem/QDSP6/APR startup "
                       "and deferred sound probes before changing mixer settings.")


def mixer(index, operation, name, value=None):
    if operation not in ("cget", "cset") or "'" in name:
        raise RuntimeError("Invalid mixer operation")
    command = ["/usr/bin/amixer", "-c", str(index), operation, "name='" + name + "'"]
    if value is not None: command.append(str(value))
    result = subprocess.run(command, capture_output=True, text=True, timeout=3)
    if result.returncode:
        raise RuntimeError("ALSA control unavailable: " + name)
    if len(result.stdout) > 16384: raise RuntimeError("Unexpected ALSA response size")
    return result.stdout


def values(response):
    m = re.search(r"^\s*: values=([^\r\n]+)", response, re.MULTILINE)
    if not m: raise RuntimeError("ALSA control did not return a value")
    return m[1].strip()


def gain(index, name):
    data = mixer(index, "cget", name)
    limits = re.search(r"type=INTEGER,.*min=(-?\d+),max=(-?\d+)", data)
    if not limits or (int(limits[1]), int(limits[2])) != (0, 124):
        raise RuntimeError("Digital volume bounds differ from the verified kernel driver")
    result = values(data)
    if not result.isdecimal() or not 0 <= int(result) <= 124:
        raise RuntimeError("Invalid digital volume response")
    return int(result)


def settings():
    try:
        if STATE.is_symlink() or STATE.stat().st_size > 2048: raise ValueError()
        data = json.loads(STATE.read_text())
        if type(data["level"]) is not int or not 0 <= data["level"] <= MAX_ZERO_DB or type(data["muted"]) is not bool:
            raise ValueError()
        return data
    except (OSError, ValueError, KeyError):
        return {"level": INITIAL, "muted": False}


def save(data):
    STATE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(str(STATE)+".new", os.O_CREAT|os.O_TRUNC|os.O_WRONLY|os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd,"w") as f:
        json.dump(data, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(str(STATE)+".new", STATE)


def snapshot(index):
    levels = [gain(index, name) for name in DIGITAL]
    muted = [values(mixer(index,"cget",name)) in ("on", "1") for name in MUTE]
    return {"available": True, "card": index, "levels": levels,
            "level_percent": round(100 * min(max(levels), MAX_ZERO_DB) / MAX_ZERO_DB),
            "muted": all(muted), "voice_route_configured": False}


def write_status(data):
    data = dict(data, updated_boottime_ms=time.clock_gettime_ns(time.CLOCK_BOOTTIME)//1_000_000)
    p = RUN / "status.json"
    tmp = RUN / "status.json.new"
    tmp.write_text(json.dumps(data)+"\n")
    tmp.chmod(0o644)
    tmp.replace(p)


def set_gain(index, level, muted):
    if type(level) is not int or not 0 <= level <= MAX_ZERO_DB:
        raise RuntimeError("Volume exceeds the 0 dB limit")
    if type(muted) is not bool:
        raise RuntimeError("Invalid mute state")
    old = [(name, gain(index, name)) for name in DIGITAL]
    for name in MUTE:
        data = mixer(index, "cget", name)
        previous = values(data)
        if "type=BOOLEAN" not in data or previous not in ("on", "off", "0", "1"):
            raise RuntimeError("Mute control differs from the verified kernel driver")
        old.append((name, previous))
    applied = []
    try:
        for name, previous in old:
            value = level if name in DIGITAL else ("on" if muted else "off")
            # All controls were validated above. Avoid rewriting controls
            # that already have the requested value, including mute switches.
            if (name in DIGITAL and previous == level) or (name in MUTE and (previous in ("on", "1")) == muted):
                continue
            mixer(index, "cset", name, value)
            applied.append((name, previous))
    except Exception:
        for name, previous in reversed(applied):
            try: mixer(index, "cset", name, previous)
            except Exception: pass
        raise


def load_native_alsa():
    """Use the same installed ALSA library as amixer; no extra driver or ABI guesses.

    Only fall back before opening a card, not after an unsuccessful write.
    All C objects are allocated by ALSA, so no ARM-dependent structs are packed.
    """
    try:
        import ctypes as c
        lib = c.CDLL("libasound.so.2")
        P, PP, I, U, L, S = c.c_void_p, c.POINTER(c.c_void_p), c.c_int, c.c_uint, c.c_long, c.c_char_p
        signatures = {
            "snd_ctl_open": (I, PP, S, I), "snd_ctl_close": (I, P),
            "snd_ctl_elem_info_malloc": (I, PP), "snd_ctl_elem_info_free": (None, P),
            "snd_ctl_elem_value_malloc": (I, PP), "snd_ctl_elem_value_free": (None, P),
            "snd_ctl_elem_id_malloc": (I, PP), "snd_ctl_elem_id_free": (None, P),
            "snd_ctl_elem_id_set_interface": (None, P, I), "snd_ctl_elem_id_set_name": (None, P, S),
            "snd_ctl_elem_id_set_device": (None, P, U), "snd_ctl_elem_id_set_subdevice": (None, P, U),
            "snd_ctl_elem_id_set_index": (None, P, U), "snd_ctl_elem_id_set_numid": (None, P, U),
            "snd_ctl_elem_info_set_id": (None, P, P), "snd_ctl_elem_info_get_id": (None, P, P),
            "snd_ctl_elem_value_set_id": (None, P, P), "snd_ctl_elem_info": (I, P, P),
            "snd_ctl_elem_info_get_count": (U, P), "snd_ctl_elem_info_get_type": (I, P),
            "snd_ctl_elem_info_is_readable": (I, P), "snd_ctl_elem_info_is_writable": (I, P),
            "snd_ctl_elem_info_get_min": (L, P), "snd_ctl_elem_info_get_max": (L, P),
            "snd_ctl_elem_read": (I, P, P), "snd_ctl_elem_write": (I, P, P),
            "snd_ctl_elem_value_get_integer": (L, P, U), "snd_ctl_elem_value_set_integer": (None, P, U, L),
            "snd_ctl_elem_value_get_boolean": (I, P, U), "snd_ctl_elem_value_set_boolean": (None, P, U, L),
        }
        for name, (result, *args) in signatures.items():
            fn = getattr(lib, name)
            fn.restype, fn.argtypes = result, args
        return c, lib
    except (ImportError, OSError, AttributeError):
        return None


class NativeControls:
    """One ALSA handle, six exact named controls, no subprocess per control."""
    def __init__(self, index, binding, stack):
        self.c, self.lib = binding
        self.stack = stack
        self.handle = self.c.c_void_p()
        self.check(self.lib.snd_ctl_open(self.c.byref(self.handle), f"hw:{index}".encode(), 1), "open")
        stack.callback(self.lib.snd_ctl_close, self.handle)
        self.controls = {}
        # Resolve and validate every control before the first write.
        for name in (*DIGITAL, *MUTE):
            ident = self.alloc("id")
            self.lib.snd_ctl_elem_id_set_numid(ident, 0)
            self.lib.snd_ctl_elem_id_set_interface(ident, 2)  # SND_CTL_ELEM_IFACE_MIXER
            self.lib.snd_ctl_elem_id_set_device(ident, 0)
            self.lib.snd_ctl_elem_id_set_subdevice(ident, 0)
            self.lib.snd_ctl_elem_id_set_index(ident, 0)
            self.lib.snd_ctl_elem_id_set_name(ident, name.encode("ascii"))
            info = self.alloc("info")
            self.lib.snd_ctl_elem_info_set_id(info, ident)
            self.check(self.lib.snd_ctl_elem_info(self.handle, info), name)
            digital = name in DIGITAL
            if (self.lib.snd_ctl_elem_info_get_count(info) != 1 or
                self.lib.snd_ctl_elem_info_get_type(info) != (2 if digital else 1) or
                not self.lib.snd_ctl_elem_info_is_readable(info) or
                not self.lib.snd_ctl_elem_info_is_writable(info)):
                raise RuntimeError("Unexpected ALSA control format: " + name)
            if digital and (self.lib.snd_ctl_elem_info_get_min(info), self.lib.snd_ctl_elem_info_get_max(info)) != (0, 124):
                raise RuntimeError("Digital volume bounds differ from the verified kernel driver")
            value = self.alloc("value")
            self.lib.snd_ctl_elem_info_get_id(info, ident)
            self.lib.snd_ctl_elem_value_set_id(value, ident)
            self.controls[name] = value

    @staticmethod
    def check(result, context):
        if result < 0:
            raise RuntimeError(f"ALSA {context} failed ({result})")

    def alloc(self, kind):
        ptr = self.c.c_void_p()
        self.check(getattr(self.lib, f"snd_ctl_elem_{kind}_malloc")(self.c.byref(ptr)), "allocate " + kind)
        self.stack.callback(getattr(self.lib, f"snd_ctl_elem_{kind}_free"), ptr)
        return ptr

    def read(self, name):
        value = self.controls[name]
        self.check(self.lib.snd_ctl_elem_read(self.handle, value), name + " read")
        result = (self.lib.snd_ctl_elem_value_get_integer(value, 0) if name in DIGITAL else
                  self.lib.snd_ctl_elem_value_get_boolean(value, 0))
        if not 0 <= result <= (124 if name in DIGITAL else 1):
            raise RuntimeError("Unexpected ALSA control value: " + name)
        return result

    def write(self, name, level):
        value = self.controls[name]
        if name in DIGITAL:
            self.lib.snd_ctl_elem_value_set_integer(value, 0, level)
        else:
            self.lib.snd_ctl_elem_value_set_boolean(value, 0, level)
        self.check(self.lib.snd_ctl_elem_write(self.handle, value), name + " write")


def apply_native_gain(controls, level):
    if type(level) is not int or not 0 <= level <= MAX_ZERO_DB:
        raise RuntimeError("Volume exceeds the 0 dB limit")
    old = {name: controls.read(name) for name in (*DIGITAL, *MUTE)}
    attempted = []
    try:
        for name, previous in old.items():
            target = level if name in DIGITAL else 0
            if previous == target:
                continue
            attempted.append(name)
            controls.write(name, target)
        for name in old:
            if controls.read(name) != (level if name in DIGITAL else 0):
                raise RuntimeError("Audio readback did not confirm requested gain")
    except Exception:
        # Include the failed write itself; its completion may be ambiguous.
        for name in reversed(attempted):
            try: controls.write(name, old[name])
            except Exception: pass
        raise


def set_absolute_gain(index, target):
    binding = load_native_alsa()
    if binding is None:
        # Older runtimes without ctypes/libasound keep the validated mixer path.
        set_gain(index, target, False)
        result = snapshot(index)
        if result["levels"] != [target] * len(DIGITAL) or result["muted"]:
            raise RuntimeError("Audio readback did not confirm requested gain")
        result["backend"] = "amixer-fallback"
        return result
    with ExitStack() as stack:
        apply_native_gain(NativeControls(index, binding, stack), target)
    return {"available": True, "card": index, "levels": [target] * len(DIGITAL),
            "level_percent": round(100 * target / MAX_ZERO_DB), "muted": False,
            "voice_route_configured": False, "backend": "native-alsa"}


@contextmanager
def locked_control():
    # Native apps may read status, but cannot hold the root mixer lock.
    fd = os.open(RUN / "control.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "a") as lock:
        os.fchmod(lock.fileno(), 0o600)
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def route(index, headphones):
    controls = [
        ("PRI_MI2S_RX Audio Mixer MultiMedia1", "on"),
        ("RX1 MIX1 INP1", "RX1"),
        ("RX2 MIX1 INP1", "RX2"),
        ("RX3 MIX1 INP1", "RX1"),
        ("RDAC2 MUX", "RX2"),
        # msm8916-wcd-analog uses virtual enum muxes, not boolean switches.
        # amixer rejects on/off here, which used to abort even speaker setup.
        ("HPHL", "Switch" if headphones else "ZERO"),
        ("HPHR", "Switch" if headphones else "ZERO"),
        ("SPK DAC", "off" if headphones else "on"),
    ]
    # Full DAPM control names include type suffixes; ask only the explicit
    # driver-backed alternatives, never choose an unrelated fuzzy match.
    resolved, original = [], []
    for name, value in controls:
        alternatives = [name] if name.startswith("PRI_") else [name+" Mux", name+" Switch", name]
        for actual in alternatives:
            try:
                response = mixer(index,"cget",actual)
                previous = values(response)
                if value in ("on", "off"):
                    if "type=BOOLEAN" not in response or previous not in ("on", "off", "0", "1"):
                        raise RuntimeError("Media route switch differs from the verified kernel driver")
                else:
                    items = dict(re.findall(r"^\s*; Item #([0-9]+) '([^'\r\n]*)'\s*$", response, re.MULTILINE))
                    if "type=ENUMERATED" not in response or value not in items.values() or previous not in items:
                        raise RuntimeError("Media route mux differs from the verified kernel driver")
                resolved.append((actual,value)); original.append((actual,previous)); break
            except RuntimeError: pass
        else: raise RuntimeError("Media route control unavailable: "+name)
    applied = []
    try:
        for (name,value),(_,old) in zip(resolved,original):
            mixer(index,"cset",name,value)
            applied.append((name,old))
    except Exception:
        for name,value in reversed(applied):
            try: mixer(index,"cset",name,value)
            except Exception: pass
        raise


def headphones_present(index):
    # Absence of a jack control is an unknown state, not an invented plug.
    try: return values(mixer(index,"cget","Headphone Jack")) in ("on","1")
    except RuntimeError: return False


def action(verb, target=None):
    if verb == "set" and (type(target) is not int or not 0 <= target <= MAX_ZERO_DB):
        raise RuntimeError("Volume exceeds the 0 dB limit")
    index = card()
    config = settings()
    if verb == "start":
        route(index, headphones_present(index))
        set_gain(index, config["level"], config["muted"])
    elif verb in ("up","down","mute"):
        current = snapshot(index)
        level = min(max(current["levels"]),MAX_ZERO_DB)
        if verb == "mute": config = {"level":level, "muted":not current["muted"]}
        else: config={"level":max(0,min(MAX_ZERO_DB,level+(STEP if verb=="up" else -STEP))),"muted":False}
        set_gain(index,config["level"],config["muted"])
        save(config)
    elif verb == "set":
        # The native absolute setter validates every affected control and
        # rolls back on failure, with no per-control process startup.
        config = {"level": target, "muted": False}
        result = set_absolute_gain(index, target)
        if config != settings():
            save(config)
        write_status(result)
        return result
    result=snapshot(index)
    write_status(result)
    return result


def parse_action(argv):
    if len(argv) == 1 and argv[0] in ("start", "up", "down", "mute", "status", "watch"):
        return argv[0], None
    if len(argv) == 2 and argv[0] == "set" and re.fullmatch(r"[0-9]{1,2}", argv[1]) and int(argv[1]) <= MAX_ZERO_DB:
        return "set", int(argv[1])
    raise SystemExit("Usage: diamond-audio start|up|down|mute|status|watch | set GAIN (0..84)")


def main(argv):
    verb, target = parse_action(argv)
    if os.getuid()!=0 or os.geteuid()!=0: raise SystemExit("Audio mixer control requires root on the tablet.")
    RUN.mkdir(mode=0o755,parents=True,exist_ok=True)
    if verb=="watch":
        running=True
        def stop(signum,frame):
            nonlocal running
            running=False
        signal.signal(signal.SIGTERM,stop); signal.signal(signal.SIGINT,stop)
        last=None
        last_error=None
        while running:
            try:
                index=card(); jack=headphones_present(index)
                marker=(index,jack)
                if marker!=last:
                    with locked_control():
                        action("start")
                    last=marker
                    last_error=None
                    print("Audio: Diamond-Pixi7 card registered; media controls initialized", flush=True)
            except Exception as e:
                last = None
                write_status({"available":False,"error":str(e),"voice_route_configured":False,
                              "dependencies": dependency_status()})
                message=str(e)[:512]
                if message!=last_error:
                    print("Audio: "+message, flush=True)
                    last_error=message
            time.sleep(2)
        return
    try:
        with locked_control():
            data=action(verb, target)
    except Exception as e:
        write_status({"available":False,"error":str(e),"voice_route_configured":False,
                      "dependencies": dependency_status()})
        raise
    print("Audio muted" if data["muted"] else f"Volume {data['level_percent']}% (maximum 0 dB)")


if __name__=="__main__":
    try: main(sys.argv[1:])
    except Exception as e: raise SystemExit("Audio: "+str(e))
