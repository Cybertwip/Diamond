#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Stage signed Diamond apps or a dashboard release over LAN or paired USB Debug."""
import argparse
import hashlib
import importlib.util
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import socket
import struct
import subprocess
import sys
import time
import zlib

import ctw_components as components
import split_ctw as ctw

ROOT = Path(__file__).resolve().parents[2]
PUBLIC_KEY = ctw.PUBLIC_KEY
PORT = 47784
PROTOCOL = "DIAMOND-OTA/1"
TRANSFER_WINDOW = 256 << 10
COPY_RANGE = struct.Struct("<IIIH")
MIN_COPY = 1024
MAX_RECIPE = 512 << 10
ALIASES = {"xbox": "openxcloud", "android": "android-runtime", "wifi": "wi-fi"}
BOARDS = ("j36-ultra", "joinet-j13", "alcatel-pixi7")
BOOT_LIMIT = {"j36-ultra": 9 << 20, "alcatel-pixi7": 30 << 20, "joinet-j13": 8962048 + (16 << 20)}
STOCK_HASH = "0b46d3a46f1acc1f03d0e8e1b967921bbdd29e91415a31bc110ef5f10485fba0"
NETWORKS = tuple(map(ipaddress.ip_network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))

spec = importlib.util.spec_from_file_location("diamond_debug", ROOT / "tools/diamond-debug.py")
debug = importlib.util.module_from_spec(spec)
spec.loader.exec_module(debug)


def lan_ip(value):
    ip = ipaddress.IPv4Address(value)
    if not any(ip in network for network in NETWORKS):
        raise ValueError("expected a private LAN IPv4 address")
    return str(ip)


def broadcasts():
    # As in Conquest, use each active private IPv4 subnet's directed broadcast.
    # A limited broadcast also works on hosts without iproute2/ifconfig.
    addresses = {"255.255.255.255"}
    try:
        if sys.platform == "darwin":
            data = subprocess.check_output(["ifconfig", "-a"], text=True)
            pairs = re.findall(r"inet ([0-9.]+) netmask \S+ broadcast ([0-9.]+)", data)
        elif sys.platform.startswith("linux"):
            links = json.loads(subprocess.check_output(["ip", "-j", "-4", "addr", "show", "up"]))
            pairs = [(a["local"], a["broadcast"]) for link in links for a in link["addr_info"]
                     if "broadcast" in a and "POINTOPOINT" not in link["flags"]]
        else:
            pairs = []
        for address, broadcast in pairs:
            try:
                lan_ip(address)
                addresses.add(lan_ip(broadcast))
            except ValueError:
                continue
    except (OSError, subprocess.SubprocessError, ValueError, KeyError):
        pass
    return addresses


def discover(board, arch):
    nonce = secrets.token_hex(16)
    query = f"{PROTOCOL} FIND {board} {arch} {nonce}".encode()
    expected = query.replace(b" FIND ", b" HERE ")
    found = set()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        networks = broadcasts()
        for _ in range(2):
            for dst in networks:
                try:
                    sock.sendto(query, (dst, PORT))
                except OSError:
                    continue
            end = time.monotonic() + .55
            while time.monotonic() < end:
                sock.settimeout(max(.001, end - time.monotonic()))
                try:
                    data, (peer, port) = sock.recvfrom(256)
                except socket.timeout:
                    break
                if data == expected and port == PORT:
                    try:
                        found.add(lan_ip(peer))
                    except ValueError:
                        pass
    if len(found) > 1:
        raise ValueError("multiple boards replied, select --host IP from " + ", ".join(sorted(found)))
    return next(iter(found), None)


