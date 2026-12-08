#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Inspect one explicitly named USB serial port and capture a bounded session.

Requires the user's existing pyserial installation; installs nothing. Default
operation transmits no payload. --send-shell-probe explicitly authorizes only
the fixed read-only uname/printf sequence below, including when descriptors are
unavailable. Close miniterm before running this probe. No target image changes,
device resets, explicit buffer purges, arbitrary commands, or pseudo-terminals
are used. pyserial itself may clear pending input while opening the port.
"""
from __future__ import annotations

import argparse
import json
import math
import multiprocessing
import os
import plistlib
import re
import selectors
import subprocess
import sys
import time

EXPECTED_PRODUCT = "Diamond 9006W diagnostic"
MARKER = b"DIAMOND_CONSOLE_PROBE_OK"
# The complete marker is absent from transmitted text: a local/remote echo of
# the command therefore cannot be mistaken for the command's successful output.
SHELL_PROBE = b"\nuname -a\nprintf '\\nDIAMOND_CONSOLE_%s\\n' PROBE_OK\n"
MAX_RECEIVE = 64 * 1024
MAX_IOREG = 4 * 1024 * 1024
WORKER_SECONDS = 30.0


def port_record(port) -> dict:
    return {name: getattr(port, name, None) for name in
            ("device", "description", "hwid", "vid", "pid", "product",
             "manufacturer", "serial_number", "location")}


def native_bindings(data: bytes, selected: str | None) -> list[dict]:
    """Associate a callout node with its nearest USB device, not an interface."""
    if len(data) > MAX_IOREG:
        raise ValueError("ioreg output exceeds 4 MiB")
    tree = plistlib.loads(data)
    if not isinstance(tree, list):
        raise ValueError("ioreg root is not a list")
    stack = [(node, {}, 0) for node in reversed(tree)]
    found = []
    visited = 0
    while stack:
        node, ancestor, depth = stack.pop()
        visited += 1
        if visited > 20000 or depth > 64:
            raise ValueError("ioreg tree exceeds node/depth limit")
        if not isinstance(node, dict):
            continue
        interface = any(key in node for key in ("bInterfaceNumber", "bInterfaceClass", "USB Interface Name"))
        interface = interface or "Interface" in str(node.get("IOClass", ""))
        if "idVendor" in node and "idProduct" in node and not interface:
            ancestor = {"vid": node.get("idVendor"), "pid": node.get("idProduct"),
                        "product": node.get("USB Product Name"),
                        "manufacturer": node.get("USB Vendor Name"),
                        "serial_number": node.get("USB Serial Number")}
        device = node.get("IOCalloutDevice")
        if isinstance(device, str) and (selected is None or device == selected):
            record = {"device": device, **ancestor, "source": "macOS ioreg USB ancestry"}
            if record not in found:
                found.append(record)
        children = node.get("IORegistryEntryChildren", [])
        if isinstance(children, list):
            stack.extend((child, ancestor, depth + 1) for child in reversed(children))
    return found


def bounded_ioreg(argv: list[str], timeout: float = 5.0) -> bytes:
    """Use argv, a deadline and a streaming byte limit; never invoke a shell."""
    child = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    chunks = bytearray()
    deadline = time.monotonic() + timeout
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(child.stdout, selectors.EVENT_READ)
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("ioreg exceeded its 5-second deadline")
                if not selector.select(min(remaining, 0.1)):
                    continue
                block = os.read(child.stdout.fileno(), min(65536, MAX_IOREG + 1 - len(chunks)))
                if not block:
                    break
                chunks.extend(block)
                if len(chunks) > MAX_IOREG:
                    raise ValueError("ioreg output exceeds 4 MiB")
        status = child.wait(timeout=max(0.01, deadline - time.monotonic()))
        if status != 0:
            raise OSError(f"ioreg exited with status {status}")
        return bytes(chunks)
    finally:
        if child.poll() is None:
            child.kill()
        child.stdout.close()
        child.wait(timeout=0.5)


def mac_identity(selected: str | None, emit, reader=bounded_ioreg) -> list[dict]:
    # Older macOS/pyserial combinations expose only n/a descriptors. Ask the
    # native registry directly. The older device class is a sequential fallback.
    for device_class in ("IOUSBHostDevice", "IOUSBDevice"):
        try:
            records = native_bindings(reader(["/usr/sbin/ioreg", "-a", "-r", "-l", "-c", device_class]), selected)
        except (OSError, ValueError, TimeoutError, subprocess.SubprocessError, plistlib.InvalidFileException) as exc:
            emit({"kind": "note", "text": f"Native USB lookup ({device_class}): {exc}"})
            continue
        if records:
            return records
    return []


def identity_message(selected: str, records: list[dict], native: list[dict]) -> str:
    products = {record.get("product") for record in records + native
                if record.get("device") == selected and isinstance(record.get("product"), str)
                and record["product"] not in ("", "n/a")}
    if products == {EXPECTED_PRODUCT}:
        return "USB product matches the Diamond diagnostic console."
    if not products:
        return "USB product metadata is unavailable; the port name alone does not identify the running firmware."
    if len(products) > 1:
        return "USB descriptor sources disagree: " + json.dumps(sorted(products))
    return "Observed USB product differs from the expected Diamond diagnostic product: " + json.dumps(next(iter(products)))


def serial_session(options: dict, factory, emit, clock=time.monotonic) -> dict:
    """All serial operations run in the supervised worker; tests inject a fake."""
    start = clock()
    deadline = start + options["seconds"]
    emit({"kind": "serial-start", "seconds": options["seconds"]})
    port = None
    received = bytearray()
    transmitted = 0
    write_error = None
    last_lines = None
    next_lines = start
    lines_supported = True
    active_stage = "OPEN"
    primary_error = None

    def stage(name, detail=""):
        nonlocal active_stage
        active_stage = name
        emit({"kind": "stage", "stage": name, "elapsed": clock() - start, "detail": detail})

    def modem_lines():
        nonlocal last_lines, next_lines, lines_supported
        if not lines_supported or clock() < next_lines:
            return
        next_lines = clock() + 1.0
        try:
            state = (bool(port.dsr), bool(port.cd))
        except Exception as exc:
            lines_supported = False
            emit({"kind": "note", "text": f"DSR/CD status is unavailable ({type(exc).__name__}: {exc}); continuing capture."})
            return
        if state != last_lines:
            emit({"kind": "modem-lines", "elapsed": clock() - start, "dsr": state[0], "cd": state[1]})
            last_lines = state

    def receive_until(until):
        while clock() < until and len(received) < MAX_RECEIVE:
            modem_lines()
            port.timeout = min(0.2, max(0.0, until - clock()))
            requested = min(1024, MAX_RECEIVE - len(received))
            chunk = port.read(requested)
            if not isinstance(chunk, bytes) or len(chunk) > requested:
                raise OSError("serial read returned an invalid byte count")
            if chunk:
                received.extend(chunk)
                emit({"kind": "bytes", "direction": "RX", "elapsed": clock() - start, "data": chunk})

    try:
        # pyserial's POSIX implementation configures CLOCAL | CREAD and opens
        # O_NOCTTY | O_NONBLOCK. Cached DTR/RTS states are set before open().
        stage("OPEN", options["port"])
        port = factory(port=None, baudrate=115200, bytesize=8, parity="N", stopbits=1,
                       timeout=0.2, write_timeout=1.0, xonxoff=False, rtscts=False, dsrdtr=False)
        port.dtr = True
        port.rts = False
        port.port = options["port"]
        port.open()
        if clock() >= deadline:
            raise TimeoutError("serial open consumed the session deadline")
        emit({"kind": "note", "text": "Opened 115200 8N1, DTR=1, RTS=0, no software/hardware flow control."})
        modem_lines()
        if options["send_shell_probe"]:
            stage("RX", "initial passive capture, up to 0.5 s")
            receive_until(min(deadline, clock() + 0.5))
            emit({"kind": "note", "text": "Explicit shell probe enabled: sending only newline, uname -a, and a printf marker."})
            stage("TX", "fixed shell probe; at most 1 s")
            write_deadline = min(deadline, clock() + 1.0)
            try:
                while transmitted < len(SHELL_PROBE):
                    remaining = write_deadline - clock()
                    if remaining <= 0:
                        raise TimeoutError("shell probe write exceeded its deadline")
                    port.write_timeout = remaining
                    chunk = SHELL_PROBE[transmitted:]
                    count = port.write(chunk)
                    if not isinstance(count, int) or count <= 0 or count > len(chunk):
                        raise OSError("serial write made no progress or returned an invalid length")
                    emit({"kind": "bytes", "direction": "TX", "elapsed": clock() - start, "data": chunk[:count]})
                    transmitted += count
            except Exception as exc:
                write_error = f"{type(exc).__name__}: {exc}"
                emit({"kind": "error", "text": f"TX: {write_error}. Partial transmission may have occurred; continuing RX without retry."})
        else:
            emit({"kind": "note", "text": "Passive capture: no newline or shell command will be transmitted."})
        stage("RX", "remaining capture window")
        receive_until(deadline)
        if len(received) == MAX_RECEIVE:
            emit({"kind": "note", "text": "Capture stopped at the 64 KiB receive limit."})
    except Exception as exc:
        primary_error = exc
        exc.console_probe_stage = active_stage
        raise
    finally:
        summary = {"received_bytes": len(received), "transmitted_bytes": transmitted,
                   "write_error": write_error,
                   "marker_observed": MARKER in bytes(received).replace(b"\r\n", b"\n").split(b"\n")[:-1]}
        emit({"kind": "summary", **summary})
        if port is not None:
            stage("CLOSE")
            try:
                port.close()
            except Exception as exc:
                if primary_error is None:
                    exc.console_probe_stage = "CLOSE"
                    raise
                # In older pyserial, a partially successful open can leave
                # close() accessing unset pipe fields. Keep the actual cause.
                emit({"kind": "error", "text": f"CLOSE (secondary cleanup failure): {type(exc).__name__}: {exc}. The original {primary_error.console_probe_stage} error is preserved."})
    return summary


def probe_worker(options: dict, connection) -> None:
    last_stage = "identity lookup"
    def emit(message):
        nonlocal last_stage
        if message["kind"] == "stage":
            last_stage = message["stage"]
        connection.send(message)
    status = 0
    try:
        try:
            import serial
            from serial.tools import list_ports
        except ImportError as exc:
            raise RuntimeError("pyserial is unavailable in this Python interpreter; use the Python that runs your existing miniterm. This probe installs nothing.") from exc
        selected = options["port"]
        try:
            records = [port_record(port) for port in list_ports.comports()]
        except Exception as exc:
            records = []
            emit({"kind": "note", "text": f"pyserial port inventory unavailable ({type(exc).__name__}: {exc}); native lookup and an explicitly selected port remain available."})
        emit({"kind": "inventory", "records": records})
        native = mac_identity(selected, emit) if sys.platform == "darwin" else []
        if native:
            emit({"kind": "native", "records": native})
        if not options["list"]:
            emit({"kind": "note", "text": identity_message(selected, records, native)})
            if options["send_shell_probe"]:
                emit({"kind": "note", "text": "The explicit --send-shell-probe selection authorizes the fixed read-only commands on this named port; USB metadata is diagnostic only."})
            summary = serial_session(options, serial.Serial, emit)
            status = 1 if summary["write_error"] else 0
    except Exception as exc:
        failure_stage = getattr(exc, "console_probe_stage", last_stage)
        emit({"kind": "error", "text": f"{failure_stage}: {type(exc).__name__}: {exc}"})
        status = 1
    finally:
        try:
            emit({"kind": "done", "status": status})
        except (BrokenPipeError, EOFError, OSError):
            pass
        finally:
            connection.close()


def print_event(event: dict, output) -> None:
    kind = event["kind"]
    if kind in ("inventory", "native"):
        print("pyserial port inventory (no port opened):" if kind == "inventory" else "Native macOS USB ancestry:", file=output, flush=True)
        for record in event["records"]:
            print("  " + json.dumps(record, sort_keys=True, ensure_ascii=True), file=output, flush=True)
        if not event["records"]:
            print("  No serial ports reported.", file=output, flush=True)
    elif kind == "stage":
        print(f"[+{event['elapsed']:07.3f}s] {event['stage']} {event['detail']}", file=output, flush=True)
    elif kind == "modem-lines":
        print(f"[+{event['elapsed']:07.3f}s] DSR={int(event['dsr'])} CD={int(event['cd'])} (host driver observation)", file=output, flush=True)
    elif kind == "bytes":
        data = event["data"]
        prefix = f"[+{event['elapsed']:07.3f}s] {event['direction']} {len(data)} bytes"
        print(f"{prefix} repr={data!r}\n  hex={data.hex(' ')}\n  text={json.dumps(data.decode('utf-8', errors='replace'), ensure_ascii=True)}", file=output, flush=True)
    elif kind == "summary":
        print("Summary: " + json.dumps({key: value for key, value in event.items() if key != "kind"}, sort_keys=True), file=output, flush=True)
        if event["received_bytes"] == 0:
            print("No bytes were received. This does not establish whether Linux booted or a shell started.", file=output, flush=True)
        elif event["marker_observed"]:
            print("The fixed probe marker was received as a complete line.", file=output, flush=True)
    elif kind in ("note", "error"):
        print(("ERROR: " if kind == "error" else "") + event["text"], file=output, flush=True)


def supervise(options: dict, output, context=None) -> int:
    context = context or multiprocessing.get_context("spawn")
    receiver, sender = context.Pipe(duplex=False)
    worker = context.Process(target=probe_worker, args=(options, sender), daemon=True)
    worker.start()
    sender.close()
    deadline = time.monotonic() + WORKER_SECONDS
    status = 1
    last_stage = "identity lookup"
    try:
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                print(f"ERROR: probe deadline reached during {last_stage}; stopping the worker and closing its serial descriptors. No automatic retry.", file=output, flush=True)
                break
            if receiver.poll(min(0.1, remaining)):
                try:
                    event = receiver.recv()
                except EOFError:
                    print("ERROR: probe worker ended without a completion report.", file=output, flush=True)
                    break
                if event["kind"] == "serial-start":
                    # Bound open/read/write/close even when a macOS driver
                    # ignores pyserial's per-operation timeout. Small grace
                    # permits the final close/report after the capture window.
                    deadline = min(deadline, time.monotonic() + event["seconds"] + 0.5)
                elif event["kind"] == "done":
                    status = event["status"]
                    break
                else:
                    if event["kind"] == "stage":
                        last_stage = event["stage"]
                    print_event(event, output)
            elif not worker.is_alive():
                print("ERROR: probe worker stopped unexpectedly.", file=output, flush=True)
                break
    except KeyboardInterrupt:
        print("Interrupted; closing the probe worker.", file=output, flush=True)
        status = 130
    finally:
        receiver.close()
        worker.join(0.2)
        if worker.is_alive():
            worker.terminate()
            worker.join(0.5)
        if worker.is_alive():
            worker.kill()
            worker.join(0.5)
    return status


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument("--port", help="Explicit local USB serial port, e.g. /dev/cu.usbmodem14301")
    choice.add_argument("--list", action="store_true", help="List identities only; never open a serial port")
    parser.add_argument("--send-shell-probe", action="store_true", help="Explicitly send only newline + uname -a + printf marker to the named port; otherwise transmit nothing")
    parser.add_argument("--seconds", type=float, default=15.0, help="Serial capture budget, greater than 0 and at most 15 (default 15); overall watchdog 30 s")
    args = parser.parse_args(argv)
    if not math.isfinite(args.seconds) or not 0 < args.seconds <= 15:
        parser.error("--seconds must be greater than 0 and at most 15")
    if args.list and args.send_shell_probe:
        parser.error("--send-shell-probe requires --port")
    if args.port:
        posix = re.fullmatch(r"/dev/(?:cu\.[A-Za-z0-9_.-]+|tty\.[A-Za-z0-9_.-]+|tty(?:ACM|USB)[0-9]+|serial/by-id/[A-Za-z0-9_.:+-]+)", args.port) is not None
        windows = re.fullmatch(r"COM[1-9][0-9]*", args.port, re.IGNORECASE) is not None
        if (not posix and not windows) or any(ord(char) < 32 for char in args.port) or ".." in args.port.split("/"):
            parser.error("--port must name a local USB serial device; URLs, PTYs and command text are not accepted")
    return vars(args)


def main(argv=None) -> int:
    options = parse_args(argv)
    print("Close miniterm and any other serial terminal before this probe. No tablet image is changed.", flush=True)
    print("Serial budget: %g s; overall watchdog: 30 s including descriptor lookup." % options["seconds"], flush=True)
    return supervise(options, sys.stdout)


if __name__ == "__main__":
    raise SystemExit(main())
