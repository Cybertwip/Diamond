"""Run android-translation-layer as a child: optional log with versioned header and trailer, exit mapping."""
import configparser
import os
import re
import shlex
import signal
import select
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from .apkinfo import ApkInfo
from .errors import StarterError
from .i18n import _
from .paths import Paths

LOG_FORMAT = 1
HEADER_PREFIX = "# apk-starter: "
FORWARDED = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
# ATL's exit status when the app ends its process to be started anew (ProcessPhoenix: on Android a component of
# another process kills the main process and starts the app again; ATL runs all of them in one process)
EXIT_RESTART = 75
MAX_RESTARTS = 5        # per start, against an app that restarts in a loop
# What ATL's output says about its end, as Android learns of a crash from its log (debuggerd), not from the exit
# status: ART's line for a fatal signal (runtime_common.cc HandleUnexpectedSignalCommonDump; when the dump itself
# faults, the handler is re-entered and hard-exits with status 1), and the graphics driver losing the GPU.
FATAL_SIGNAL_RE = re.compile(rb"Fatal signal (\d{1,2}) \(SIG")
GPU_LOST_RE = re.compile(rb"VK_ERROR_DEVICE_LOST|GPU faulted or hung")
SCAN_OVERLAP = 64       # a line split between two reads


def default_log_path(paths: Paths, pkg: str, now: datetime) -> Path:
    return paths.logs_dir() / f"{pkg}-{now:%Y%m%d-%H%M%S}.log"


def read_build_info(path: Path) -> dict[str, str]:
    info: dict[str, str] = {}
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            key, sep, value = line.partition("=")
            if sep and key.strip() and not key.lstrip().startswith("#"):
                info[key.strip()] = value.strip()
    except (OSError, UnicodeError):
        pass
    info.setdefault("atl_commit", "unknown")
    info.setdefault("art_commit", "unknown")
    return info


def runtime_name(flatpak_info: Path = Path("/.flatpak-info")) -> str:
    cp = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        cp.read(flatpak_info, encoding="utf-8")
        return cp.get("Application", "runtime") or "none"
    except (OSError, configparser.Error, UnicodeError):
        return "none"


def header_fields(info: ApkInfo, build: dict[str, str], runtime: str, cmd: list[str],
                  started: datetime, version: str) -> dict[str, str]:
    def s(v: object) -> str:
        return "" if v is None else " ".join(str(v).splitlines() or [""])

    return {
        "format": str(LOG_FORMAT),
        "launcher_version": s(version),
        "apk": s(info.path),
        "package": s(info.package),
        "version_name": s(info.version_name),
        "version_code": s(info.version_code),
        "min_sdk": s(info.min_sdk),
        "target_sdk": s(info.target_sdk),
        "atl_commit": s(build.get("atl_commit", "unknown")),
        "art_commit": s(build.get("art_commit", "unknown")),
        "runtime": s(runtime),
        "started": started.isoformat(timespec="seconds"),
        "args": s(shlex.join(cmd)),
    }


def _emit(chunk: bytes, out) -> None:
    buf = getattr(out, "buffer", None)
    out.flush()
    if buf is not None:
        buf.write(chunk)
        buf.flush()
    else:
        out.write(chunk.decode("utf-8", errors="replace"))
        out.flush()


