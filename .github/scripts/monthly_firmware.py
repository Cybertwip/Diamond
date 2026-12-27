#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Freeze one default-branch revision and publish a complete Diamond release."""
import argparse
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from urllib.parse import urlencode
import zipfile

COMMON = Path(__file__).resolve().parents[2] / "device/common"
sys.path.insert(0, str(COMMON))
import ctw_components
import release_package
import split_ctw
sys.path.pop(0)

REPO = "cybertwip/Diamond"
TAG = re.compile(r"diamond-\d{4}\.(?:0[1-9]|1[0-2])")
SHA = re.compile(r"[a-f0-9]{40}")
SOURCES = ("apps", "device", "tools", "MVII", "firmware", "Makefile", "build*.sh",
           "flash", "diamond-debug", "*.config", "SOURCE_REVISIONS.json", ".gitmodules",
           ".github/scripts/patches", ":(exclude,glob)**/*.md", ":(exclude,glob)**/docs/**")
COMPONENTS = {32: ("apps", "alcatel-pixi7", "joinet-j13", "j36-ultra"),
              64: ("apps", "alcatel-pixi7")}
BOARD_FILES = {"alcatel-pixi7": ("splash.img", "prog_firehose.mbn"),
               "j36-ultra": ("diamond-lk.img", "MVIIFlash.bin"),
               "joinet-j13": ("splash.img", "stock-boot.img")}
PLATFORMS = ("linux", "windows", "macos")
STREAM_FILES = {
    "linux": ("diamond-stream", "diamond-stream.desktop", "icons/hicolor/256x256/apps/diamond-stream.png"),
    "windows": ("diamond-stream.exe",),
    "macos": ("Diamond Stream.app/Contents/MacOS/diamond-stream", "Diamond Stream.app/Contents/Info.plist",
              "Diamond Stream.app/Contents/Resources/Diamond.icns", "Diamond Stream.app/Contents/_CodeSignature/CodeResources"),
}
LIMIT = 2 << 30
MAX_ASSETS = 1000
APP_ASSET = re.compile(r"diamond-(arm|arm64)-app-([a-z0-9-]{1,63})\.ctwpack")


def api(path, *, pages=False, method="GET", body=None):
    command = ["gh", "api", "--method", method, f"repos/{REPO}/{path}"]
    if pages:
        command.extend(("--paginate", "--slurp"))
    if body is not None:
        command.extend(("--input", "-"))
    result = json.loads(subprocess.check_output(command, input=json.dumps(body).encode() if body else None))
    return [item for page in result for item in page] if pages else result


def utc(when):
    return datetime.fromisoformat(when.replace("Z", "+00:00")).astimezone(timezone.utc)


def cutoff_revision(cutoff, ref, activity, previous):
    # Repository activity records when GitHub received the ref change, even
    # for backdated commits and pushes which did not trigger a workflow.
    changes = []
    for event in activity:
        if event["ref"] != ref:
            continue
        when = utc(event.get("timestamp") or event["pushed_at"])
        if when < cutoff:
            changes.append((when, int(event["id"]), event))
    if not changes:
        return None
    changes.sort(key=lambda row: row[:2])
    sha = changes[-1][2]["after"]
    if not SHA.fullmatch(sha) or sha == "0" * 40:
        raise ValueError("Default branch was absent at the cutoff")
    if previous:
        baseline = f"refs/tags/{previous}^{{commit}}"
    else:
        # Bootstrap from the first push since the *previous* cutoff. Pushes
        # during cooldown become eligible in the next monthly window.
        start = (cutoff.replace(day=1) - timedelta(days=1)).replace(day=26)
        first = next((event for when, _, event in changes if when >= start), None)
        if not first:
            return None
        baseline = first["before"]
        if not SHA.fullmatch(baseline):
            raise ValueError("Invalid first push baseline")
        if baseline == "0" * 40:
            baseline = subprocess.check_output(["git", "mktree"], input=b"").decode().strip()
    # Refuse a revision that was subsequently removed from trusted history.
    subprocess.run(["git", "merge-base", "--is-ancestor", sha, "HEAD"], check=True)
    diff = subprocess.run(["git", "diff", "--quiet", "--no-ext-diff", "--ignore-submodules=none",
                           baseline, sha, "--", *SOURCES])
    if diff.returncode == 1:
        return sha
    diff.check_returncode()
    return None


