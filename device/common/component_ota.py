#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Host-side signed component OTA. Raw writes remain in the native flash tool."""
import argparse
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
from urllib import request
from urllib.parse import urlsplit
import zipfile

BOARDS = ("j36-ultra", "alcatel-pixi7")
ACTIONS = {"kernel": "diamond", "apps": "apps"}
METADATA = "flash-metadata"
LOADERS = {"j36-ultra": "MVIIFlash.bin", "alcatel-pixi7": "prog_firehose.mbn"}
MIB = 1024 * 1024
LIMIT = {"kernel": 32 * MIB, "apps": 2048 * MIB, METADATA: 25 * MIB}
BOARD_LIMIT = {("j36-ultra", "kernel"): 9 * MIB, ("j36-ultra", "apps"): 1200 * MIB}
MANIFEST_MAX, SIG_MAX, KEY_MAX = 64 * 1024, 1024, 16 * 1024
SHA = re.compile(r"[0-9a-f]{64}")
CHANNEL = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
VERSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,63}")
DEFAULT_BASE = "https://cybertwip.com/ota/diamond/v1/"


def need(condition, message):
    if not condition:
        raise ValueError(message)


def bounded(path, limit):
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    need(0 < len(data) <= limit, f"invalid size: {path.name}")
    return data


def strict_json(raw):
    def pairs(items):
        result = {}
        for key, value in items:
            need(key not in result, f"duplicate JSON member: {key}")
            result[key] = value
        return result
    return json.loads(raw.decode("utf-8"), object_pairs_hook=pairs)


def load_signed(raw, sig, pem, board, channel):
    with tempfile.TemporaryDirectory(prefix="diamond-signature-") as temp:
        folder = Path(temp)
        for name, data in (("release", raw), ("signature", sig), ("key", pem)):
            (folder / name).write_bytes(data)
        # openssl rsa validates the key type, rather than silently accepting a
        # differently typed public key through the generic dgst command.
        key_check = subprocess.run(
            ["openssl", "rsa", "-pubin", "-noout", "-in", str(folder / "key")],
            capture_output=True, check=False,
        )
        need(key_check.returncode == 0, "expected an RSA release public key")
        check = subprocess.run(
            ["openssl", "dgst", "-sha256", "-verify", str(folder / "key"),
             "-signature", str(folder / "signature"), str(folder / "release")],
            capture_output=True, check=False,
        )
        need(check.returncode == 0, "release signature verification failed")
    obj = strict_json(raw)
    need(isinstance(obj, dict) and set(obj) == {
        "schema", "board", "channel", "sequence", "components"}, "invalid manifest envelope")
    need(board in BOARDS and CHANNEL.fullmatch(channel) is not None and
         obj["board"] == board and obj["channel"] == channel and
         type(obj["schema"]) is int and obj["schema"] == 1, "manifest board, channel or schema mismatch")
    need(type(obj["sequence"]) is int and 0 < obj["sequence"] < 2**63,
         "invalid release sequence")
    components = obj["components"]
    need(isinstance(components, list) and 1 <= len(components) <= len(LIMIT), "invalid component list")
    selected = {}
    for item in components:
        need(isinstance(item, dict) and set(item) == {"id", "version", "size", "sha256", "path"},
             "invalid component entry")
        name = item["id"]
        need(isinstance(name, str) and name in LIMIT and name not in selected,
             "unknown or duplicate component")
        digest = item["sha256"]
        size = item["size"]
        version = item["version"]
        need(isinstance(digest, str) and SHA.fullmatch(digest) and item["path"] == "blobs/" + digest
             and isinstance(version, str) and VERSION.fullmatch(version)
             and type(size) is int and 0 < size <= BOARD_LIMIT.get((board, name), LIMIT[name]),
             f"invalid {name} size, path, hash or version")
        if name in ACTIONS:
            need(size % (512 if name == "kernel" else MIB) == 0, f"unaligned {name} image")
        selected[name] = item
    present = set(selected) & ACTIONS.keys()
    need(present and (board != "alcatel-pixi7" or present == ACTIONS.keys()),
         "Pixi 7 requires a matched kernel/apps pair; other releases require at least one image")
    return obj["sequence"], selected


def plan_update(current, previous, board):
    sequence, components = current
    old_sequence, old = previous or (0, {})
    if previous:
        need(sequence >= old_sequence, "release rollback refused")
        if sequence == old_sequence:
            need(components == old, "different manifest reuses installed sequence")
        need((set(old) & ACTIONS.keys()) <= set(components), "release dropped an installed image")
    changed = [x for x in ("apps", "kernel") if x in components and
               components[x]["sha256"] != old.get(x, {}).get("sha256")]
    # The sealed Pixi apps partition and boot pin must agree, even if only one
    # of the supplied artifacts has a new digest. Cache still deduplicates bytes.
    return ["apps", "kernel"] if changed and board == "alcatel-pixi7" else changed


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("update server redirected; use its canonical HTTPS feed URL")


