#!/usr/bin/env python3
"""Hyper Memory statistics, page operations and resident FP32 math over Diamond USB CDC."""
import argparse
import json
from pathlib import Path
import struct
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "RAM64/host"))
import ram64


def info(node):
    values = struct.unpack("<12I", node.request("hyper_info"))
    magic, pages, page_size, pool, scratch, metadata, arena, used, mapped, unique, raw, refused = values
    if (magic != 0x31505948 or page_size != 16384 or node.board != 1 or
            node.storage != pages * page_size or node.words * 4 != scratch or
            not raw <= unique <= mapped <= pages or used > arena or
            scratch + metadata + arena > pool):
        raise ValueError("invalid J36 Hyper Memory report")
    stats = dict(logical_bytes=node.storage, physical_pool_bytes=pool, scratch_bytes=scratch,
                metadata_bytes=metadata, staging_bytes=pool-scratch-metadata-arena,
                arena_bytes=arena, used_bytes=used, free_bytes=arena-used,
                page_bytes=page_size, mapped_bytes=mapped*page_size,
                logical_pages=pages, zero_pages=pages-mapped, unique_pages=unique,
                shared_pages=mapped-unique, raw_pages=raw, compressed_pages=unique-raw,
                mapped_to_used_ratio=round(mapped*page_size/used, 3) if used else None,
                refused_saves=refused, adaptive=False)
    try:
        response = node.request("hyper_stats")
    except ValueError as exc:
        if str(exc) == "opcode":  # Original HYP1 worker
            return stats
        raise
    magic, active, last, peak, jobs, slices, small, hits = struct.unpack("<8I", response)
    if magic != 0x31534D48 or max(active, last) > peak or peak > pool:
        raise ValueError("invalid adaptive solver report")
    stats.update(adaptive=True, active_bytes=active, last_bytes=last, peak_bytes=peak,
                 jobs=jobs, tiles=slices, fallback_count=small, wifi_hits=hits)
    return stats


def solve(node, op, a, b, out, m, n, k=0):
    """Compute on FP32 tensors already in the logical store. Offsets are words."""
    if (op not in ram64.MATH or m < 1 or not 1 <= n <= ram64.CHUNK or
            not 0 <= k <= ram64.CHUNK or (op == "matmul") != bool(k) or k*n > 1 << 20):
        raise ValueError("invalid operation or shape")
    width = k or n
    right = k*n if k else m*n if op in ("add", "mul") else 0
    # Reject aliases across the entire tensor before dispatching any band.
    for pos, size in ((a, m*width), (b, right), (out, m*n)):
        if pos < 0 or pos+size > node.storage//4:
            raise ValueError("tensor out of bounds")
    if (a < out+m*n and out < a+m*width) or (right and b < out+m*n and out < b+right):
        raise ValueError("output overlap")
    rows = (1 << 20) // max(width, n)
    if k:
        rows = min(rows, (1 << 24) // (k*n))
    with node.lock:
        for row in range(0, m, rows):
            rb = b + row*n if right and not k else b
            node.request("hyper_" + op, a + row*width, rb, out + row*n, min(rows, m-row), n, k)


def report(stats):
    ratio = stats["mapped_to_used_ratio"]
    solver = "Legacy solver    3 MiB direct"
    if stats["adaptive"]:
        solver = (f'Adaptive solver  {stats["last_bytes"]:,} bytes last, {stats["peak_bytes"]:,} peak, '
                  f'{stats["active_bytes"]:,} active\n'
                  f'Computation      {stats["jobs"]} commands, {stats["tiles"]} tiles, '
                  f'{stats["fallback_count"]} small-buffer uses, {stats["wifi_hits"]} Wi-Fi hits')
    return "\n".join((
        f'J36 Ultra   Hyper Memory   {stats["logical_bytes"] / 2**30:.2f} GiB logical limit',
        f'Physical pool    {stats["physical_pool_bytes"] / 2**20:10.3f} MiB',
        solver,
        f'Mapped data      {stats["mapped_bytes"] / 2**20:10.3f} MiB',
        f'Backing used     {stats["used_bytes"] / 2**20:10.3f} MiB',
        f'Backing free     {stats["free_bytes"] / 2**20:10.3f} MiB',
        f'Mapped / used    {str(ratio)+"x" if ratio else "empty"}',
        f'Pages            {stats["compressed_pages"]} compressed, {stats["raw_pages"]} raw, '
        f'{stats["shared_pages"]} shared, {stats["zero_pages"]} zero',
        f'Refused saves    {stats["refused_saves"]}',
    ))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", help="explicit J36 serial device (default: unique RAM64 USB device)")
    parser.add_argument("--json", action="store_true", help="machine-readable counters in bytes")
    parser.add_argument("--watch", action="store_true", help="refresh statistics every second")
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("info")
    cmd = commands.add_parser("solve", help="run on resident FP32 tensors, using logical word offsets")
    cmd.add_argument("op", choices=ram64.MATH)
    for arg in ("a", "b", "out", "m", "n"):
        cmd.add_argument(arg, type=int)
    cmd.add_argument("k", type=int, nargs="?", default=0)
    for op in ("read", "write", "trim"):
        cmd = commands.add_parser(op)
        cmd.add_argument("page", type=int, help="zero-based 16 KiB page")
        if op == "trim":
            cmd.add_argument("count", type=int)
        else:
            cmd.add_argument("file", type=Path, help="exactly one 16 KiB page")
    args = parser.parse_args()
    if args.watch and args.command not in (None, "info"):
        parser.error("--watch only applies to info")
    port = args.port
    if not port:
        ports = ram64.serial_ports(())
        if len(ports) != 1:
            parser.error("connect one RAM64 worker or select it with --port")
        port = next(iter(ports.values()))
    node = ram64.Node(port, ram64.Serial(port), "serial")
    try:
        stats = info(node)
        if args.command == "solve":
            if not stats["adaptive"]:
                parser.error("this board needs an adaptive dram.img")
            solve(node, args.op, args.a, args.b, args.out, args.m, args.n, args.k)
            stats = info(node)
        if args.command in ("read", "write", "trim"):
            count = getattr(args, "count", 1)
            if count < 1 or args.page < 0 or args.page + count > stats["logical_pages"]:
                parser.error("invalid page range")
            offset = args.page * ram64.CHUNK
            memory = ram64.Memory([node])
            if args.command == "trim":
                node.request("hyper_trim", b=offset, n=count * ram64.CHUNK)
            elif args.command == "write":
                with args.file.open("rb") as stream:
                    data = stream.read(stats["page_bytes"] + 1)
                if len(data) != stats["page_bytes"]:
                    parser.error("write requires exactly one 16 KiB file")
                memory.write(offset, data)
                if memory.read(offset, ram64.CHUNK) != data:
                    raise OSError("page readback failed")
            else:
                data = memory.read(offset, ram64.CHUNK)
                with args.file.open("xb") as stream:
                    stream.write(data)
            stats = info(node)
        while True:
            print(json.dumps(stats) if args.json else report(stats), flush=True)
            if not args.watch:
                break
            time.sleep(1)
            stats = info(node)
    finally:
        node.close()


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as exc:
        sys.exit(f"Hyper Memory: {exc}")
    except KeyboardInterrupt:
        pass
