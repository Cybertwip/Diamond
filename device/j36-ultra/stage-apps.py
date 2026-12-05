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
for name in ("lib", "usr/bin", "bin", "opt", "share", "volumes", "tmp", "dev", "proc", "etc", "licenses"):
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

queue = []
for name in ("ffplay", "Xvfb", "xkbcomp"):
    queue.append(copy(sysroot / "usr/bin" / name, output / "usr/bin" / name))
queue.append(copy(sysroot / "usr/bin/dash", output / "bin/sh"))

shutil.copytree(browser, output / "opt/palemoon", dirs_exist_ok=True)
shutil.copytree(pathlib.Path(__file__).parent / "browser-profile", output / "opt/palemoon/mixos-profile")
chrome = output / "opt/palemoon/browser"
resources = chrome / "mixos-keyboard"
shutil.copytree(pathlib.Path(__file__).parent / "browser-keyboard", resources, dirs_exist_ok=True)
# Pale Moon's legacy directory reader can fail on the packaged filesystem.
# Use its indexed chrome loader for the bundled search engines.
search = resources / "searchplugins"
(chrome / "searchplugins").rename(search)
(search / "list.txt").write_text(
    "".join(f"{engine.stem}\n" for engine in sorted(search.glob("*.xml"))), encoding="utf-8")

# Register the chrome resources and editable-field focus overlay.
with (chrome / "chrome.manifest").open("a") as manifest:
    manifest.write("\ncontent mixoskeyboard mixos-keyboard/\n"
                   "overlay chrome://browser/content/browser.xul chrome://mixoskeyboard/content/overlay.xul\n")

bundled = set()
for file in (output / "opt/palemoon").rglob("*"):
    if file.is_file():
        with file.open("rb") as stream:
            if stream.read(4) == b"\x7fELF":
                bundled.add(file.name)
                queue.append(file)

# Runtime-discovered libraries are not all listed in DT_NEEDED.
names = {"ld-linux-armhf.so.3", "libnss_files.so.2", "libnss_dns.so.2",
         "libmpg123.so.0", "libSDL2-2.0.so.0", "libfreetype.so.6",
         "libX11.so.6", "libXtst.so.6", "libXcursor.so.1", "libasound.so.2",
         "libgtk-x11-2.0.so.0", "libdbus-glib-1.so.2", "libXt.so.6"}
# Linux PowerGame uses GLX on Xvfb. Mesa opens the software DRI driver at
# runtime, so DT_NEEDED alone cannot discover it.
queue.append(copy(sysroot / "usr/lib" / arch / "dri/swrast_dri.so", lib / "dri/swrast_dri.so"))
names.update(("libGLU.so.1", "libOpenGL.so.0", "libGLX.so.0", "libGLX_mesa.so.0",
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
        if (output / "opt/palemoon") in path.parents:
            dependencies -= bundled
        names.update(dependencies)
    if not names:
        break
    name = names.pop()
    if name in done:
        continue
    candidates = [sysroot / folder / arch / name for folder in ("usr/lib", "lib")]
    if extra:
        candidates.append(extra / "usr/lib" / arch / name)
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
for name in ("usr/share/X11", "usr/share/fonts/truetype/dejavu", "usr/share/fonts/X11", "usr/share/fontconfig",
             "etc/fonts", "usr/share/alsa", "usr/share/mime", "usr/share/icons/hicolor",
             "usr/share/glib-2.0/schemas", "usr/share/ca-certificates", "etc/ssl/certs",
             "usr/share/X11/locale", "usr/share/themes"):
    source = sysroot / name
    if source.is_dir():
        # Keep symlinks to distribution paths intact inside the isolated root.
        shutil.copytree(source, output / name, symlinks=True, dirs_exist_ok=True)
for name in ("etc/ld.so.conf", "etc/nsswitch.conf"):
    source = sysroot / name
    if source.exists():
        shutil.copy2(source, output / name)
(output / "var/lib").mkdir(parents=True, exist_ok=True)
(output / "var/lib/xkb").symlink_to("/tmp")
(output / "etc/resolv.conf").symlink_to("/tmp/resolv.conf")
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
