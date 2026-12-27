# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""One live Virtua collection. Only the supervisor enters a guest runtime."""
from functools import partial
from pathlib import Path
import re
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
import sys

from . import diamond
from .apkinfo import read_manifest
from .diamond_icons import VIRTUA_ICON_BYTES, android_icon, player_icon, windows_icon
from .diamond_library import RemovedPrograms
from .diamond_tiles import Tile
from .errors import ApkError

FLAG = "DIAMOND_UNIFIED_LAUNCHER"
DEPLOYMENTS = Path("/volumes/Virtua")


def _runtime(name):
    # These executables double as the platform-specific validators. Never
    # import code from a user-writable inbox or the current working directory.
    key = f"apk_starter._{name}"
    if key not in sys.modules:
        loader = SourceFileLoader(key, f"/opt/diamond-apk/bin/diamond-{name}")
        module = module_from_spec(spec_from_loader(key, loader))
        sys.modules[key] = module
        try:
            loader.exec_module(module)
        except Exception:
            del sys.modules[key]
            raise
    return sys.modules[key]


def installers(env, watch):
    for parts in diamond.catalog(env, watch):
        base = parts[0]
        package = version = None
        label = base.stem
        for part in parts:
            if part.suffix.lower() != ".apk":
                continue
            try:
                info = read_manifest(part)
            except (OSError, ApkError):
                continue
            if not info.split:
                package, version = info.package, info.version_code
                base = part
                label = info.label if isinstance(info.label, str) and info.label else part.stem
                break
        yield package, version, label, base, parts, tuple(watch.stamp(p) for p in parts)


class Library:
    def __init__(self, window):
        self.window = window
        self.unified = window.env.get(FLAG) == "1"
        self.externals = []
        self.packages = []
        self.notice = ""
        self.hidden = []
        if self.unified:
            self.linux = _runtime("virtua")
            self.windows = _runtime("box86")
            self.hidden = [RemovedPrograms(self.linux.CARD / "config/virtua-removed.json"),
                           RemovedPrograms(self.windows.WINDOWS_CARD / "removed.json")]

    def restore(self):
        for removed in self.hidden:
            removed.restore_all()
        self.window.collection.reload()

    def scan(self, watch):
        # Scan on the existing discovery worker. A damaged program or
        # unavailable profile should not suppress the other platforms.
        watch(self.window.paths.apps_dir())
        external, packages, errors = [], [], []
        if self.unified:
            for scan in (self.deployments, self.windows_tiles, self.linux_tiles):
                try:
                    external.extend(scan(watch))
                except (OSError, ValueError, RuntimeError) as exc:
                    errors.append(str(exc))
        try:
            packages.extend(installers(self.window.env, watch))
        except (OSError, ValueError, RuntimeError) as exc:
            errors.append(str(exc))
        return external, packages, " · ".join(errors)

    def loaded(self, result, notice):
        if result is not None:
            self.externals, self.packages, self.notice = result
        if notice:
            self.notice = notice
        self.window.refresh()

    def deployments(self, watch):
        watch(DEPLOYMENTS)
        if not DEPLOYMENTS.is_dir() or DEPLOYMENTS.is_symlink():
            return
        panel = self.window.collection
        for app in sorted(DEPLOYMENTS.iterdir()):
            marker = app / ".mixdbg-entry"
            if (not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,63}", app.name)
                    or not self.linux.regular(marker, 1024)):
                continue
            stamp = watch.stamp(marker)
            if not stamp:
                continue
            icon = app / "icon.png"
            image = icon if self.linux.regular(icon, VIRTUA_ICON_BYTES) else None
            uninstall = None
            if panel.button_watch is not None:
                remove = partial(panel.uninstall_package, app.name, stamp[1], native=True)
                uninstall = partial(panel.confirm_removal, str(app), "Remove this app and its companion files.", remove)
            title = self.linux.package_title(app, watch, deployed=True) or app.name
            yield Tile(title, "Linux", str(app), partial(panel.request, app), icon=image,
                       blank=True, revision=(stamp, watch.stamp(icon)), uninstall=uninstall)

    def linux_tiles(self, watch):
        panel = self.window.collection
        self.linux.prepare_profile()
        for app in self.linux.catalog(watch):
            if self.hidden[0].contains(app.program):
                continue
            yield Tile(app.label, "Linux", app.key, partial(panel.request, app.program),
                       icon=app.icon, blank=True, revision=app.revision,
                       load_icon=None if app.icon else partial(player_icon, app.program),
                       uninstall=partial(self.linux.uninstall, app.program, panel, self.hidden[0]))

    def windows_tiles(self, watch):
        panel = self.window.collection
        for program, title in self.windows.windows_catalog(watch):
            if self.hidden[1].contains(program):
                continue
            name, _, kind = title.partition("   ·   ")
            launch = partial(panel.request, program)
            installer = program.suffix.lower() == ".msi"
            if installer:
                launch = partial(self.window.confirm_install, program.name, launch)
            revision = tuple(watch.stamp(p) for p in (program, program.with_suffix(".ico"), program.with_suffix(".png"),
                                                program.with_name("icon.ico"), program.with_name("icon.png")))
            subtitle = "Install MSI" if installer else "Windows"
            if kind == "Shortcut":
                subtitle = "↗ " + program.name
            elif kind == "Extracted":
                subtitle = program.name
            elif kind == "USB package":
                subtitle = "Windows · USB"
            yield Tile(name, subtitle, str(program), launch,
                       load_icon=partial(windows_icon, program), revision=revision,
                       uninstall=partial(self.windows.uninstall, program, panel, self.hidden[1], panel.request),
                       platform="installer" if installer else "windows")

    def tiles(self):
        yield from self.externals
        for package, version, label, base, parts, revision in self.packages:
            current = self.window.rows.get(package)
            if (current and not current.offloaded and version is not None
                    and isinstance(current.version_code, int) and current.version_code >= version):
                continue
            install = partial(self.window.install, parts)
            yield Tile(label, "Install APK", str(base),
                       None if self.window.pending else partial(self.window.confirm_install, label, install),
                       load_icon=partial(android_icon, parts), platform="android", revision=revision)