def dashboard_files(args, meta):
    path = args.source / "update.ctw"
    if meta.arch != (64 if args.arch == "arm64" else 32) or not 8 <= meta.size <= BOOT_LIMIT[args.board]:
        raise ValueError("dashboard architecture or image size does not match the device")
    with path.open("rb") as stream:
        data = stream.read(len(meta.signed) + meta.size + 1)
    image = memoryview(data)[len(meta.signed):]
    if (not data.startswith(meta.signed) or len(image) != meta.size or image[:8] != b"ANDROID!"
            or hashlib.sha256(image).digest() != meta.image_digest or
            any(hashlib.sha256(image[i*ctw.BLOCK:(i+1)*ctw.BLOCK]).digest() != digest
                for i, digest in enumerate(meta.hashes))):
        raise ValueError("dashboard package failed verification")
    yield path.name, data
    if args.board == "joinet-j13":
        stock = args.source / "stock-boot.img"
        ctw._require_regular(stock)
        if stock.stat().st_size != 11585536 or hashlib.sha256(data := stock.read_bytes()).hexdigest() != STOCK_HASH:
            raise ValueError("expected the original Joinet J13 stock boot image")
        yield stock.name, data


def catalog(args):
    apps = list(dict.fromkeys(ALIASES.get(name, name) for name in args.apps))
    if "lk" in apps:
        raise ValueError("LK is not an OTA target. Use the separate host LK backup and verify procedure.")
    if "dashboard" in apps:
        if len(apps) != 1:
            raise ValueError("request dashboard separately from app updates")
        meta = ctw._read(args.source / "update.ctw", PUBLIC_KEY, ctw.BOOT, ctw.BOARDS[args.board])
        for _ in dashboard_files(args, meta):
            pass
        return {"dashboard": meta}
    for slug in apps:
        if slug not in components.APPS:
            raise ValueError(f"{slug} is not an app. Use --list to see app names.")
    if not apps:
        apps = [name for name in components.APPS if (args.source / name).is_dir()]
    # One public launcher, independently signed guest components. Preserve
    # component IDs so an existing dashboard can stage the complete set.
    if "virtua" in apps:
        for name in ("windows", "android-runtime", "aurora-store"):
            if name not in apps:
                apps.append(name)
    deps = list(dict.fromkeys(dep for app in apps for dep in components.dependencies(app)))
    if not apps or any(not (args.source / name / components.MANIFEST).is_file() for name in deps + apps):
        raise ValueError(f"missing signed apps or bundled dependencies in {args.source}. "
                         f"Rebuild with make -j16 {args.board} WITH_APPS=1")
    manifests = {}
    for name in deps + apps:
        meta = components.read_manifest(args.source / name, PUBLIC_KEY)
        if meta.slug != name or meta.arch != (64 if args.arch == "arm64" else 32):
            raise ValueError(f"wrong app or architecture in {name}")
        manifests[name] = meta
    for app in apps:
        for dep in components.dependencies(app):
            if manifests[dep].version < manifests[app].version:
                raise ValueError(f"outdated {dep} for {app}")
    return manifests


def select(manifests, state):
    if state is None:
        return set(manifests)
    wanted = set()
    for name, meta in manifests.items():
        if name not in components.APPS:
            continue
        if meta.version >= int(state["components"][name]["version"]):
            wanted.update((name, *components.dependencies(name)))
    changed = set()
    for name in wanted:
        installed = state["components"][name]
        floor, digest = int(installed["version"]), installed.get("content", "")
        meta = manifests[name]
        same = digest == components.content_id(meta)
        if meta.version == floor and digest and not same:
            raise ValueError(f"{name} changed without a version increase. Build a newer release.")
        if meta.version > floor and not same:
            changed.add(name)
    return changed


def plan(args, manifests, state):
    if state is not None and (state["board"], state["arch"]) != (args.board, args.arch):
        raise ValueError("inventory belongs to another board or architecture")
    if "dashboard" in manifests:
        meta = manifests["dashboard"]
        print(f"Diamond dashboard and kernel ({args.board})  {meta.version}  {meta.size / 2**20:.2f} MiB")
        if state is not None and getattr(args, "check", False):
            print(f"Installed dashboard version  {int(state['boot'])}")
        if state is not None and meta.version <= int(state["boot"]):
            print("Installed boot version is current or newer.")
            return set()
        return {"dashboard"}
    changed = select(manifests, state)
    for name, meta in manifests.items():
        if name in changed:
            if meta != components.validate_previous(args.source / name, PUBLIC_KEY, meta.arch, meta.version):
                raise ValueError(f"{name} changed during verification")
        kind = "dependency" if name in components.RUNTIMES else "app"
        action = f"{meta.size / 2**20:.2f} MiB" if name in changed else "skip"
        print(f"{kind:10} {name:20} {meta.version}  {action}")
    if not changed:
        print("No newer changed apps or dependencies.")
    return changed