def releases():
    return {r["tag_name"]: r for r in api("releases?per_page=100", pages=True)
            if TAG.fullmatch(r["tag_name"])}


def plan():
    # A re-run must refer to the same month even if started weeks later.
    run = api("actions/runs/" + os.environ["GITHUB_RUN_ID"])
    started = utc(run["created_at"])
    cutoff = started.replace(day=26, hour=0, minute=0, second=0, microsecond=0)
    tag = cutoff.strftime("diamond-%Y.%m")
    published = max((t for t, r in releases().items() if not r["draft"]), default=None)
    if started < cutoff or (published and published >= tag):
        print(f"{tag} is outside its release window or already published.")
        return
    ref = os.environ["GITHUB_REF"]
    query = urlencode(dict(ref=ref, per_page=100, time_period="quarter", direction="desc"))
    sha = cutoff_revision(cutoff, ref, api("activity?" + query, pages=True), published)
    if not sha:
        print(f"No source changes eligible for {tag}.")
        return
    if os.environ["SIGNING_CONFIGURED"] != "true":
        raise ValueError("Set DIAMOND_UPDATE_KEY before building a monthly release")
    print(f"{tag} will use {sha} as of {cutoff.isoformat()} (exclusive).")
    with open(os.environ["GITHUB_OUTPUT"], "a") as stream:
        print(f"sha={sha}\ntag={tag}", file=stream)


def archive(source, prefix, output, *, apps_digest=None):
    with zipfile.ZipFile(output, "x", compression=zipfile.ZIP_DEFLATED) as package:
        members = sorted(source.rglob("*")) if apps_digest is None else [source / release_package.SHARED_APPS]
        for path in members:
            if path.is_symlink() or "\\" in path.name:
                raise ValueError(f"Unsafe archive member {path}")
            if path.is_dir():
                continue
            info = zipfile.ZipInfo.from_file(path, prefix / path.relative_to(source))
            # Artifact downloads lose executable bits on Linux and macOS.
            if path.name in ("flash", "diamond-debug", "diamond-stream"):
                info.external_attr |= 0o755 << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            with package.open(info, "w") as dest, path.open("rb") as src:
                shutil.copyfileobj(src, dest, 1 << 20)
        if apps_digest is not None:
            # Raw app ZIPs can be flashed separately from the much larger CTW pack.
            package.writestr((prefix / release_package.APPS_CHECKSUM).as_posix(),
                             release_package.apps_checksum(apps_digest))


def check_dependencies(slugs):
    """A release must provide every runtime needed by its apps for this architecture."""
    for slug in slugs:
        if slug in ctw_components.APPS:
            for runtime in ctw_components.dependencies(slug):
                if runtime not in slugs:
                    raise ValueError(f"Missing {runtime} dependency for {slug}")


def files(directory):
    names = {f"diamond-{bundle}-{platform}.zip" for bundle in ("tools", "stream") for platform in PLATFORMS}
    catalogs = {"arm": set(), "arm64": set()}
    for bits, components in COMPONENTS.items():
        arch = "arm" if bits == 32 else "arm64"
        names.update(f"diamond-{arch}-{component}.{ext}"
                     for component in components for ext in ("ctwpack", "zip"))
    for path in directory.iterdir():
        if path.name in names or path.name in ("SHA256SUMS", "SHA256SUMS.sig"):
            continue
        match = APP_ASSET.fullmatch(path.name)
        if not match or match[2] not in ctw_components.PACKAGES:
            raise ValueError(f"Unexpected release asset {path.name}")
        catalogs[match[1]].add(match[2])
        names.add(path.name)
    for slugs in catalogs.values():
        check_dependencies(slugs)
    if len(names) + 2 > MAX_ASSETS:
        raise ValueError("Too many release assets including signed checksums")
    for name in sorted(names):
        path = directory / name
        if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size < LIMIT:
            raise ValueError(f"Missing, empty or oversized release asset {name} (must be under 2 GiB)")
        yield path