class Feed:
    def __init__(self, base):
        u = urlsplit(base)
        need(u.scheme == "https" and u.hostname and not u.username and not u.password
             and not u.query and not u.fragment and u.path.endswith("/"),
             "feed must be a canonical https:// URL ending in /")
        self.base = base
        self.opener = request.build_opener(NoRedirect(), request.HTTPSHandler(context=ssl.create_default_context()))

    def open(self, rel):
        # All call sites supply static paths, validated channel/board names or
        # the exact signed content-addressed path.
        response = self.opener.open(
            request.Request(self.base + rel, headers={"Accept-Encoding": "identity"}), timeout=30)
        if response.status != 200 or response.headers.get("Content-Encoding", "identity") != "identity":
            response.close()
            raise ValueError("unexpected update response")
        return response

    def small(self, rel, limit):
        with self.open(rel) as inp:
            data = inp.read(limit + 1)
        need(0 < len(data) <= limit, "invalid feed metadata size")
        return data


class LocalFeed:
    """A copy of the very same signed static feed on disk, without network."""
    def __init__(self, directory):
        self.directory = directory.resolve(strict=True)

    def open(self, rel):
        # The disk store may be removable. A local feed cannot point outside
        # itself via symlink and cannot supply a FIFO or special file.
        candidate = (self.directory / rel).resolve(strict=True)
        need(candidate.is_relative_to(self.directory) and candidate.is_file(),
             "unexpected local feed file")
        return candidate.open("rb")

    def small(self, rel, limit):
        with self.open(rel) as inp:
            data = inp.read(limit + 1)
        need(0 < len(data) <= limit, "invalid feed metadata size")
        return data


def verify_blob(stream, item, dest=None):
    remaining = item["size"]
    digest = hashlib.sha256()
    while remaining:
        block = stream.read(min(MIB, remaining))
        need(block, f"truncated {item['id']} blob")
        remaining -= len(block)
        digest.update(block)
        if dest is not None:
            dest.write(block)
    need(not stream.read(1), f"oversized {item['id']} blob")
    need(digest.hexdigest() == item["sha256"], f"hash mismatch: {item['id']}")


def stage_blob(feed, cache, item, output):
    cache.mkdir(mode=0o700, parents=True, exist_ok=True)
    final = cache / item["sha256"]
    # Always copy while verifying into private staging; do not expose mutable
    # cache paths or symlinks to the native flasher.
    if final.is_file():
        try:
            with final.open("rb") as src, output.open("wb") as dst:
                verify_blob(src, item, dst)
            return
        except ValueError:
            pass
    with feed.open(item["path"]) as src, output.open("wb") as dst:
        verify_blob(src, item, dst)
    fd, temp_path = tempfile.mkstemp(prefix=".diamond-blob-", dir=cache)
    try:
        with os.fdopen(fd, "wb") as dst, output.open("rb") as src:
            verify_blob(src, item, dst)
        os.replace(temp_path, final)
    finally:
        Path(temp_path).unlink(missing_ok=True)


def unpack_metadata(archive, stage, board):
    limits = {"release.json": 4*MIB, "SHA256SUMS": 4*MIB, LOADERS[board]: 16*MIB}
    with zipfile.ZipFile(archive) as src:
        infos = src.infolist()
        names = [i.filename for i in infos]
        need(len(infos) == len(limits) and set(names) == set(limits),
             "unexpected entries in signed flash metadata")
        for item in infos:
            need(0 < item.file_size <= limits[item.filename], "invalid flash metadata size")
            with src.open(item) as inp, (stage / item.filename).open("xb") as out:
                data = inp.read(limits[item.filename] + 1)
                need(len(data) == item.file_size, "invalid flash metadata stream")
                out.write(data)


def copy_metadata(source, stage, board):
    for name, limit in (("release.json", 4*MIB), ("SHA256SUMS", 4*MIB), (LOADERS[board], 16*MIB)):
        (stage / name).write_bytes(bounded(source / name, limit))


def stage_package(feed, cache, staged, board, components, actions, source=None):
    if METADATA in components:
        archive = staged / ".metadata.zip"
        stage_blob(feed, cache, components[METADATA], archive)
        unpack_metadata(archive, staged, board)
        archive.unlink()
    else:
        need(source is not None, "signed flash-metadata missing; supply the matching local --package")
        copy_metadata(source, staged, board)
    release = strict_json(bounded(staged / "release.json", 4*MIB))
    need(isinstance(release, dict) and release.get("board") == board and
         isinstance(release.get("images"), dict), "metadata is for a different board or invalid")
    for name, command in ACTIONS.items():
        if name not in components:
            continue
        record = release["images"].get(command, {})
        item = components[name]
        expected_name = "diamond-apps.img" if name == "apps" else "boot.img"
        if name == "apps" and isinstance(record, dict) and record.get("filename") == "apps.img":
            expected_name = "apps.img"
        need(isinstance(record, dict) and record.get("filename") == expected_name and
             record.get("sha256") == item["sha256"] and record.get("size_bytes") == item["size"],
             f"{name} differs from the native flash receipt")
        if name in actions:
            stage_blob(feed, cache, item, staged / expected_name)
            sums = staged / "SHA256SUMS"
            if expected_name == "apps.img" and not any(
                    line.endswith("  apps.img") for line in sums.read_text().splitlines()):
                with sums.open("a") as inventory:
                    inventory.write(f"{item['sha256']}  {expected_name}\n")