def response(channel, expected=None):
    buf = bytearray()
    while len(buf) <= 32768:
        byte = debug.exact(channel, 1)
        if byte == b"\n":
            value = buf.decode()
            if value.startswith("ERR "):
                if value.startswith("ERR the drive contains an unrecognized or pending update"):
                    raise debug.CommandError(
                        "The device protected an existing update/ folder on the physical SD or USB drive. "
                        "The VIRTUA share is separate. Check for a pending restart or use a different "
                        "writable drive. Switching between Wi-Fi and USB uses the same folder.")
                raise debug.CommandError(ascii(value[4:])[1:-1])
            if expected is not None and value != expected:
                raise ValueError("unexpected updater response")
            return value
        buf.extend(byte)
    raise ValueError("oversized updater response")


def send(channel, line):
    debug.write_all(channel, line.encode("ascii") + b"\n")


def early_reply(channel):
    # Older receivers can reject an upload (e.g. an SD write failure)
    # while the host is still sending the body. Report that error now.
    response(channel)
    raise ValueError("unexpected response during USB write")


class ComponentCursor:
    """Find regular-file ranges in a signed CTW stream, including split records."""

    def __init__(self):
        self.header = bytearray()
        self.need = components.RECORD.size
        self.remaining = self.offset = 0
        self.path = None

    def recipe(self, payload):
        # Ranges describe the target stream, so an earlier file growing or
        # shrinking never invalidates later copies. Keep headers, symlinks and
        # small files literal. The device verifies the complete signed block.
        if not self.need:
            return None
        spans = []
        pos = 0
        while pos < len(payload):
            if self.remaining:
                n = min(self.remaining, len(payload) - pos)
                if self.path and n >= MIN_COPY:
                    spans.append((pos, n, self.offset, self.path))
                self.remaining -= n
                self.offset += n
                pos += n
                continue
            n = min(self.need - len(self.header), len(payload) - pos)
            self.header.extend(payload[pos:pos+n])
            pos += n
            if len(self.header) < self.need:
                break
            kind, length, mode, size = components.RECORD.unpack_from(self.header)
            if self.need == components.RECORD.size:
                if (kind not in (components.FILE, components.LINK) or not 0 < length < 4096
                        or mode > 0o777 or size > 2 << 30):
                    self.need = 0  # Unrecognized record layout. Send normal blocks.
                    return None
                self.need += length
                continue
            self.path = bytes(self.header[components.RECORD.size:]) if kind == components.FILE else None
            self.offset, self.remaining = 0, size
            self.header.clear()
            self.need = components.RECORD.size

        if not spans or len(payload) - sum(n for _, n, _, _ in spans) > MAX_RECIPE:
            return None
        # Little-endian range count, then (output position, length, file
        # offset, path length, path) records, then literal bytes in gap order.
        raw = bytearray(struct.pack("<H", len(spans)))
        for start, n, offset, path in spans:
            raw.extend(COPY_RANGE.pack(start, n, offset, len(path)))
            raw.extend(path)
        end = 0
        for start, n, _, _ in spans:
            raw.extend(payload[end:start])
            end = start + n
        raw.extend(payload[end:])
        if len(raw) <= MAX_RECIPE:
            packed = zlib.compress(raw, 1)
            if len(packed) <= TRANSFER_WINDOW and len(packed) < len(payload) // 2:
                return packed
        return None


