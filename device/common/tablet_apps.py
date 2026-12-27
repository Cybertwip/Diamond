# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""One verified userspace filesystem per tablet ABI, independent of board and kernel."""
from __future__ import annotations

import argparse
import contextlib
import json
import os
from pathlib import Path
import platform
import re
import runpy
import shutil
import sys
import tempfile
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
TABLET = HERE.parent / "alcatel-9006w"
J36 = HERE.parent / "j36-ultra"
sys.path.append(str(TABLET))
import application_runtime as runtime
import apps_verity
import ctw_components
import update_package
from build_cache import digest_file, fingerprint_tree, identity, lock, write_marker
from win32_config import win32_setting

IMAGE = "diamond-apps.img"
SUPERVISOR = "diamond-app-supervisor"
ARCH = {32: "arm", 64: "arm64"}
LICENSES = (J36 / "assets/ui/LICENSE_DEJAVU", J36 / "assets/ui/LICENSE_UNIFONT")


def source_key(bits, compiler, box_compiler):
    """Exclude device profiles, drivers, captured inputs, UI and kernel sources."""
    android = runpy.run_path(str(HERE / "build-android-runtime.py"))
    # J36 invokes this script via ../common. Hash the same repository path as make apps.
    files = [Path(__file__).resolve(), TABLET / "application_runtime.py", TABLET / "apps_verity.py",
             TABLET / "runtime/app-input.c", TABLET / "runtime/app-supervisor.c", TABLET / "runtime/j13-sd.h",
             TABLET / "openxcloud-device-code.patch", J36 / "build-apps-image.py",
             J36 / "build-app-gl.sh", J36 / "virtualgl-lima.patch", J36 / "tools/app-gl-device.c", HERE / "apt-cache.sh",
             J36 / "openxcloud-gl.patch", J36 / "openxcloud-handheld.patch", *LICENSES]
    files.extend(HERE / name for name in (
        "ctw_components.py", "ctw_contents.py", "split_ctw.py",
        "android-sd.h", "share-inbox.h", "app-startup.h", "camera-device.h", "neogeo.h", "books.h", "debug-apk.h", "debug-guest-mount.h",
        "debug-windows.h", "x11-window.h", "app-keyboard.h", "launcher-restrictions.h", "xbox-credentials.h", "win32_config.py", "openxcloud-profile.sh",
        "openxcloud-session-lifecycle.patch", "android-runtime-packages.txt", "stage-wine32.py",
        "diamond-camera.py", "debian_cache.py", "box_runtime.py", "prepare-sevenzip.py",
        "box86-launcher.py", "virtua-launcher.py", "windows-launch.c"))
    files.extend(J36 / "tools" / name for name in (
        "debug-app.h", "debug-windows-view.h", "wine32-runtime.h",
        "music-player.c", "video-player.c", "media-controls.h", "media-audio.h",
        "audio-output.h", "video-scale.h", "video-scanout.h"))
    def include(path):
        return not {".git", "__pycache__", ".pytest_cache", "target"}.intersection(path.parts)
    return identity({
        "architecture": ARCH[bits], "compiler": compiler, "box_compiler": box_compiler,
        # The Mac worker supplies the executable separately from the Go
        # sources. Include the exact binary the runtime will actually ship.
        "ota_client": digest_file(Path(ota)) if (ota := os.environ.get("DIAMOND_OTA_CLIENT")) else None,
        "windows": win32_setting(), "xcloud_fast": runtime.openxcloud_fast_dev(),
        "refresh": runtime.debian_cache.refresh_label(), "android": android["source_id"](),
        "files": {p.relative_to(ROOT).as_posix(): digest_file(p) for p in files},
        "trees": {p.relative_to(ROOT).as_posix(): fingerprint_tree(p, include) for p in (
            HERE / "ota-client", HERE / "windows-gles", TABLET / "applications", TABLET / "keys", ROOT / "apps/openxcloud", ROOT / "apps/neogeo", ROOT / "apps/books", ROOT / "apps/vault",
            ROOT / "apps" / runtime.box_runtime.TARGETS[bits].name)},
    })


