#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Package the ARM applications and their private userspace runtime."""
import os
import pathlib
import re
import shutil
import subprocess
import sys

sysroot, browser, output = map(lambda p: pathlib.Path(p).resolve(), sys.argv[1:4])
extra = pathlib.Path(sys.argv[4]).resolve() if len(sys.argv) > 4 else None
arch = "arm-linux-gnueabihf"
lib = output / "lib" / arch
packages = set()
for name in ("lib", "usr/bin", "bin", "opt", "share", "volumes", "tmp", "dev", "proc", "sys", "etc", "licenses"):
    (output / name).mkdir(parents=True, exist_ok=True)
lib.mkdir(exist_ok=True)
(output / "downloads").symlink_to("volumes/downloads")

def notice(path):
    if extra and path.is_relative_to(extra):
        return
    for candidate in (path, path.resolve()):
        relative = "/" + str(candidate.relative_to(sysroot))
        for variant in (relative, relative.removeprefix("/usr") if relative.startswith("/usr/") else "/usr" + relative):
            result = subprocess.run(["dpkg-query", "--admindir=" + str(sysroot / "var/lib/dpkg"), "-S", variant],
                                    capture_output=True, text=True)
            if result.returncode == 0:
                packages.update(line.split(": ", 1)[0].split(":", 1)[0] for line in result.stdout.splitlines() if ": " in line)
                return

def resolve_library(path):
    # Debian alternatives use absolute links rooted inside the ARM chroot.
    for _ in range(16):
        if not path.is_symlink():
            return path if path.is_file() else None
        target = pathlib.Path(os.readlink(path))
        path = sysroot / target.relative_to("/") if target.is_absolute() else pathlib.Path(os.path.normpath(path.parent / target))
    return None