def send_file(channel, name, data, windowed, progress=None, *, packed=False, recipe=None):
    sent = 0
    if recipe:
        debug.write_all(channel, f"REUSE {name} {len(data)} {len(recipe)}\n".encode("ascii") + recipe)
        sent += len(recipe)
        if progress:
            progress(sent)
        reply = response(channel)
        if reply == "OK":
            return sent, True
        if reply != "MISS":
            raise ValueError("unexpected block reuse response")
        # A missing or changed installed file invalidates only this block.
    original = len(data)
    if packed and original >= 4096:
        compressed = zlib.compress(data, 1)
        if len(compressed) < original * 0.97:
            data = compressed
    # Only use receiver-paced transfers when advertised by the device.
    # Releases which only implement FILE still receive exactly the old bytes.
    stream = windowed and len(data) > TRANSFER_WINDOW
    op = "STREAM" if stream else "FILE"
    if len(data) < original:
        send(channel, f"Z{op} {name} {original} {len(data)}")
    else:
        send(channel, f"{op} {name} {original}")
    view = memoryview(data)
    for offset in range(0, len(view), TRANSFER_WINDOW):
        if stream:
            response(channel, "READY")
        chunk = view[offset:offset + TRANSFER_WINDOW]
        debug.write_all(channel, chunk)
        if progress:
            progress(len(chunk))
    response(channel, "OK")
    return sent + len(data), False


def upload_progress(name):
    started = last_report = time.monotonic()
    sent = 0

    def report(count, detail="", received=None):
        nonlocal sent, last_report
        sent += count
        now = time.monotonic()
        if now - last_report >= 2:
            mib = sent / 2**20
            elapsed = now - started
            if received:
                done = received / 2**20
                status = f"{done:.1f} MiB received  {done / elapsed:.2f} MiB/s effective  {mib:.2f} MiB sent"
            else:
                status = f"{mib:.1f} MiB sent  {mib / elapsed:.2f} MiB/s"
            print(f"  {name}  {status}{detail}", flush=True)
            last_report = now

    return report


