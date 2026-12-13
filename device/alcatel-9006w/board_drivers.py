# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Compile the Pixi hardware helpers and stage only verified boot firmware."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from application_runtime import (HERE, TRIPLET, apt_download, debian_cache, extract_packages,
                                 prepare_sdk, require_arm_elf, run, sha256)

GPU_FIRMWARE_FILES = ("a300_pfp.fw", "a300_pm4.fw")


def compile_usb_debug(sdk: Path, root: Path, cross_compile: str, *, arm64=False):
    """Compile the same Diamond USB Debug bridge against authenticated Debian ARMhf libsodium."""
    sources = HERE.parent / "j36-ultra/tools"
    output = root / "usr/bin/diamond-usb-debug"
    library = sdk / "usr/lib" / TRIPLET / "libsodium.a"
    if not library.is_file():
        raise RuntimeError("Authenticated Debian ARMhf libsodium archive is missing")
    run(["python3", sources.parent / "update-key-header.py", root / "update-key.h"])
    run([cross_compile + "gcc", "-I", root, "-DDIAMOND_CTW_BOOT", "-Os", "-Wall", "-Wextra", "-Werror", "-static",
         "-ffunction-sections", "-fdata-sections", "-Wl,--gc-sections",
         "-mcpu=cortex-a53", "-mfpu=neon-vfpv4", "-mfloat-abi=hard", "-DDIAMOND_DEBUG_PIXI7",
         *(["-DDIAMOND_BOX64"] if arm64 else []), sources / "usb-debug.c", library, "-o", output])
    (root / "update-key.h").unlink()
    run([cross_compile + "strip", "--strip-unneeded", output])
    require_arm_elf(output, static=True)
    notices = root / "opt/diamond/licenses/libsodium"
    notices.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(sdk / "usr/share/doc/libsodium-dev/copyright", notices / "copyright")
    return output


def compile_gpu_renderer(sdk: Path, destination: Path, cross_compile: str):
    """Build only the board's small GLES/KMS worker; Rust stays static."""
    destination.mkdir(parents=True, exist_ok=True)
    output = destination / "diamond-gpu-render"
    run([cross_compile + "gcc", "--sysroot=" + str(sdk), "-O2", "-std=c11",
         "-Wall", "-Wextra", "-Werror", "-fstack-protector-strong", "-D_FORTIFY_SOURCE=2",
         "-mcpu=cortex-a53", "-mfpu=neon-vfpv4", "-mfloat-abi=hard",
         "-I" + str(sdk / "usr/include/libdrm"), HERE / "runtime/gpu-render.c",
         "-L" + str(sdk / "usr/lib" / TRIPLET),
         "-Wl,-rpath-link," + str(sdk / "usr/lib" / TRIPLET),
         "-lEGL", "-lGLESv2", "-lgbm", "-ldrm", "-o", output])
    run([cross_compile + "strip", "--strip-unneeded", output])
    require_arm_elf(output)
    return output


def prepare_gpu_firmware(root: Path, work: Path, *, include_wcnss=False):
    """Install the two upstream A300 CP files and optionally one WCNSS image.

    Never import a modem or another board's calibration/NV. The WCNSS image
    is separately recorded and is selected only by the 9006W boot profile.

    Resolution and archive hashes come from the authenticated Debian index.
    The large firmware package is not copied into the application image.
    """
    archives, records = apt_download(work / "apt-gpu-firmware", ("firmware-qcom-soc",),
                                    components=("main", "non-free-firmware"))
    # Keep just the selected firmware, license and receipts, never the full
    # extracted Qualcomm archive or files from a different board.
    def populate(root, source):
        extract_packages(archives, source)
        output = root / "usr/lib/firmware/qcom"
        output.mkdir(parents=True, exist_ok=True)
        files = {}
        for name in GPU_FIRMWARE_FILES:
            candidates = [source / prefix / "qcom" / name for prefix in ("usr/lib/firmware", "lib/firmware")]
            matching = [p for p in candidates if p.is_file()]
            if not matching or not 4 <= matching[0].stat().st_size <= 1024 * 1024:
                raise RuntimeError("Authenticated A300 GPU firmware is missing or invalid: " + name)
            if any(sha256(p) != sha256(matching[0]) for p in matching[1:]):
                raise RuntimeError("Conflicting A300 GPU firmware package paths")
            shutil.copyfile(matching[0], output / name)
            files[name] = {"sha256": sha256(output / name), "bytes": (output / name).stat().st_size}
        licenses = root / "opt/diamond/licenses/gpu-firmware"
        licenses.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / "usr/share/doc/firmware-qcom-soc/copyright", licenses / "copyright")
        if include_wcnss:
            # The kernel uses this redistributable monolithic image on APQ8016;
            # Linux also documents its compatibility with MSM8916. Do not
            # install the SBC's separate NV file, or its modem firmware.
            relative = Path("qcom/apq8016/wcnss.mbn")
            candidates = [source / prefix / relative for prefix in ("usr/lib/firmware", "lib/firmware")]
            matching = [p for p in candidates if p.is_file() and not p.is_symlink()]
            if not matching or not 64 <= matching[0].stat().st_size <= 8 * 1024 * 1024:
                raise RuntimeError("Authenticated APQ8016 WCNSS firmware is missing or invalid")
            with matching[0].open("rb") as stream:
                if stream.read(6) != b"\x7fELF\x01\x01":
                    raise RuntimeError("APQ8016 WCNSS firmware is not an ELF32 little-endian image")
            digest = sha256(matching[0])
            if any(sha256(p) != digest for p in matching[1:]):
                raise RuntimeError("Conflicting APQ8016 WCNSS firmware package paths")
            target = root / "usr/lib/firmware" / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(matching[0], target)
            target.chmod(0o644)
            (root / "opt/diamond/wcnss-firmware.sha256").write_text(digest + "\n", encoding="ascii")
            wifi_report = {"file": relative.as_posix(), "sha256": digest,
                           "bytes": target.stat().st_size, "authenticated_packages": records,
                           "policy": "optional upstream WCNSS diagnostic; same-device OEM NV; hardware PAS authentication required"}
            (root / "opt/diamond/wcnss-firmware.json").write_text(json.dumps(wifi_report, indent=2) + "\n")
        report = {"files": files, "authenticated_packages": records,
                  "purpose": "Adreno 3xx command processor; no modem or per-device NV substitution; WCNSS has its own optional receipt"}
        (root / "opt/diamond/gpu-firmware.json").write_text(json.dumps(report, indent=2) + "\n")
    debian_cache.stage_payload(work / "gpu-firmware", [1, records, GPU_FIRMWARE_FILES, include_wcnss],
                                populate, root, replace=True)
    return json.loads((root / "opt/diamond/gpu-firmware.json").read_text())