def apps_inputs(source):
    update = source / "update"
    full = split_ctw.full_directory(update)
    required = ["apps.img", (full / "apps.ctw").relative_to(source).as_posix()]
    if full == update:
        if update.is_dir() and any(path.is_dir() for path in update.iterdir()):
            raise ValueError("Component folders require a signed full apps update")
        return required, []
    contents = update / split_ctw.CONTENTS_FILE
    split_ctw._require_regular(contents)
    with contents.open("rb") as stream:
        if stream.readline(64) != (split_ctw.CONTENTS_TITLE + "\n").encode():
            raise ValueError("Invalid CTW contents listing")
    required.append(contents.relative_to(source).as_posix())
    slugs = []
    for folder in sorted(update.iterdir()):
        if folder in (full, contents):
            continue
        if folder.is_symlink() or not folder.is_dir() or folder.name not in ctw_components.PACKAGES:
            raise ValueError(f"Unexpected entry in CTW release: {folder.name}")
        required.append(f"update/{folder.name}/{ctw_components.MANIFEST}")
        slugs.append(folder.name)
    if not slugs:
        raise ValueError("Missing signed app components")
    check_dependencies(slugs)
    return required, slugs


def package(artifacts, output):
    output.mkdir()
    for bits, components in COMPONENTS.items():
        arch = "arm" if bits == 32 else "arm64"
        shared_digest = None
        for component in components:
            apps = component == "apps"
            artifact = "apps" if apps else "boot-" + component
            source = artifacts / f"{artifact}-arm{bits}"
            name = f"diamond-{arch}-{component}"
            image = "apps.img" if apps else "boot.img"
            if apps:
                required, slugs = apps_inputs(source)
            else:
                required = (image, "update.ctw", "release.json", *BOARD_FILES[component])
            release_package.verify_checksums(source, required=required)
            if not apps:
                receipt = release_package.json_file(source / "release.json")
                shared = receipt["images"]["apps"]
                if (receipt["board"] != component or shared["filename"] != "apps.img" or
                        shared["sha256"] != shared_digest):
                    raise ValueError(f"{name} does not match the shared apps release")
            pack = output / f"{name}.ctwpack"
            subprocess.run([sys.executable, COMMON / "update_package.py", "pack", source,
                            str(bits), component, pack], check=True)
            with pack.open("rb") as stream:
                header = split_ctw.HEADER.unpack(stream.read(split_ctw.HEADER.size))
            if release_package.sha256(source / image) != header[-1].hex():
                raise ValueError(f"Signed update differs from raw {name}")
            if apps:
                shared_digest = header[-1].hex()
                for slug in slugs:
                    asset = output / f"diamond-{arch}-app-{slug}.ctwpack"
                    subprocess.run([sys.executable, COMMON / "update_package.py", "pack", source,
                                    str(bits), f"app-{slug}", asset], check=True)
                    if not asset.is_file():
                        raise ValueError(f"Missing component pack {asset.name}")
            prefix = Path(arch) if apps else Path(arch) / component
            archive(source, prefix, output / f"{name}.zip", apps_digest=shared_digest if apps else None)
    for platform in PLATFORMS:
        source = artifacts / f"tools-{platform}"
        needed = ("flash.exe", "diamond-debug.py", "libusb-1.0.dll") if platform == "windows" else (
            "flash", "diamond-debug")
        if not all((source / name).is_file() and (source / name).stat().st_size for name in needed):
            raise ValueError(f"Incomplete {platform} tool bundle")
        archive(source, Path("tools") / platform, output / f"diamond-tools-{platform}.zip")
        source = artifacts / f"stream-{platform}"
        if not all((source / name).is_file() and (source / name).stat().st_size
                   for name in (*STREAM_FILES[platform], "README.md")):
            raise ValueError(f"Incomplete {platform} stream bundle")
        archive(source, Path("stream") / platform, output / f"diamond-stream-{platform}.zip")
    with (output / "SHA256SUMS").open("x") as stream:
        for path in files(output):
            print(f"{release_package.sha256(path)}  {path.name}", file=stream)