def session(channel, args, manifests, *, lan=False):
    hello = response(channel)
    prefix = f"{PROTOCOL} {args.board} {args.arch} "
    if not hello.startswith(prefix) or not re.fullmatch("[0-9a-f]{64}", hello[len(prefix):]):
        raise ValueError("unexpected updater, board or architecture")
    key, public = debug.host_identity(False)
    proof = debug.sign_challenge(key, hello.encode(), "diamond-ota")
    send(channel, f"AUTH {public.hex()} {proof.hex()}")
    inventory_line = response(channel)
    changed = set()
    command = None
    hint = ""
    try:
        inventory = json.loads(inventory_line)
        if not isinstance(inventory, dict):
            raise ValueError("invalid device inventory")
        # TCP already applies backpressure. Stop-and-wait pacing is for CDC.
        windowed = not lan and inventory.get("window_bytes") == TRANSFER_WINDOW
        packed = inventory.get("zlib") == 1
        reuse = inventory.get("reuse") == 1
        if args.check and "system-runtime" in inventory.get("components", {}):
            version = int(inventory["components"]["system-runtime"]["version"])
            features = "block reuse and compression" if reuse and packed else "compression" if packed else "full transfers"
            print(f"Installed updater in system-runtime {version}  ·  {features}")
        if getattr(args, "recover", False):
            if (inventory.get("board"), inventory.get("arch")) != (args.board, args.arch):
                raise ValueError("inventory belongs to another board or architecture")
            if inventory.get("staging") != 1:
                raise ValueError("this installed updater cannot inspect or move update/. "
                                 "Use a different writable drive or connect the physical card to a reader.")
            proof = debug.sign_challenge(key, (hello + " RECOVER").encode(), "diamond-ota")
            command = f"RECOVER {proof.hex()}"
        else:
            changed = plan(args, manifests, inventory)
            if changed and inventory.get("staging") == 1:
                hint = " " + str(min(manifests[name].version for name in changed))
            if args.check:
                if inventory.get("staging") == 1:
                    command = "CHECK" + hint
                else:
                    print("This installed updater reports versions only. The update drive is unchecked.")
    finally:
        if command is None and (args.check or not changed):
            send(channel, "QUIT")
            response(channel, "DONE")
    if command:
        send(channel, command)
        message = response(channel)
        response(channel, "DONE")
        print(ascii(message)[1:-1])
        return
    if args.check or not changed:
        return
    if "dashboard" not in changed:
        if "system-runtime" in changed:
            print("Includes the Diamond updater. New transfer features take effect after restart.", flush=True)
        if reuse:
            print("Reusing matching files on the device. Package sizes above are uncompressed.", flush=True)
        elif not packed:
            print("This device has an older updater. Sending complete changed components.", flush=True)
    send(channel, ("BEGIN DASHBOARD" if "dashboard" in changed else "BEGIN") + hint)
    response(channel, "OK")
    indexes = hashlib.sha256()
    for name, meta in manifests.items():
        if name == "dashboard":
            print("Sending dashboard…", flush=True)
            for filename, data in dashboard_files(args, meta):
                indexes.update(data)
                send_file(channel, filename, data, windowed, upload_progress(filename), packed=packed)
            continue
        indexes.update(meta.signed)
        send_file(channel, f"{name}/{components.MANIFEST}", meta.signed, windowed)
        if name in changed:
            # Parse every occurrence in stream order, even when two blocks
            # share a digest. Only their first occurrence travels on the wire.
            blocks = set(meta.hashes)
            total = len(blocks)
            block_count = f"{total} block" + ("s" if total != 1 else "")
            print(f"Sending {name} ({block_count})…", flush=True)
            progress = upload_progress(name)
            cursor = ComponentCursor() if reuse else None
            sent = reused = received = index = 0
            started = time.monotonic()
            for digest in meta.hashes:
                if digest not in blocks and not cursor:
                    continue
                filename = digest.hex() + ".ctw"
                with (args.source / name / filename).open("rb") as part:
                    data = part.read(ctw.BLOCK + ctw.PART.size + 1)
                if (len(data) > ctw.BLOCK + ctw.PART.size
                        or data[:ctw.PART.size] != ctw.PART.pack(ctw.PART_MAGIC, meta.arch, meta.version)
                        or hashlib.sha256(memoryview(data)[ctw.PART.size:]).digest() != digest):
                    raise ValueError(f"changed block in {name}")
                recipe = cursor.recipe(memoryview(data)[ctw.PART.size:]) if cursor else None
                if digest not in blocks:
                    continue
                blocks.remove(digest)
                index += 1
                detail = f"  block {index}/{total}"
                if reuse:
                    detail += f"  {reused} reused"
                try:
                    wire, copied = send_file(channel, f"{name}/{filename}", data, windowed,
                                             lambda n: progress(n, detail, received if packed or reuse else None),
                                             packed=packed, recipe=recipe)
                except OSError as exc:
                    raise OSError(f"{name} {detail.strip()}: {exc}. "
                                  "Transfer interrupted before commit.") from exc
                sent += wire
                reused += copied
                received += len(data) - ctw.PART.size
            summary = f"  {name}  {block_count} received"
            if packed or reuse:
                summary += (f"  {reused} reused  {sent / 2**20:.2f} MiB transferred"
                            f"  {time.monotonic() - started:.1f}s")
            print(summary, flush=True)
    proof = debug.sign_challenge(key, (hello + " COMMIT ").encode() + indexes.digest(), "diamond-ota")
    print("Verifying update on the device…", flush=True)
    try:
        send(channel, f"COMMIT {proof.hex()}")
        response(channel, "DONE")
    except (OSError, KeyboardInterrupt) as exc:
        raise ValueError("lost final acknowledgment. Check the device before retrying") from exc
    print("Update verified and staged. Keep the drive attached through restart. "
          "To defer, press Y on J36 or tap Restart Later if available. "
          "On older dashboards, choose Restart now if prompted.")