def validated_wcnss_image(root: Path):
    """Distinguish the one authenticated DSP image from userspace executables."""
    image = root / "usr/lib/firmware/qcom/apq8016/wcnss.mbn"
    receipt = root / "opt/diamond/wcnss-firmware.sha256"
    if not os.path.lexists(image) and not os.path.lexists(receipt):
        return None
    if (not image.is_file() or image.is_symlink() or image.stat().st_mode & 0o111
            or not receipt.is_file() or receipt.is_symlink()
            or not 64 <= image.stat().st_size <= 8 * 1024 * 1024):
        raise RuntimeError("Invalid packaged WCNSS image or receipt")
    digest = receipt.read_text(encoding="ascii").strip()
    with image.open("rb") as stream:
        header = stream.read(6)
    if (header != b"\x7fELF\x01\x01" or not re.fullmatch(r"[0-9a-f]{64}", digest)
            or sha256(image) != digest):
        raise RuntimeError("Packaged WCNSS firmware integrity check failed")
    return image


def build(root, work, cross_compile, arm64):
    sdk = prepare_sdk(work)
    binaries = root / "usr/bin"
    binaries.mkdir(parents=True)
    compile_gpu_renderer(sdk, binaries, cross_compile)
    compile_usb_debug(sdk, root, cross_compile, arm64=arm64)
    prepare_gpu_firmware(root, work, include_wcnss=True)
    if validated_wcnss_image(root) is None:
        raise ValueError("Missing Pixi WCNSS firmware")
    archives, records = apt_download(work / "apt-regdb", ("wireless-regdb",))
    with tempfile.TemporaryDirectory(prefix="regdb-", dir=work) as temporary:
        source = Path(temporary)
        extract_packages(archives, source)
        for name in ("regulatory.db-upstream", "regulatory.db.p7s-upstream"):
            src = source / "usr/lib/firmware" / name
            if src.is_symlink() or not src.is_file() or not 4 <= src.stat().st_size <= 1 << 20:
                raise ValueError("Invalid signed regulatory database file " + name)
            shutil.copyfile(src, root / "usr/lib/firmware" / name)
        notices = root / "opt/diamond/licenses/wireless-regdb"
        notices.mkdir(parents=True)
        shutil.copyfile(source / "usr/share/doc/wireless-regdb/copyright", notices / "copyright")
        (notices / "packages.json").write_text(json.dumps(records, indent=2) + "\n")
    # The Qualcomm UDC uses the same GIP/HID encoder as the J36. Build
    # statically so the USB supervisor can run it outside the apps chroot.
    pad = root / "usr/bin/diamond-gamepad-usb"
    run([cross_compile + "gcc", "-Os", "-Wall", "-Wextra", "-static", "-pthread",
         "-mcpu=cortex-a53", "-mfpu=neon-vfpv4", "-mfloat-abi=hard",
         '-DFFS_PARENT="/run/diamond-usb"', HERE.parent / "j36-ultra/tools/gamepad-usb.c", "-o", pad])
    run([cross_compile + "strip", "--strip-unneeded", pad])
    require_arm_elf(pad, static=True)
    # A tiny compressed, preformatted PUBLIC transfer image. Never format
    # an SD card, userdata partition, or an existing user's transfer image.
    template = root / "usr/share/diamond/usb-share.img.gz"
    template.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="usb-share-", dir=work) as usb_tmp:
        image = Path(usb_tmp) / "share.img"
        with image.open("wb") as file:
            file.truncate(128 * 1024 * 1024)
        run(["mkfs.fat", "-F", "32", "-n", "DIAMOND", image])
        run(["mmd", "-i", image, "::/books", "::/android", "::/windows"])
        with template.open("wb") as file:
            subprocess.run(["gzip", "-n", "-c", image], stdout=file, check=True)