def copy(source, destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    notice(source)
    shutil.copy2(source.resolve(), destination)
    return destination

queue = [copy(extra / "usr/bin/openxcloud", output / "usr/bin/openxcloud")]
queue.append(copy(sysroot / "usr/sbin/mke2fs", output / "usr/sbin/mke2fs"))
copy(sysroot / "etc/mke2fs.conf", output / "etc/mke2fs.conf")
for name in ("ffplay", "ffmpeg", "Xvfb", "xkbcomp"):
    queue.append(copy(sysroot / "usr/bin" / name, output / "usr/bin" / name))
queue.append(copy(sysroot / "usr/bin/dash", output / "bin/sh"))

firefox = output / "opt/firefox"
# Debian keeps a few browser resources under /usr/share/firefox-esr.
# Materialize the data in this relocatable application directory.
shutil.copytree(browser, firefox, symlinks=True)
for link in sorted(firefox.rglob("*")):
    if link.is_symlink() and ".." in pathlib.Path(os.readlink(link)).parts:
        source = (browser / link.relative_to(firefox)).resolve()
        link.unlink()
        if source.is_dir():
            shutil.copytree(source, link, symlinks=True)
        elif source.is_file():
            shutil.copy2(source, link)
prefs = browser.parents[2] / "etc/firefox-esr"
if prefs.is_dir():
    shutil.copytree(prefs, output / "etc/firefox-esr")
trust = next((p for root in (extra, sysroot) if root for p in
             (root / "usr/lib" / arch).rglob("libnssckbi.so") if p.is_file()), None)
if not trust:
    raise SystemExit("Missing ARM NSS certificate trust module")
copy(trust, firefox / "libnssckbi.so")
board = pathlib.Path(__file__).parent
shutil.copytree(board / "browser-profile", firefox / "mixos-profile")
shutil.copytree(board / "browser-keyboard/firefox", firefox, dirs_exist_ok=True)

bundled = set()
for file in firefox.rglob("*"):
    if file.is_file():
        with file.open("rb") as stream:
            if stream.read(4) == b"\x7fELF":
                bundled.add(file.name)
                queue.append(file)

# Runtime-discovered libraries are not all listed in DT_NEEDED.
names = {"ld-linux-armhf.so.3", "libnss_files.so.2", "libnss_dns.so.2",
         "libpthread.so.0", "librt.so.1", "libdl.so.2",
         "libmpg123.so.0", "libSDL2-2.0.so.0", "libfreetype.so.6",
         "libX11.so.6", "libXtst.so.6", "libXdamage.so.1", "libXcursor.so.1", "libxkbcommon-x11.so.0", "libasound.so.2",
         "libgtk-3.so.0", "libplc4.so", "libnspr4.so", "libdbus-1.so.3", "libXt.so.6"}
# Linux PowerGame uses GLX on Xvfb. Mesa opens the software DRI driver at
# runtime, so DT_NEEDED alone cannot discover it.
queue.append(copy(sysroot / "usr/lib" / arch / "dri/swrast_dri.so", lib / "dri/swrast_dri.so"))
(lib / "dri/lima_dri.so").symlink_to("swrast_dri.so")
queue.append(copy(sysroot / "usr/lib" / arch / "gbm/dri_gbm.so", lib / "gbm/dri_gbm.so"))
icd = next((root / "usr/share/vulkan/icd.d/lvp_icd.json" for root in (extra,sysroot)
            if root and (root / "usr/share/vulkan/icd.d/lvp_icd.json").is_file()), None)
if icd is None:
    raise SystemExit("Missing lavapipe Vulkan driver manifest")
copy(icd, output / "usr/share/vulkan/icd.d/lvp_icd.json")
names.update(("libvulkan.so.1","libvulkan_lvp.so"))
names.update(("libvglfaker.so", "libdlfaker.so", "libGL.so.1", "libGLU.so.1", "libOpenGL.so.0", "libGLX.so.0", "libGLX_mesa.so.0", "libEGL.so.1", "libEGL_mesa.so.0",
              "libXinerama.so.1", "libXxf86vm.so.1", "libXss.so.1", "libXrandr.so.2",
              "libXi.so.6", "libatomic.so.1", "libdecor-0.so.0", "libpulse.so.0", "libsamplerate.so.0",
              "libwayland-client.so.0", "libwayland-cursor.so.0", "libwayland-egl.so.1"))
done = set()
while queue or names:
    while queue:
        path = queue.pop()
        header = subprocess.check_output(["readelf", "-h", str(path)], text=True)
        if not re.search(r"^\s*Machine:\s+ARM\s*$", header, re.M):
            raise SystemExit(f"Expected ARM ELF: {path}")
        dynamic = subprocess.check_output(["readelf", "-d", str(path)], text=True)
        dependencies = set(re.findall(r"\(NEEDED\).*?\[(.*?)\]", dynamic))
        if firefox in path.parents:
            dependencies -= bundled
        names.update(dependencies)
    if not names:
        break
    name = names.pop()
    if name in done:
        continue
    candidates = [sysroot / folder / arch / name for folder in ("usr/lib", "lib")]
    if extra:
        candidates.insert(0, extra / "usr/lib" / arch / name)
    source = next((resolved for p in candidates if (resolved := resolve_library(p)) is not None), None)
    if source is None:
        nested = sorted((sysroot / "usr/lib" / arch).rglob(name))
        source = next((resolved for p in nested if (resolved := resolve_library(p)) is not None), None)
    if source is None:
        raise SystemExit(f"Missing ARM application dependency: {name}")
    queue.append(copy(source, lib / name))
    done.add(name)

(output / "lib/ld-linux-armhf.so.3").symlink_to(arch + "/ld-linux-armhf.so.3")
(output / "usr/lib").symlink_to("../lib")
(lib / "libGLX_indirect.so.0").symlink_to("libGLX_mesa.so.0")
for name in ("usr/share/X11", "usr/share/glvnd/egl_vendor.d", "usr/share/fonts/truetype/dejavu", "usr/share/fonts/X11", "usr/share/fontconfig",
             "etc/fonts", "usr/share/alsa", "usr/share/mime", "usr/share/icons/hicolor",
             "usr/share/glib-2.0/schemas", "usr/share/ca-certificates", "etc/ssl/certs",
             "usr/share/X11/locale", "usr/share/themes"):
    source = sysroot / name
    if source.is_dir():
        # Keep symlinks to distribution paths intact inside the isolated root.
        shutil.copytree(source, output / name, symlinks=True, dirs_exist_ok=True)
# dpkg-deb extraction does not run update-ca-certificates. Rustls needs a
# system trust store even to construct the HTTP client on the sign-in screen.
bundle = output / "etc/ssl/certs/ca-certificates.crt"
if not bundle.is_file() or not bundle.stat().st_size:
    roots = sorted((extra / "usr/share/ca-certificates/mozilla").glob("*.crt")) if extra else []
    if not roots:
        raise SystemExit("Missing distribution CA certificates for the app runtime")
    bundle.parent.mkdir(parents=True, exist_ok=True)
    if bundle.is_symlink():
        bundle.unlink()
    bundle.write_bytes(b"".join(cert.read_bytes().rstrip() + b"\n" for cert in roots))
if (sysroot / "etc/ld.so.conf").exists():
    shutil.copy2(sysroot / "etc/ld.so.conf", output / "etc/ld.so.conf")
(output / "var/lib").mkdir(parents=True, exist_ok=True)
(output / "var/lib/xkb").symlink_to("/tmp")
(output / "etc/resolv.conf").symlink_to("/tmp/resolv.conf")
(output / "etc/nsswitch.conf").write_text("hosts: files dns\n")
(output / "etc/asound.conf").write_text(
    'pcm.!default { type plug slave { pcm { type hw card 0 device 0 } rate 48000 channels 2 format S16_LE } }\n'
    'ctl.!default { type hw card 0 }\n')
(output / "etc/passwd").write_text("root:x:0:0:root:/tmp:/bin/false\nmixos:x:65534:65534:MixOS:/tmp:/bin/false\n")
(output / "etc/group").write_text("root:x:0:\nmixos:x:65534:\n")
(output / "etc/hosts").write_text("127.0.0.1 localhost\n")
if extra:
    for copyright_file in (extra / "usr/share/doc").glob("*/copyright"):
        package = copyright_file.parent.name
        packages.add(package)
        shutil.copy2(copyright_file, output / "licenses" / (package + ".copyright"))
for package in sorted(packages):
    path = sysroot / "usr/share/doc" / package / "copyright"
    if path.is_file():
        shutil.copy2(path, output / "licenses" / (package + ".copyright"))
(output / "licenses/runtime-packages.txt").write_text("\n".join(sorted(packages)) + "\n")
print(f"Packaged {len(done)} ARM application libraries")

# GNU Unifont provides CJK coverage in the isolated browser runtime.
font_root = pathlib.Path(__file__).resolve().parent / "assets/ui"
font_target = output / "usr/share/fonts/opentype/unifont"
font_target.mkdir(parents=True, exist_ok=True)
shutil.copy2(font_root / "unifont.otf", font_target / "unifont.otf")
shutil.copy2(font_root / "LICENSE_UNIFONT", output / "licenses/UNIFONT")

# mke2fs stores directory times to whole seconds. Fontconfig validates those
# times and uses different cache layouts on the 32-bit target and build host.
fonts = output / "usr/share/fonts"
for directory in [fonts, *(p for p in fonts.rglob("*") if p.is_dir() and not p.is_symlink())]:
    # A newly reset handheld may still be at the Unix epoch on first launch.
    os.utime(directory, (0, 0))
cache = output / "var/cache/fontconfig"
cache.mkdir(parents=True, exist_ok=True)
target_lib = sysroot / "usr/lib" / arch
fc_cache = [str(target_lib / "ld-linux-armhf.so.3"), "--library-path", str(target_lib),
            str(sysroot / "usr/bin/fc-cache"), "--sysroot", str(output), "--system-only"]
emulator = shutil.which("qemu-arm-static") or shutil.which("qemu-arm")
subprocess.run(([emulator] if emulator else []) + fc_cache, check=True)
if not any(cache.glob("*.cache-*")):
    raise SystemExit("ARM fontconfig produced no system font cache")
