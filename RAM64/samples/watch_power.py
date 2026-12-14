"""Watch J36 power counters through the running solver, without opening any USB ports."""
import argparse
from datetime import datetime
import json
import time
import urllib.request


def watch(port, once=False):
    url = f"http://127.0.0.1:{port}/state"
    previous = set()
    while True:
        stamp = datetime.now().astimezone().isoformat(timespec="seconds")
        try:
            with urllib.request.urlopen(url, timeout=3) as stream:
                snapshot = json.load(stream)
            nodes = [n for n in snapshot["nodes"] if n.get("board") == 1 and n["transport"] == "serial"]
            current = {n["key"] for n in nodes}
            for key in sorted(previous-current):
                print(stamp, key, "disconnected", flush=True)
            for n in nodes:
                stats = n.get("power") or {}
                detail = " ".join(f"{k}={v}" for k, v in stats.items())
                print(stamp, n["key"], f"load={n['load']}%", f"tiles={n['solved']}",
                      detail or "no power counters on this image or solver", flush=True)
            if not nodes:
                print(stamp, "No J36 connected", flush=True)
            previous = current
        except (OSError, ValueError, KeyError) as exc:
            print(stamp, "Solver unavailable", str(exc), flush=True)
        if once:
            return
        time.sleep(2)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--http", type=int, default=8764, help="solver port")
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    try:
        watch(args.http, args.once)
    except KeyboardInterrupt:
        pass