def run_native(flash, board, stage, actions, apply, yes, device):
    commands = []
    for action in actions:
        cmd = [str(flash), board, ACTIONS[action], "--package", str(stage), "--verify",
               "--no-pre-read" if board == "j36-ultra" else "--device-digest"]
        if device:
            cmd += ["--device", device]
        commands.append(cmd)
        subprocess.run(cmd + ["--dry-run"], check=True)
    if apply:
        # Do not reboot between a paired boot/apps update. The ordinary native
        # flasher still validates device/layout and verifies written bytes.
        if not yes:
            need(input("Type FLASH to install the verified component plan: ").strip() == "FLASH",
                 "confirmation did not match; no writes requested")
        for cmd in commands:
            subprocess.run(cmd + ["--yes"], check=True)
        print("All selected components passed the native verifier. Reboot manually after all writes.")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("board", choices=BOARDS)
    source = p.add_mutually_exclusive_group()
    source.add_argument("--base", default=DEFAULT_BASE)
    source.add_argument("--feed-dir", type=Path, help="offline copy of the v1 feed root")
    p.add_argument("--channel", default="stable")
    p.add_argument("--key", type=Path, required=True, help="trusted out-of-band RSA public key PEM")
    p.add_argument("--installed", type=Path, help="latest.json actually installed on THIS device; sibling .sig required")
    p.add_argument("--bootstrap", action="store_true", help="explicitly install every image in feed without an installed manifest")
    p.add_argument("--package", type=Path, help="matching local native package when flash-metadata is not published")
    p.add_argument("--cache", type=Path, default=Path.home()/".cache"/"diamond-ota"/"blobs")
    p.add_argument("--device")
    p.add_argument("--preflight", action="store_true", help="download, verify and dry-run native flashing (no USB)")
    p.add_argument("--apply", action="store_true", help="actually write selected partitions")
    p.add_argument("--yes", action="store_true")
    p.add_argument("--receipt", type=Path, help="new directory for the signed installed receipt (after successful writes only)")
    a = p.parse_args(argv)
    need(CHANNEL.fullmatch(a.channel), "invalid channel")
    need(not (a.bootstrap and a.installed), "choose --installed or --bootstrap")
    need(not a.apply or ((a.installed or a.bootstrap) and a.receipt),
         "--apply requires --receipt and either --installed or --bootstrap")
    need(not a.receipt or a.apply, "--receipt requires --apply")
    need(not a.yes or a.apply, "--yes requires --apply")
    need(not a.receipt or not a.receipt.exists(), "receipt directory already exists")
    key = bounded(a.key, KEY_MAX)
    feed = LocalFeed(a.feed_dir) if a.feed_dir else Feed(a.base)
    path = f"{a.channel}/{a.board}/latest.json"
    raw, sig = feed.small(path, MANIFEST_MAX), feed.small(path+".sig", SIG_MAX)
    current = load_signed(raw, sig, key, a.board, a.channel)
    previous = None
    if a.installed:
        previous = load_signed(bounded(a.installed, MANIFEST_MAX),
                               bounded(a.installed.with_name(a.installed.name+".sig"), SIG_MAX),
                               key, a.board, a.channel)
    actions = plan_update(current, previous, a.board)
    sequence, components = current
    print(f"{a.board} {a.channel} release {sequence}: "
          + (", ".join(f"{x} {components[x]['version']} ({components[x]['size']} bytes)" for x in actions)
             or "no changed image components"), flush=True)
    if not (a.preflight or a.apply):
        return
    receipt = a.receipt
    if receipt:
        # Reserve the destination before any USB write. An empty directory on
        # failure or interruption is intentionally not an installed receipt.
        receipt.mkdir(mode=0o700, parents=False, exist_ok=False)
    try:
        if actions:
            with tempfile.TemporaryDirectory(prefix="diamond-ota-") as temp:
                stage = Path(temp)
                stage_package(feed, a.cache, stage, a.board, components, actions, a.package)
                run_native(Path(__file__).resolve().parents[2]/"flash", a.board, stage, actions,
                           a.apply, a.yes, a.device)
        if receipt:
            (receipt/"latest.json.sig").write_bytes(sig)
            (receipt/"latest.json").write_bytes(raw)
            print(f"Save this manifest for this device only: {receipt/'latest.json'}")
    except BaseException:
        if receipt:
            shutil.rmtree(receipt)
        raise


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, RuntimeError, subprocess.CalledProcessError, zipfile.BadZipFile) as exc:
        print(f"Diamond OTA: {exc}", file=sys.stderr)
        sys.exit(1)