def publish(output, tag, sha):
    if not TAG.fullmatch(tag) or not SHA.fullmatch(sha):
        raise ValueError("Invalid release coordinates")
    sums, sig = output / "SHA256SUMS", output / "SHA256SUMS.sig"
    subprocess.run([split_ctw.openssl(), "pkeyutl", "-verify", "-rawin", "-pubin", "-inkey",
                    split_ctw.PUBLIC_KEY, "-in", sums, "-sigfile", sig], check=True)
    paths = list(files(output))
    expected = {p.name: (p.stat().st_size, "sha256:" + release_package.sha256(p))
                for p in [*paths, sums, sig]}
    if sums.read_text() != "".join(f"{expected[p.name][1][7:]}  {p.name}\n" for p in paths):
        raise ValueError("Signed checksum list does not cover all release assets")
    current = releases()
    if any(t >= tag and not r["draft"] for t, r in current.items()):
        print("Release already published.")
        return
    for ref in api("git/matching-refs/tags/" + tag):
        if ref["ref"] == "refs/tags/" + tag and ref["object"]["sha"] != sha:
            raise ValueError("Monthly tag already points to another revision")
    title = f"Diamond {tag.removeprefix('diamond-')}"
    notes = (f"Firmware through {tag[8:12]}-{tag[-2:]}-25 UTC at {sha}.\n\n"
             "Choose the tools ZIP for your host. For J36 USB or Wi-Fi preview and TV output, "
             "download the Diamond Stream ZIP for your computer. Extract the apps ZIP and any "
             "board ZIP into the same package directory. Apps can also be flashed separately. "
             "Select an app in Diamond to download it with any required runtime updates. "
             "Use the apps image for a full replacement.\n\n"
             "ARM64 Pixi builds are experimental. Check partition capacity before installing apps.")
    draft = current.get(tag)
    if not draft:
        draft = api("releases", method="POST", body=dict(tag_name=tag, target_commitish=sha,
                    draft=True, name=title, body=notes))
    if not draft["draft"] or draft["target_commitish"] != sha or draft["name"] != title:
        raise ValueError("Conflicting release draft")
    # Reuse only our own draft on retries. Never replace a published asset.
    subprocess.run(["gh", "release", "upload", tag, "--repo", REPO, "--clobber",
                    *paths, sums, sig], check=True)
    endpoint = f"releases/{draft['id']}"
    assets = api(endpoint + "/assets?per_page=100", pages=True)
    received = {a["name"]: (a["size"], a["digest"]) for a in assets if a["state"] == "uploaded"}
    if received != expected or len(assets) != len(expected):
        raise ValueError("Uploaded asset set or SHA-256 digest mismatch. Release remains a draft.")
    api(endpoint, method="PATCH", body={"draft": False, "make_latest": "true"})
    print(f"Published {tag} for {sha}.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("plan")
    bundles = actions.add_parser("package")
    bundles.add_argument("artifacts", type=Path)
    bundles.add_argument("output", type=Path)
    actions.add_parser("publish").add_argument("output", type=Path)
    args = parser.parse_args()
    if args.action == "package":
        package(args.artifacts, args.output)
        return
    if (os.environ.get("GITHUB_EVENT_NAME") != "schedule" or
            os.environ.get("GITHUB_REPOSITORY", "").lower() != REPO.lower()):
        parser.error("Monthly releases must run from the scheduled Diamond workflow")
    if args.action == "plan":
        plan()
    else:
        publish(args.output, os.environ["MONTHLY_TAG"], os.environ["MONTHLY_SHA"])


if __name__ == "__main__":
    main()