def run_atl(cmd: list[str], env: dict[str, str], log: Path | None, header: dict[str, str],
            ended: dict | None = None, *, preserve_streams: bool = False) -> int:
    """ATL's exit status (128+N for signal N, also when ART reported a fatal signal N and then hard-exited);
    `ended` gets "gpu_lost": True if the graphics driver reported a lost GPU."""
    logf = None
    if log is not None:
        try:
            log.parent.mkdir(parents=True, exist_ok=True)
            logf = open(log, "wb")
            for k, v in header.items():
                logf.write(f"{HEADER_PREFIX}{k}={v}\n".encode("utf-8"))
            logf.flush()
        except OSError as e:
            raise StarterError(_("cannot write log {file}: {reason}").format(file=log, reason=e.strerror)) from None
    t0 = time.monotonic()
    restarts = 0
    while True:
        seen: dict = {}
        rc, last = _run_once(cmd, env, log, logf, seen, preserve_streams)
        if rc != EXIT_RESTART or restarts == MAX_RESTARTS:
            break
        restarts += 1
        if logf:
            logf.write(("" if last == b"\n" else "\n").encode() + f"{HEADER_PREFIX}restart\n".encode())
            logf.flush()
    duration = time.monotonic() - t0
    if rc == 1 and "signal" in seen:
        rc = -seen["signal"]
    if ended is not None and seen.get("gpu_lost"):
        ended["gpu_lost"] = True
    sig_name = None
    if rc < 0:
        try:
            sig_name = signal.Signals(-rc).name
        except ValueError:
            sig_name = f"SIG{-rc}"
        rc = 128 - rc
        msg = _("android-translation-layer was killed by {signal}").format(signal=sig_name)
        sys.stderr.write(f"apk-starter: {msg}\n")
        sys.stderr.flush()
    if logf:
        tail = b"" if last == b"\n" else b"\n"
        if sig_name:
            tail += f"{HEADER_PREFIX}signal={sig_name}\n".encode()
        tail += f"{HEADER_PREFIX}exit={rc}\n{HEADER_PREFIX}duration={duration:.1f}\n".encode()
        logf.write(tail)
        logf.close()
    return rc


def _run_once(cmd: list[str], env: dict[str, str], log: Path | None, logf, seen: dict,
              preserve_streams: bool) -> tuple[int, bytes]:
    """One ATL process: its exit status (negative: the signal) and the last byte of its output; `seen` gets
    the fatal signal ART reported and whether the GPU was lost. The output goes on to stderr (and the log)."""
    try:
        proc = subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE if preserve_streams else subprocess.STDOUT)
    except FileNotFoundError:
        if logf:
            logf.close()
            log.unlink(missing_ok=True)
        raise StarterError(_("android-translation-layer not found")) from None
    except OSError as e:
        if logf:
            logf.close()
            log.unlink(missing_ok=True)
        raise StarterError(_("cannot start android-translation-layer: {reason}").format(reason=e.strerror)) from None

    previous = {}
    try:
        for sig in FORWARDED:
            previous[sig] = signal.signal(sig, lambda n, _f: proc.poll() is None and proc.send_signal(n))
    except ValueError:      # not the main thread
        previous = {}
    last = b"\n"
    streams = {proc.stdout.fileno(): sys.stdout if preserve_streams else sys.stderr}
    if proc.stderr is not None:
        streams[proc.stderr.fileno()] = sys.stderr
    tails = dict.fromkeys(streams, b"")
    drained_after_exit = 0
    try:
        while streams:
            # A helper that inherits a pipe must not indefinitely delay the
            # real ATL process's exit code, even if it keeps writing.
            ready, _w, _x = select.select(list(streams), [], [], 0.5)
            if not ready:
                if proc.poll() is not None:
                    break
                continue
            for fd in ready:
                chunk = os.read(fd, 65536)
                if not chunk:
                    streams.pop(fd)
                    continue
                if logf:
                    logf.write(chunk)
                    logf.flush()
                _emit(chunk, streams[fd])
                last = chunk[-1:]
                line = tails[fd] + chunk
                for m in FATAL_SIGNAL_RE.finditer(line):
                    seen.setdefault("signal", int(m.group(1)))
                if GPU_LOST_RE.search(line):
                    seen["gpu_lost"] = True
                tails[fd] = line[-SCAN_OVERLAP:]
                if proc.poll() is not None:
                    drained_after_exit += len(chunk)
            if drained_after_exit >= 1 << 20:
                break
        rc = proc.wait()
    finally:
        for sig, old in previous.items():
            signal.signal(sig, old)
        if proc.stdout:
            proc.stdout.close()
        if proc.stderr:
            proc.stderr.close()
    return rc, last