def transfer(args, manifests):
    if not args.usb and not args.port:
        sock = None
        try:
            address = args.host or discover(args.board, args.arch)
            if address:
                print(f"Connecting to LAN updater at {address}…", flush=True)
                sock = socket.create_connection((address, PORT), timeout=3)
        except OSError as exc:
            if args.host:
                raise
            print(f"LAN connection unavailable ({exc}).", file=sys.stderr)
        if sock is not None:
            # Once a session has started, do not silently retarget a different
            # handheld on USB after an identity error or a lost acknowledgment.
            with sock, sock.makefile("rb") as reader:
                sock.settimeout(180)
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                return session((reader.read, sock.send), args, manifests, lan=True)
        print("Trying USB Debug…", flush=True)
    ports = [args.port] if args.port else debug.ports()
    if not ports:
        # The serial interface appears after the PC storage function on macOS.
        print("Waiting for USB Debug…", flush=True)
        deadline = time.monotonic() + 8
        while not ports and time.monotonic() < deadline:
            time.sleep(.4)
            ports = debug.ports()
    if not ports:
        raise ValueError("no USB Debug device. Connect in PC Mode / USB Debug and pair with ./diamond-debug pair")
    if len(ports) > 1:
        raise ValueError("multiple USB devices, select --port")
    with debug.connection(ports[0], io_timeout=180, transferring=True, early_reply=early_reply) as channel:
        caps, namespace = debug.greet(channel)
        if "app-update-v1" not in caps:
            raise ValueError("this firmware lacks the app updater. Install an updated board and apps build first")
        debug.authenticate(channel, caps, namespace=namespace)
        debug.reply_command(channel, "CTW")
        session(channel, args, manifests)


def main():
    parser = argparse.ArgumentParser(prog="./flash BOARD --ota", description=__doc__)
    parser.add_argument("board", choices=BOARDS, help=argparse.SUPPRESS)
    parser.add_argument("apps", nargs="*", type=str.lower, help="app names (default all built apps), or dashboard alone")
    parser.add_argument("--list", action="store_true", help="print supported app names")
    parser.add_argument("--arch", choices=("arm", "arm64"), default="arm")
    parser.add_argument("--source", type=Path, help="signed app catalog or board directory for dashboard")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="verify the local release offline")
    mode.add_argument("--check", action="store_true", help="compare with a live device without staging")
    mode.add_argument("--recover", action="store_true",
                      help="move a verified, already-installed update/ aside on the paired device without staging or restarting")
    parser.add_argument("--inventory", type=Path, help="compare with a saved device inventory offline")
    link = parser.add_mutually_exclusive_group()
    link.add_argument("--host", type=lan_ip, help="only use this LAN IPv4 address")
    link.add_argument("--usb", action="store_true", help="skip LAN discovery")
    link.add_argument("--port", help="use a specific USB Debug port")
    args = parser.parse_intermixed_args()
    if args.list:
        print(" ".join(components.APPS))
        print("Aliases: " + ", ".join(f"{a}={s}" for a, s in ALIASES.items()))
        print("Separate board update: dashboard (includes kernel)")
        return
    if args.arch == "arm64" and args.board != "alcatel-pixi7":
        parser.error("ARM64 app updates are supported only on alcatel-pixi7")
    if args.recover:
        if args.inventory or args.apps or args.source:
            parser.error("--recover operates on the device only. Omit app names, --source and --inventory.")
        return transfer(args, {})
    if args.inventory and args.check:
        parser.error("use --inventory for offline comparison or --check for a connected device")
    root = Path(os.environ.get("DIAMOND_FLASH_ROOT", ROOT))
    folder = args.board if "dashboard" in args.apps else "update"
    args.source = args.source or root / "build/package" / args.arch / folder
    manifests = catalog(args)
    if args.dry_run or args.inventory:
        plan(args, manifests, json.loads(args.inventory.read_bytes()) if args.inventory else None)
    else:
        transfer(args, manifests)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nUpdate cancelled before commit.", file=sys.stderr)
        sys.exit(130)
    except (ValueError, TypeError, KeyError, OSError, subprocess.SubprocessError, debug.CommandError) as exc:
        sys.exit(f"Diamond update failed: {exc}")