@contextlib.contextmanager
def image_tree(source):
    # mke2fs requires an ordinary single-link tree. Rename within one
    # filesystem to avoid staging a second multi-gigabyte copy.
    with tempfile.TemporaryDirectory(prefix="apps-tree-", dir=source.parent) as tmp:
        tree = Path(tmp)
        dest = tree / "opt/diamond/runtime"
        dest.parent.mkdir(parents=True)
        source.rename(dest)
        try:
            yield tree
        finally:
            dest.rename(source)


def seal_runtime(source, report, output, capacity=apps_verity.MAX_BYTES):
    arch = report["kernel_arch"]
    supervisor = Path(report["supervisor"])
    if (arch not in ARCH.values() or supervisor.is_symlink()
            or digest_file(supervisor) != report["supervisor_sha256"]
            or runtime.runtime_inventory(source)[1] != report["runtime_sha256"]):
        raise ValueError("Application runtime differs from its build receipt")
    runtime.require_arm_elf(supervisor, static=True)
    output.mkdir(parents=True, exist_ok=True)
    image = output / IMAGE
    release = identity({"format": "diamond-tablet-v1", "architecture": arch,
                        "runtime": report["runtime_sha256"], "supervisor": report["supervisor_sha256"],
                        "licenses": [digest_file(path) for path in LICENSES]})
    builder = runpy.run_path(str(J36 / "build-apps-image.py"))
    with image_tree(source) as tree:
        etc = tree / "etc"
        prefix = tree / "opt/diamond"
        etc.mkdir()
        (prefix / "bin").mkdir()
        (prefix / "share/licenses").mkdir(parents=True)
        for path in LICENSES:
            shutil.copyfile(path, prefix / "share/licenses" / path.name)
        executable = prefix / "bin" / SUPERVISOR
        shutil.copyfile(supervisor, executable)
        executable.chmod(0o755)
        (etc / "diamond-apps-board").write_text(f"diamond-tablet\n{arch}\n")
        (etc / "diamond-apps-release").write_text(release + "\n")
        (etc / "diamond-apps.links").write_text("".join(
            f"{p.relative_to(tree).as_posix()}\t{os.readlink(p)}\n"
            for p in sorted((prefix / "runtime").rglob("*")) if p.is_symlink()))
        apps_verity.validate_tree_policy(tree)
        (tree / ctw_components.INVENTORY).write_bytes(
            ctw_components.tree_inventory(tree, 64 if arch == "arm64" else 32))
        manifest = etc / "diamond-apps.sha256"
        manifest.write_text("".join(
            f"{digest_file(p)}  {p.relative_to(tree).as_posix()}\n"
            for p in sorted(tree.rglob("*")) if not p.is_symlink() and p.is_file()))
        manifest_hash = digest_file(manifest)
        receipt = builder["build"](tree, image, mode="compact", board="diamond-tablet",
                                   partition_bytes=apps_verity.data_capacity(capacity))
    version = update_package.stamp_apps(image, 64 if arch == "arm64" else 32)
    fields = apps_verity.seal(image, capacity)
    apps_verity.verify_standard(image, {**fields, "num_sectors": str(capacity // 512)})
    total = image.stat().st_size
    end = apps_verity.tree_end_bytes(int(fields["verity_data_blocks"]))
    sizes = dict(image_bytes=total, verity_hash_tree_bytes=end - receipt["filesystem"]["filesystem_bytes"],
                 flash_alignment_padding_bytes=total - end)
    receipt["size_breakdown"].update(sizes)
    receipt.update(sizes, ctw_version=version, architecture=arch, release_id=release, manifest_sha256=manifest_hash,
                   runtime_sha256=report["runtime_sha256"], executables={SUPERVISOR: report["supervisor_sha256"]},
                   image_sha256=digest_file(image), partition_capacity_bytes=capacity,
                   bytes_saved_against_full_slot=capacity-total, layout_policy="content-sized-dm-verity-v1",
                   verity=fields, verity_full_verification="passed", veritysetup_verification="passed")
    (output / "apps-image.json").write_text(json.dumps(receipt, indent=2) + "\n")
    return receipt


def cached_bundle(bundle, key, arch, image_name=IMAGE):
    try:
        marker = json.loads((bundle / "verified.json").read_text())
        if marker["key"] != key:
            return None
        for name in ("apps-image.json", "application-runtime.json", SUPERVISOR, IMAGE):
            path = bundle / (image_name if name == IMAGE else name)
            if path.is_symlink() or not path.is_file() or digest_file(path) != marker[name]:
                return None
        receipt = json.loads((bundle / "apps-image.json").read_text())
        report = json.loads((bundle / "application-runtime.json").read_text())
        if (receipt["architecture"] == report["kernel_arch"] == arch
                and receipt["image_sha256"] == marker[IMAGE]
                and receipt["runtime_sha256"] == report["runtime_sha256"]
                and receipt["executables"][SUPERVISOR] == report["supervisor_sha256"] == marker[SUPERVISOR]):
            return receipt, report
    except (KeyError, OSError, TypeError, ValueError):
        pass
    return None


def clear_assembly(base):
    """Called under the ABI build lock, including after an interrupted worker."""
    scratch = base / ".apps-assembly"
    if scratch.is_symlink():
        raise ValueError(f"Unexpected symlink at {scratch}")
    if scratch.exists():
        # A worker can be interrupted between the two cache renames.
        previous = scratch / "previous"
        current = base / "current"
        if previous.exists() and not current.exists():
            previous.rename(current)
        shutil.rmtree(scratch)
    return scratch


def build(output, cache, *, bits, jobs, compiler="arm-linux-gnueabihf-", box_compiler=None,
          supervisor_output=None, export_bundle=False):
    """Serialize competing boards, then export the same sealed bytes to each package."""
    arch = ARCH[bits]
    box_compiler = box_compiler or (runtime.box_runtime.TARGETS[bits].compiler if bits == 64 else compiler + "gcc")
    cache = cache.resolve()
    os.environ["DIAMOND_SHARED_BUILD_CACHE"] = str(cache)
    base = cache / "tablet-apps" / arch
    output.mkdir(parents=True, exist_ok=True)
    key = source_key(bits, compiler, box_compiler)
    with lock(base / "build.lock"):
        scratch = clear_assembly(base)
        prebuilt = os.environ.get("DIAMOND_PREBUILT_APPS")
        bundle = Path(prebuilt) if prebuilt else base / "current"
        image_name = "apps.img" if prebuilt else IMAGE
        saved = cached_bundle(bundle, key, arch, image_name)
        if prebuilt and not saved:
            raise ValueError(f"Imported {arch} apps do not match these sources, settings or checksums")
        if saved:
            receipt, report = saved
            print(f"Reusing verified {arch} tablet apps image {receipt['image_sha256']}", flush=True)
        else:
            # Keep unpacking, image_tree and mke2fs scratch together. The SDK,
            # compiler caches and last verified bundle stay outside this tree.
            scratch.mkdir(mode=0o700)
            try:
                source, report = runtime.build_application_runtime(
                    base, architecture=bits, cross_compile=compiler, box_compiler=box_compiler,
                    jobs=jobs, scratch=scratch)
                new = scratch / "bundle"
                receipt = seal_runtime(source, report, new)
                shutil.copyfile(report["supervisor"], new / SUPERVISOR)
                report = {k: v for k, v in report.items() if k != "supervisor"}
                (new / "application-runtime.json").write_text(json.dumps(report, indent=2) + "\n")
                hashes = {name: digest_file(new / name) for name in
                          ("apps-image.json", "application-runtime.json", SUPERVISOR)}
                if hashes[SUPERVISOR] != report["supervisor_sha256"]:
                    raise ValueError("App supervisor changed while caching image")
                write_marker(new / "verified.json", json.dumps({**hashes, IMAGE: receipt["image_sha256"], "key": key}))
                if bundle.exists():
                    bundle.rename(scratch / "previous")
                new.rename(bundle)
            finally:
                clear_assembly(base)
            print(f"Built verified {arch} tablet apps image {receipt['image_sha256']}", flush=True)
        with tempfile.TemporaryDirectory(prefix=".apps-export-", dir=output) as tmp:
            image = Path(tmp) / IMAGE
            shutil.copyfile(bundle / image_name, image)
            if digest_file(image) != receipt["image_sha256"]:
                raise ValueError("Exported tablet apps image differs from sealed image")
            if export_bundle:
                for name in ("apps-image.json", "application-runtime.json", SUPERVISOR, "verified.json"):
                    shutil.copyfile(bundle / name, Path(tmp) / name)
                    os.replace(Path(tmp) / name, output / name)
                os.replace(image, output / "apps.img")
            else:
                os.replace(image, output / IMAGE)
        # A subsequent build can replace current as soon as we drop the lock.
        # Give any boot assembler its own copy of this exact supervisor.
        if supervisor_output is not None:
            shutil.copyfile(bundle / SUPERVISOR, supervisor_output)
            supervisor_output.chmod(0o755)
        return receipt, report, supervisor_output


def publish_apps(bundle, destination, arch):
    """Publish just apps.img without disturbing board releases in this directory."""
    import release_package
    receipt = json.loads((bundle / "apps-image.json").read_text())
    image = bundle / "apps.img"
    if (receipt["board"] != "diamond-tablet" or receipt["architecture"] != arch
            or image.is_symlink() or not image.is_file() or receipt["image_bytes"] != image.stat().st_size
            or receipt["image_sha256"] != digest_file(image)):
        raise ValueError("Export did not match the requested apps architecture or digest")
    with lock(release_package.apps_lock_path(destination)):
        release_package.publish_shared_image(image, destination, receipt["image_sha256"])
        if "ctw_version" in receipt and update_package.signing_enabled():
            update_package.sign_apps(destination, 64 if arch == "arm64" else 32)
    print(f"Published {arch} apps: {destination} ({receipt['image_sha256']})", flush=True)


def main():
    import build as pipeline
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--architecture", type=int, choices=ARCH, required=True)
    parser.add_argument("--jobs", type=int, default=pipeline.default_jobs("apps"))
    parser.add_argument("--output", type=Path, help="Export a verified build bundle for CI or a board worker")
    parser.add_argument("--cache", type=Path)
    parser.add_argument("--worker-export", action="store_true")
    args = parser.parse_args()
    if not 1 <= args.jobs <= pipeline.DEFAULT_MAX_JOBS:
        parser.error("invalid job count")
    arch = ARCH[args.architecture]
    work = ROOT / "build/stage/diamond"
    stage = work / "apps" / arch
    cache = args.cache or work / "shared-build-cache" / arch
    if args.output is None or platform.system() == "Darwin":
        stage.mkdir(parents=True, exist_ok=True)
    export = (contextlib.nullcontext(args.output) if args.output else
              tempfile.TemporaryDirectory(prefix="export-", dir=stage))
    with export as tmp:
        output = Path(tmp)
        if platform.system() == "Darwin":
            vm = pipeline.selected_environment("apps", "VM", "diamond")
            if not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9-]{0,62}", vm):
                parser.error("invalid Multipass instance name")
            request = SimpleNamespace(target="apps", architecture=args.architecture, stage=stage,
                                      work_root=work, kernel_work=None, vm=vm, jobs=args.jobs)
            pipeline.mac_build(request, output)
        elif platform.system() == "Linux":
            pipeline.ensure_veritysetup()
            jobs = min(args.jobs, os.cpu_count() or 1)
            receipt, report, _ = build(output, cache, bits=args.architecture, jobs=jobs,
                                       export_bundle=not args.worker_export)
            if args.worker_export:
                # A fresh J36 runner only needs the SDK to link the boot helpers.
                runtime.prepare_sdk(cache / "tablet-apps" / arch / "app-runtime")
                for name, value in (("apps-image.json", receipt), ("application-runtime.json", report)):
                    (output / name).write_text(json.dumps(value, sort_keys=True, indent=2) + "\n")
            else:
                pipeline.write_checksums(output)
        else:
            parser.error("build the apps filesystem on Linux or macOS with Multipass")
        if not args.output:
            publish_apps(output, ROOT / "build/package" / arch / "apps.img", arch)


if __name__ == "__main__":
    main()
