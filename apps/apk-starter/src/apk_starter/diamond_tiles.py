# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Touch and keyboard app collection shared by Diamond's GTK launchers."""
from dataclasses import dataclass, replace
from functools import lru_cache
from hashlib import blake2s
from pathlib import Path
import os
import stat
import tempfile
import threading
from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("Graphene", "1.0")
from gi.repository import Gdk, GdkPixbuf, GLib, Graphene, Gtk, Pango

from . import diamond_layout
from .diamond_catalog import LauncherInput
from .diamond_library import Watch, read_folder
from .i18n import _


# Consistent colors for each app even when the card or sort order changes.
COLORS = ("#116183", "#633c88", "#0d685f", "#913653", "#294f94", "#994424", "#504290", "#496724")
CSS = """
.diamond-collection { background: #09121e; color: white; }
.diamond-collection .library-content { padding: 12px 16px; }
.diamond-collection label { color: white; text-shadow: none; }
.diamond-collection .platform { font-size: 19px; font-weight: 600; }
.diamond-collection .caption { font-size: 13px; opacity: 0.85; }
.diamond-collection .library-bar {
    background: linear-gradient(105deg, #163a63, #112440 45%, #101a2b);
    border-radius: 7px;
    box-shadow: inset 0 1px rgba(145,216,255,0.23), inset 0 -1px rgba(74,157,255,0.28);
    padding: 0 12px;
    min-height: 40px;
}
.diamond-collection .library-bar .platform { color: #f5fbff; font-size: 20px; }
.diamond-collection .library-bar .caption {
    color: #b9e6ff; opacity: 1; font-weight: 600;
    background: #0a1526; border: 1px solid #294c6a; border-radius: 14px;
    padding: 3px 10px;
}
.diamond-collection button {
    background: transparent; border: 0; border-radius: 0; box-shadow: none;
    transition: none;
    color: white; font-size: 15px; padding: 5px 10px; min-height: 32px;
}
.diamond-collection .dock, .diamond-manager-dock {
    background: #101e30; border: 1px solid #233f59; border-radius: 12px;
    padding: 5px 9px;
}
.diamond-collection .dock label { color: #bfd3eb; font-weight: 500; font-size: 14px; }
.diamond-collection .dock button, .diamond-manager-dock button {
    min-width: 34px; min-height: 34px; border-radius: 9px;
    background: #20344e; color: #ecf6ff; padding: 3px 8px;
}
.diamond-collection .dock button:hover, .diamond-manager-dock button:hover { background: #274b72; }
.diamond-collection .dock button:focus, .diamond-manager-dock button:focus {
    outline: 2px solid #92eaff; outline-offset: 1px; background: #1454a0;
}
.diamond-collection .removal-shade { background: rgba(2, 7, 16, 0.76); }
.diamond-collection .removal-card {
    border: 1px solid #365270; border-radius: 18px;
    background: linear-gradient(145deg, #192c45, #101e32 72%);
    box-shadow: 0 10px 26px rgba(0,0,0,0.4), inset 0 1px rgba(255,255,255,0.06);
    padding: 22px;
}
.diamond-collection .removal-card .app-badge {
    background: linear-gradient(140deg, #295686, #193556);
    border-radius: 14px; box-shadow: inset 0 1px rgba(184,225,255,0.18);
    color: #c1e8ff; font-size: 20px; font-weight: 700;
}
.diamond-collection .removal-card .heading { color: #f6fbff; font-weight: 700; font-size: 21px; }
.diamond-collection .removal-card .detail { color: #c1d4ea; font-size: 15px; }
.diamond-collection .removal-card .location { color: #93b4d2; font-size: 13px; }
.diamond-collection .removal-card button {
    min-height: 44px; padding: 0 8px; border-radius: 10px; font-size: 15px;
    font-weight: 600; background: #263d57; box-shadow: inset 0 1px rgba(255,255,255,0.1);
}
.diamond-collection .removal-card button.remove { background: #ae344b; }
.diamond-collection .removal-card button:hover { background: #345679; }
.diamond-collection .removal-card button.remove:hover { background: #c53b55; }
.diamond-collection .removal-card button:focus {
    background: #1a527f; outline: 2px solid #81cfff; outline-offset: -2px;
}
.diamond-collection .removal-card button.remove:focus {
    background: #bb314c; outline-color: #ffb1ba;
}
.diamond-collection .removal-card button:active { box-shadow: inset 0 0 0 2px white; }
.diamond-collection button.tile {
    background-image: linear-gradient(155deg, rgba(255,255,255,0.20), rgba(255,255,255,0.025) 44%,
                                       rgba(0,0,0,0.16));
    border: 1px solid rgba(181,222,255,0.24); border-radius: 13px;
    box-shadow: inset 0 1px rgba(255,255,255,0.12), 0 3px 5px rgba(0,0,0,0.2);
    padding: 7px 9px 8px 10px;
}
.diamond-collection button.tile .glyph { font-size: 37px; font-weight: 300; }
.diamond-collection button.tile .name { font-size: 16px; font-weight: 600; }
.diamond-collection button.tile .action { font-size: 12px; opacity: 0.92; }
.diamond-collection:not(.selection-only) button:hover { outline: 2px solid rgba(255,255,255,0.65); outline-offset: -2px; }
.diamond-collection.selection-only button:focus,
.diamond-collection button:focus-visible { outline: 3px solid white; outline-offset: -3px; }
.diamond-collection button.tile:focus {
    outline: 2px solid #8deaff; outline-offset: -3px;
    box-shadow: inset 0 0 0 4px #188bff, inset 0 0 16px 4px rgba(0,119,255,0.75);
    background-image: linear-gradient(150deg, rgba(73,202,255,0.32), rgba(0,85,255,0.16) 56%,
                                       rgba(0,64,222,0.38));
}
.diamond-collection button.tile:active {
    box-shadow: inset 0 0 0 3px #a6e7ff;
}
.diamond-collection.editing button.tile.picked {
    outline: 4px solid #ffdf72; outline-offset: -4px; box-shadow: 0 0 4px #ffc544;
}
""" + "".join(f".diamond-collection button.tint{i} {{ background-color: {color}; }}\n"
              for i, color in enumerate(COLORS))

_style = None


def _texture(icon):
    from .diamond_icons import VIRTUA_ICON_BYTES, VIRTUA_ICON_EDGE
    from .icons import MAX_ICON, png_size
    if isinstance(icon, Path):
        # The minimal image can decode a PNG with an explicit loader even
        # when Pixbuf's file type discovery fails for a cached app icon.
        limit = VIRTUA_ICON_BYTES if icon.suffix.lower() == ".png" else MAX_ICON
        try:
            fd = os.open(icon, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
            with os.fdopen(fd, "rb") as source:
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= limit:
                    return None
                icon = source.read(limit + 1)
                if len(icon) > limit:
                    return None
        except OSError:
            return None
    if icon:
        # Keep the decoded texture small even in large collections.
        png = icon.startswith(b"\x89PNG\r\n\x1a\n")
        if png:
            size = png_size(icon)
            if not size or not all(0 < n <= VIRTUA_ICON_EDGE for n in size):
                return None
        elif len(icon) > MAX_ICON:
            return None
        try:
            loader = GdkPixbuf.PixbufLoader.new_with_type("png") if png else GdkPixbuf.PixbufLoader()
            loader.connect("size-prepared", lambda ld, w, h: ld.set_size(64, 64))
            loader.write(icon)
            loader.close()
            image = loader.get_pixbuf()
        except GLib.Error:
            if png and hasattr(Gdk.Texture, "new_from_bytes"):
                try:
                    return Gdk.Texture.new_from_bytes(GLib.Bytes.new(icon))
                except GLib.Error:
                    pass
            return None
        return Gdk.Texture.new_for_pixbuf(image) if image else None
    return None


@lru_cache(maxsize=3)
def _platform_icon(platform):
    # Monochrome fallback for packages that do not supply their own artwork.
    # These simple masks also work in minimal images without an SVG loader.
    def filled(x, y):
        if platform == "windows":
            edge = 11 - x // 7
            return 3 <= x < 61 and edge <= y < 64 - edge and not (27 <= x <= 30 or 30 <= y <= 33)
        if platform == "installer":
            return ((5 <= x < 59 and 39 <= y < 59 and (x < 13 or x >= 51 or y >= 51)) or
                    (27 <= x <= 36 and 5 <= y < 30) or (29 <= y <= 45 and abs(x - 32) <= 45 - y))
        if platform == "android":
            distance = abs(x - 32)
            if y < 13:
                return y >= 3 and abs(distance - (16 - y // 2)) <= 1
            if y <= 26:
                return (distance**2 + (y - 29)**2 <= 19**2 and
                        (distance - 8)**2 + (y - 19)**2 > 4)
            return ((29 <= y < 50 and distance <= 18) or (29 <= y < 47 and 22 <= distance < 28)
                    or (50 <= y < 61 and 4 <= distance < 12))
        return False

    pixels = b"".join(b"\xff" * 4 if filled(x, y) else b"\0" * 4 for y in range(64) for x in range(64))
    return Gdk.MemoryTexture.new(64, 64, Gdk.MemoryFormat.R8G8B8A8, GLib.Bytes.new(pixels), 256)


class DiamondMark(Gtk.Widget):
    """Small vector mark for the software renderer, independent of icon themes."""

    def do_snapshot(self, snapshot):
        snapshot.save()
        snapshot.translate(Graphene.Point().init(self.get_width() / 2, self.get_height() / 2))
        snapshot.rotate(45)
        rect, color = Graphene.Rect(), Gdk.RGBA()
        for x, y, size, tint in ((-9, -9, 9, "#bceeff"), (0, -9, 9, "#4fbaff"),
                                 (-9, 0, 9, "#239bff"), (0, 0, 9, "#3064ef"),
                                 (-5, -5, 10, "#113567"), (-3, -3, 6, "#e2faff")):
            color.parse(tint)
            snapshot.append_color(color, rect.init(x, y, size, size))
        snapshot.restore()


class TileButton(Gtk.Button):
    """Animate the focus ring on the frame clock without rebuilding the grid."""

    _tick = 0
    _frame = 0

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.connect("notify::has-focus", self._sync)
        self.connect("map", self._sync)
        self.connect("unmap", self._sync)

    def _sync(self, *_):
        animate = self.get_mapped() and self.has_focus() and self.get_settings().get_property("gtk-enable-animations")
        if animate and not self._tick:
            self._tick = self.add_tick_callback(self._advance)
        elif not animate and self._tick:
            self.remove_tick_callback(self._tick)
            self._tick = 0
            self.queue_draw()

    def _advance(self, _button, clock):
        frame = clock.get_frame_time() // 41667  # cap the software renderer at 24 updates/s
        if frame != self._frame:
            self._frame = frame
            self.queue_draw()
        return True

    def do_snapshot(self, snapshot):
        Gtk.Button.do_snapshot(self, snapshot)
        if not self._tick or not self.is_sensitive() or self.has_css_class("picked"):
            return
        # The content origin is inside the tile's border and padding. Draw
        # only four little crosses, with a translucent halo and a bright core.
        width, height = self.get_width() + 15, self.get_height() + 8
        perimeter = 2 * (width + height)
        rect, color = Graphene.Rect(), Gdk.RGBA()
        for i in range(4):
            distance = (self._frame * 3 + i * perimeter // 4) % perimeter
            x = min(distance, width, max(0, 2 * width + height - distance)) - 7
            y = min(max(0, distance - width), height, perimeter - distance) - 4
            radius = 5 - abs((self._frame + 7 * i) % 20 - 10) // 2
            if not radius:
                continue
            color.red, color.green, color.blue, color.alpha = 0.2, 0.8, 1.0, 0.35
            snapshot.append_color(color, rect.init(x - 3, y - 3, 7, 7))
            color.red, color.green, color.alpha = 1.0, 1.0, 1.0
            snapshot.append_color(color, rect.init(x - radius, y, 2 * radius + 1, 1))
            snapshot.append_color(color, rect.init(x, y - radius, 1, 2 * radius + 1))
            snapshot.append_color(color, rect.init(x - 1, y - 1, 3, 3))


@dataclass(frozen=True)
class Tile:
    name: str
    action: str
    key: str
    activate: Callable[[], None] | None
    icon: Path | bytes | None = None
    symbol: str = ""
    blank: bool = False
    platform: str = ""
    revision: int | float | tuple | None = None
    load_icon: Callable[[], bytes | None] | None = None
    uninstall: Callable[[], None] | None = None

    def same_face(self, other):
        return (self.name == other.name and self.icon == other.icon and self.symbol == other.symbol
                and self.blank == other.blank and self.platform == other.platform and self.revision == other.revision)

    def button(self, clicked):
        color = blake2s(self.key.encode("utf-8", "replace"), digest_size=1).digest()[0] % len(COLORS)
        button = TileButton(hexpand=True, tooltip_text=f"{self.name} · {self.action}" if self.action else self.name)
        button.add_css_class("tile")
        button.add_css_class(f"tint{color}")
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        texture = _texture(self.icon) if self.icon else None
        if not texture and self.platform:
            texture = _platform_icon(self.platform)
        if texture:
            icon = Gtk.Image.new_from_paintable(texture)
            icon.set_pixel_size(58)
        elif self.blank and self.load_icon:
            icon = Gtk.Image(pixel_size=58)
        elif self.blank:
            icon = Gtk.Box()
        else:
            words = self.name.split()
            initials = "".join(word[0] for word in words[:2]) or "?"
            icon = Gtk.Label(label=self.symbol or initials.upper())
            icon.add_css_class("glyph")
        icon.set_vexpand(True)
        body.append(icon)
        for value, style in ((self.name, "name"), (self.action, "action")):
            text = Gtk.Label(label=value, xalign=0, ellipsize=Pango.EllipsizeMode.END, width_chars=1)
            text.add_css_class(style)
            text.set_visible(bool(value))
            body.append(text)
        button.set_child(body)
        button.connect("clicked", lambda _button, key=self.key: clicked(key))
        return button


class RemovalPrompt(Gtk.Box):
    """Keep the prompt inside the launcher surface on displays without a window manager."""

    def __init__(self, tile, button, description, verb, respond, extra=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.FILL)
        self.add_css_class("removal-shade")
        self.set_accessible_role(Gtk.AccessibleRole.DIALOG)
        self.extra = extra
        self.card = card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16,
                                   halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER, vexpand=True)
        card.add_css_class("removal-card")
        self.append(card)
        header = Gtk.Box(spacing=14)
        art = button.get_child().get_first_child()
        image = art.get_paintable() if isinstance(art, Gtk.Image) else None
        if image:
            badge = Gtk.Image(paintable=image, pixel_size=42)
        else:
            initials = "".join(word[0] for word in tile.name.split()[:2]).upper()
            badge = Gtk.Label(label=initials or "?")
        badge.add_css_class("app-badge")
        badge.set_size_request(56, 56)
        badge.set_valign(Gtk.Align.CENTER)
        header.append(badge)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, valign=Gtk.Align.CENTER, hexpand=True)
        title = _("{action} {app}?").format(action=verb, app=tile.name)
        self.update_property([Gtk.AccessibleProperty.LABEL], [title])
        heading = Gtk.Label(label=title, xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                            ellipsize=Pango.EllipsizeMode.END, lines=2, max_width_chars=20)
        heading.add_css_class("heading")
        text.append(heading)
        path, sep, message = description.partition("\n")
        if sep:
            location = Gtk.Label(label=path, xalign=0, ellipsize=Pango.EllipsizeMode.MIDDLE, max_width_chars=22)
            location.add_css_class("location")
            text.append(location)
        header.append(text)
        card.append(header)
        detail = Gtk.Label(label=message if sep else description, xalign=0, wrap=True,
                           wrap_mode=Pango.WrapMode.WORD_CHAR, max_width_chars=36)
        detail.add_css_class("detail")
        card.append(detail)
        if extra is not None:
            card.append(extra)
        actions = Gtk.Box(homogeneous=True, spacing=12, margin_top=4)
        self.cancel = Gtk.Button(label=_("Cancel"))
        self.confirm = Gtk.Button(label=verb)
        self.confirm.add_css_class("remove")
        self.cancel.connect("clicked", lambda _: respond(False))
        self.confirm.connect("clicked", lambda _: respond(True))
        actions.append(self.cancel)
        actions.append(self.confirm)
        card.append(actions)

    def navigate(self, key):
        if key in (Gdk.KEY_Escape, Gdk.KEY_BackSpace):
            self.cancel.emit("clicked")
        elif key in (Gdk.KEY_Left, Gdk.KEY_Right, Gdk.KEY_Tab, Gdk.KEY_ISO_Left_Tab):
            (self.confirm if key == Gdk.KEY_Right or (key != Gdk.KEY_Left and self.cancel.has_focus())
             else self.cancel).grab_focus()
        elif key == Gdk.KEY_Up and self.extra is not None:
            self.extra.grab_focus()
        elif key in (Gdk.KEY_Up, Gdk.KEY_Down):
            self.cancel.grab_focus()
        elif key in (Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_Select, Gdk.KEY_space):
            if self.extra is not None and self.extra.has_focus():
                self.extra.set_active(not self.extra.get_active())
            else:
                (self.confirm if self.confirm.has_focus() else self.cancel).emit("clicked")
        return True


class Collection(Gtk.Box):
    """Relayout on actual viewport changes. Keep tiles and focus while resizing."""

    def __init__(self, title: str, *, selection_only=False, title_bar=False, manage=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=9)
        global _style
        if _style is None:
            # CSS disables button transitions. Leave GTK's motion preference
            # intact so the focused tile can animate its border.
            _style = Gtk.CssProvider()
            _style.load_from_string(CSS)
            Gtk.StyleContext.add_provider_for_display(self.get_display(), _style,
                                                      Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.add_css_class("diamond-collection")
        self.selection_only = selection_only
        self.selection = None
        if selection_only:
            self.add_css_class("selection-only")
            self.set_can_target(False)
            self.connect("map", lambda _: self._restore_selection())
        self.overlay = Gtk.Overlay(vexpand=True)
        self.append(self.overlay)
        self.confirmation = None
        self.content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=9)
        self.content.add_css_class("library-content")
        self.overlay.set_child(self.content)
        self.store = None
        self.store_action = None
        self.store_key = None
        self.store_icon = None
        self.management = manage
        self.title = Gtk.Label(label=title, xalign=0, ellipsize=Pango.EllipsizeMode.END)
        self.title.add_css_class("platform")
        self.summary = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END)
        self.summary.add_css_class("caption")
        if title_bar:
            bar = Gtk.Box(spacing=10)
            bar.add_css_class("library-bar")
            bar.append(DiamondMark(width_request=26, height_request=26))
            self.title.set_hexpand(True)
            self.summary.set_valign(Gtk.Align.CENTER)
            self.summary.set_visible(False)
            self.summary.connect("notify::label", lambda label, _: label.set_visible(bool(label.get_text())))
            bar.append(self.title)
            bar.append(self.summary)
            self.content.append(bar)
        self.summary_text = ""
        self.x_down = False
        self.held = None
        keyboard = Gtk.EventControllerKey()
        keyboard.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keyboard.connect("key-pressed", self._key)
        keyboard.connect("key-released", self._released)
        self.add_controller(keyboard)
        self.connect("unmap", self._unmap)
        self.grid = Gtk.Grid(row_spacing=7, column_spacing=7, column_homogeneous=True,
                             valign=Gtk.Align.START, hexpand=True)
        self.scroll = Gtk.ScrolledWindow(child=self.grid, vexpand=True,
                                        hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.content.append(self.scroll)
        # A stationary tablet contact first reaches X11 as a held pointer
        # after the dashboard distinguishes it from scrolling.
        if not selection_only:
            hold = Gtk.GestureLongPress(delay_factor=0.5)
            drag = Gtk.GestureDrag()
            # Both gestures follow the same contact on the scroll view. Ordinary
            # taps and scrolling remain unclaimed until the long press fires.
            for gesture in (hold, drag):
                gesture.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
                self.scroll.add_controller(gesture)
            hold.group(drag)
            hold.connect("pressed", self._pressed)
            drag.connect("drag-update", self._drag_update)
            drag.connect("drag-end", self._drag_end)
            drag.connect("cancel", self._drag_cancel)
        self.notice = Gtk.Label(wrap=True, xalign=0, visible=False, wrap_mode=Pango.WrapMode.WORD_CHAR)
        self.notice.add_css_class("caption")
        self.content.append(self.notice)
        if manage:
            dock = Gtk.Box(spacing=12)
            dock.add_css_class("dock")
            self.store = Gtk.Button(tooltip_text=_("Aurora Store"))
            self.store_image = Gtk.Image(icon_name="system-software-install-symbolic", pixel_size=34)
            self.store.set_child(self.store_image)
            self.store.connect("clicked", lambda _: self._open_store())
            self.store.connect("notify::has-focus", self._store_focus)
            hold = Gtk.GestureLongPress()
            hold.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
            hold.connect("pressed", self._manage_store)
            self.store.add_controller(hold)
            self.controls = Gtk.Label(xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.END)
            dock.append(self.store)
            dock.append(self.controls)
            self.content.append(dock)
        self.order_path = None
        self.order = []
        self.draft = None
        self.picked = self.dragging = None
        self.tiles = {}
        self.keys = []
        self.buttons = []
        self.width = self.height = 0
        self.layout_pending = False
        self.layout_buttons = None
        self.cell_height = 0
        self.icon_pass = None
        self.connect("unrealize", lambda _: setattr(self, "icon_pass", None))
        self.scroll.get_hadjustment().connect("changed", self._resize)
        self.scroll.get_vadjustment().connect("changed", self._resize)

    def message(self, text):
        self.notice.set_text(text)
        self.notice.set_visible(bool(text))

    def set_store(self, key, icon, action):
        self.store_key, self.store_action = key, action
        if icon and icon != self.store_icon:
            if texture := _texture(icon):
                self.store_image.set_from_paintable(texture)
                self.store_icon = icon

    def _open_store(self):
        if self.store_action and self.draft is None and not self.confirmation:
            self.store_action()

    def _manage_store(self, gesture, *_args):
        if self.draft is None and not self.confirmation:
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
            self.management()

    def _store_focus(self, *_args):
        if self.store is None:
            return
        if self.draft is not None:
            hint = _("Move with the D-pad     X  Place") if self.selection_only else _("Drag to a new position")
        elif self.store.has_focus() or not self.keys:
            hint = _("A  Open store     Y  Settings") if self.selection_only else _("Hold for settings")
        elif self.selection_only:
            hint = _("A  Open     X  Move     Y  Uninstall")
        else:
            hint = _("Hold an app to move it")
        self.controls.set_text(hint)

    def update_icons(self, artwork):
        # Icons that need APK parsing arrive after the initial list. Do not
        # replace buttons while the user has a tile focused or held.
        for key, data in artwork.items():
            if key == self.store_key and data:
                self.set_store(key, data, self.store_action)
            if data and key in self.tiles:
                tile, button = self.tiles[key]
                image = button.get_child().get_first_child()
                if isinstance(image, Gtk.Image) and (texture := _texture(data)):
                    image.set_from_paintable(texture)
                    self.tiles[key] = replace(tile, icon=data), button

    def _read_icons(self, ticket, pending):
        def deliver(key, data):
            if ticket is self.icon_pass:
                self.update_icons({key: data})
            return GLib.SOURCE_REMOVE

        for key, load in pending:
            if self.icon_pass is not ticket:
                return
            try:
                data = load()
            except (OSError, ValueError, RuntimeError):
                continue
            if data:
                GLib.idle_add(deliver, key, data, priority=GLib.PRIORITY_DEFAULT)

    def show_tiles(self, tiles: list[Tile], summary: str, message="", *, order_path: Path | None = None):
        previous = self.tiles
        if order_path != self.order_path or list(previous) != [t.key for t in tiles]:
            self._cancel_hold()
        if self.order_path != order_path:
            previous = {}
            self.order_path = order_path
            self.order = diamond_layout.load_order(order_path) if order_path else []
            self.draft = self.picked = self.dragging = None
        self.summary_text = summary
        self.message(message)
        self.tiles = {}
        for tile in tiles:
            old = previous.get(tile.key)
            # A metadata refresh need not discard art fetched by the last
            # worker. Reuse it only for exactly the same watched files.
            if (old and tile.load_icon and tile.revision is not None and tile.revision == old[0].revision
                    and isinstance(old[0].icon, bytes)):
                tile = replace(tile, icon=old[0].icon)
            if old and tile.same_face(old[0]):
                button = old[1]
                if tile.action != old[0].action:
                    button.get_child().get_last_child().set_text(tile.action)
                    button.get_child().get_last_child().set_visible(bool(tile.action))
                    button.set_tooltip_text(f"{tile.name} · {tile.action}" if tile.action else tile.name)
            else:
                button = tile.button(self._click)
                if self.selection_only:
                    button.connect("notify::has-focus", self._focused, tile.key)
            self.tiles[tile.key] = tile, button
        if self.picked not in self.tiles or len(self.tiles) < 2:
            self.draft = self.picked = self.dragging = None
        root = self.get_root()
        focused = root.get_focus() if root else None
        restore = next((key for key, (_, button) in previous.items() if button == focused), None)
        self._update(self.picked or restore)
        # Folder labels and actions work as soon as discovery finishes.
        # Read compressed package artwork in order and stop on navigation.
        self.icon_pass = object()
        pending = [(tile.key, tile.load_icon) for tile, _button in self.tiles.values()
                   if tile.load_icon and tile.icon is None]
        if pending:
            threading.Thread(target=self._read_icons, args=(self.icon_pass, pending), daemon=True).start()

    def _update(self, focus=None):
        editing = self.draft is not None
        self.keys = diamond_layout.compact(self.tiles, self.draft if editing else self.order)
        if editing:
            self.add_css_class("editing")
        else:
            self.remove_css_class("editing")
        self.summary.set_text((_("Release to place") if self.dragging else _("X to place"))
                              if editing else self.summary_text)
        if self.store is not None:
            self.store.set_sensitive(not editing)
            self._store_focus()
        # The first position is always wide. Moving a tile there promotes it
        # and every remaining tile flows into the next free cell.
        self.buttons = [(self.tiles[key][1], i == 0) for i, key in enumerate(self.keys)]
        for tile, button in self.tiles.values():
            button.set_sensitive(editing or tile.activate is not None)
            if tile.key == self.picked:
                button.add_css_class("picked")
            else:
                button.remove_css_class("picked")
        self._layout()
        if not self.confirmation and focus in self.tiles:
            self.tiles[focus][1].grab_focus()
        elif self.store is not None and not self.keys and not self.confirmation:
            self.store.grab_focus()

    def _focused(self, button, _prop, key):
        if button.has_focus():
            self.selection = key

    def _restore_selection(self):
        if not self.selection_only or not self.get_mapped() or self.confirmation or not self.is_sensitive():
            return
        if self.store is not None and self.store.has_focus() and self.keys and self.selection in self.tiles:
            return
        if self.selection not in self.tiles or not self.tiles[self.selection][1].is_sensitive():
            self.selection = next((key for key in self.keys if self.tiles[key][1].is_sensitive()), None)
        if self.selection is not None:
            self.tiles[self.selection][1].grab_focus()
        elif self.store is not None:
            self.store.grab_focus()

    def _navigate(self, key, focus, target):
        step = 1 if key in (Gdk.KEY_Right, Gdk.KEY_Down) else -1
        if self.store is not None and focus == self.store:
            if self.keys:
                preferred = self.selection if self.selection in self.tiles else self.keys[0]
                for candidate in [preferred, *self.keys]:
                    if self.tiles[candidate][1].grab_focus():
                        break
            return
        if target is None:
            self._restore_selection()
            return
        index = self.keys.index(target)
        columns = self.layout_buttons[0]
        # The first tile spans cells 0 and 1. All other tiles occupy
        # cell index + 1. Clamp a vertical move into a short final row.
        row = (index + 1) // columns
        if key == Gdk.KEY_Up:
            index = max(0, index - columns) if row else index
        elif key == Gdk.KEY_Down:
            if row < len(self.keys) // columns:
                index = min(len(self.keys) - 1, index + columns)
            elif self.store is not None and self.draft is None:
                self.store.grab_focus()
                return
        else:
            index = (index + step) % len(self.keys)
        if self.draft is not None:
            self._move(self.keys[index])
        else:
            for _ in self.keys:
                if self.tiles[self.keys[index]][1].grab_focus():
                    break
                index = (index + step) % len(self.keys)

    def _edit(self, key, *, drag=False):
        if (self.draft is not None or self.confirmation or key not in self.tiles or not self.order_path
                or len(self.keys) < 2 or not self.get_mapped() or not self.is_sensitive()):
            return
        self._cancel_hold()
        self.draft = self.order.copy()
        self.previous_message = self.notice.get_text()
        self.picked = key
        self.dragging = key if drag else None
        self._update(key)

    def _finish(self, save):
        if self.draft is None:
            return
        key, message = self.picked, self.previous_message
        if save and self.keys != diamond_layout.compact(self.tiles, self.order):
            try:
                diamond_layout.save_order(self.order_path, self.keys)
                self.order = self.keys.copy()
            except OSError:
                message = _("Could not save this layout. Check the SD card and try again.")
        self.draft = self.picked = self.dragging = None
        self.message(message)
        self._update(key)
        self._restore_selection()

    def _unmap(self, _widget):
        self.x_down = False
        self._cancel_hold()
        self._finish(False)

    def _tile_at(self, x, y):
        widget = self.scroll.pick(x, y, Gtk.PickFlags.DEFAULT)
        button = widget if isinstance(widget, Gtk.Button) else widget.get_ancestor(Gtk.Button) if widget else None
        return next((k for k, (_, item) in self.tiles.items() if item == button), None)

    def _pressed(self, gesture, x, y):
        if self.draft is not None:
            return
        self._edit(self._tile_at(x, y), drag=True)
        if self.dragging is not None:
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)

    def _drag_update(self, drag, dx, dy):
        if self.dragging is None:
            return
        valid, x, y = drag.get_start_point()
        if valid:
            self._move(self._tile_at(x + dx, y + dy))

    def _drag_end(self, drag, dx, dy):
        if self.dragging is not None:
            # The last motion already moved the tile. Picking again before
            # GTK allocates the new grid could undo that move on release.
            self._finish(True)

    def _drag_cancel(self, *_args):
        if self.dragging is not None:
            self._finish(False)

    def _cancel_hold(self):
        self.held = None

    def _released(self, _controller, key, _code, _state):
        if key in (Gdk.KEY_x, Gdk.KEY_X):
            self.x_down = False
        if self.held and key == self.held[0]:
            target = self.held[1]
            self._cancel_hold()
            if self.store is not None and target == self.store:
                self._open_store()
            else:
                self._click(target)

    def _key(self, _controller, key, _code, state):
        if self.held and key == self.held[0]:
            return True
        focus = self.get_root().get_focus()
        target = next((k for k, (_, b) in self.tiles.items() if b == focus), None)
        if (self.selection_only or self.draft is not None or self.store is not None) and key in (Gdk.KEY_Left, Gdk.KEY_Right, Gdk.KEY_Up, Gdk.KEY_Down):
            if self.dragging is None:
                self._navigate(key, focus, self.picked or target)
            return True
        if self.store is not None and focus == self.store:
            target = self.store
        if key in (Gdk.KEY_space, Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_Select) and target is not None:
            if self.draft is None:
                self.held = key, target
            return True
        if self.draft is not None and key == Gdk.KEY_Escape:
            self._finish(False)
            return True
        return False

    def _click(self, key):
        if self.confirmation or self.draft is not None or key not in self.tiles:
            return
        callback = self.tiles[key][0].activate
        if callback:
            callback()

    def _move(self, target):
        if self.picked is None or target == self.picked or target not in self.tiles:
            return
        self.draft = diamond_layout.move(self.keys, self.picked, target)
        self._update(self.picked)

    def _resize(self, _adjustment):
        width = int(self.scroll.get_hadjustment().get_page_size())
        height = int(self.scroll.get_vadjustment().get_page_size())
        if width > 0 and height > 0 and (width, height) != (self.width, self.height):
            self.width, self.height = width, height
            if not self.layout_pending:
                self.layout_pending = True
                GLib.idle_add(self._layout, priority=GLib.PRIORITY_DEFAULT)

    def _layout(self):
        self.layout_pending = False
        width = self.width or 300
        columns = min(8, max(2, (width + 7) // 146))
        height = min(156, max(112, (width + 7) // columns - 10))
        if self.height:
            rows = max(1, round((self.height + 7) / (height + 7)))
            height = min(height, max(112, (self.height + 7) // rows - 7))
        if self.layout_buttons == (columns, self.buttons):
            if height != self.cell_height:
                for button, _wide in self.buttons:
                    button.set_size_request(100, height)
                self.cell_height = height
            return GLib.SOURCE_REMOVE
        # A layout move keeps every widget parented. Reparenting the held
        # button would break the active touch sequence and keyboard focus.
        previous = self.layout_buttons
        self.layout_buttons, self.cell_height = (columns, self.buttons), height
        if (previous and previous[0] == columns
                and {b for b, _ in previous[1]} == {b for b, _ in self.buttons}):
            manager = self.grid.get_layout_manager()
            for index, (button, wide) in enumerate(self.buttons):
                row, column = divmod(0 if wide else index + 1, columns)
                child = manager.get_layout_child(button)
                child.set_column(column)
                child.set_row(row)
                child.set_column_span(2 if wide else 1)
                button.set_size_request(100, height)
            return GLib.SOURCE_REMOVE
        selected = self.selection
        while (child := self.grid.get_first_child()) is not None:
            self.grid.remove(child)
        x = y = 0
        for button, wide in self.buttons:
            span = 2 if wide and x + 2 <= columns else 1
            button.set_size_request(100, height)
            self.grid.attach(button, x, y, span, 1)
            x += span
            if x == columns:
                x, y = 0, y + 1
        if y == 0 and x:
            # Reserve unused columns so a short collection does not stretch.
            self.grid.attach(Gtk.Box(), x, 0, columns - x, 1)
        self.selection = selected
        self._restore_selection()
        return GLib.SOURCE_REMOVE


class Launcher(Collection):
    """Shared launcher and tile editing for all guest platforms."""

    def __init__(self, window, stack, title, order, refresh=None, *, manage=None, guest_input=None):
        self.reload = refresh
        self.control = LauncherInput.take() if guest_input is None else None
        if self.control:
            self.control(False)
        self.guest_input = guest_input or self.control
        super().__init__(title, selection_only=self.guest_input is not None, title_bar=True, manage=manage)
        self.window, self.layout_file = window, order
        window.set_decorated(False)
        self.discovery = None
        self.closed = threading.Event()
        self.child = None
        self.starting = False
        stack.add_named(self, "collection")
        window.connect("close-request", self._shutdown)
        self.button_watch = None
        self.removing_package = False
        channel = os.environ.pop("DIAMOND_LAUNCHER_BUTTON_FD", None)
        if channel is not None:
            fd = int(channel)
            if fd < 3 or not stat.S_ISSOCK(os.fstat(fd).st_mode):
                raise RuntimeError("Invalid launcher input channel")
            os.set_inheritable(fd, False)
            self.button_fd = fd
            self.button_watch = GLib.unix_fd_add_full(
                GLib.PRIORITY_DEFAULT, fd, GLib.IO_IN, self._button)

    def _button(self, fd, _condition):
        event = os.read(fd, 1)
        if event in (b"P", b"S", b"Y", b"y") and self.window.is_active():
            self._tile_action(event in (b"P", b"S"), pointer=event in (b"P", b"y"))
        elif event in (b"F", b"T"):
            self.message(_("Application startup timed out.") if event == b"T" else
                         _("The application stopped unexpectedly. Check USB Debug for details."))
        elif self.removing_package and event in (b"K", b"E"):
            self.removing_package = False
            self.set_sensitive(True)
            self.reload("" if event == b"K" else _("Could not uninstall this app. Check if it is open or has changed."))
        return GLib.SOURCE_CONTINUE

    def uninstall_package(self, package, generation, *, native=False):
        # Only the supervisor can modify the read-only deployment. It
        # verifies both the physical button press and the package generation.
        os.write(self.button_fd, (b"V" if native else b"U") + f"{generation} {package}".encode("ascii"))
        self.removing_package = True
        self.set_sensitive(False)
        self.message(_("Uninstalling…"))

    def _tile_action(self, arrange, *, pointer=False):
        if (not self.get_mapped() or not self.is_sensitive() or self.starting or self.child is not None
                or self.closed.is_set() or self.confirmation or self.held or self.dragging is not None
                or getattr(self.window, "dialog", None)):
            return
        if self.draft is not None:
            if arrange:
                self._finish(True)
            return
        focus = self.window.get_focus()
        if self.store is not None and (self.store.get_state_flags() & Gtk.StateFlags.PRELIGHT
                                       if pointer else focus == self.store):
            if not arrange:
                self.management()
            return
        for tile, button in self.tiles.values():
            if (button.get_state_flags() & Gtk.StateFlags.PRELIGHT if pointer else button == focus):
                if arrange:
                    self._edit(tile.key)
                elif tile.uninstall and tile.activate and button.is_sensitive():
                    try:
                        tile.uninstall()
                    except (OSError, RuntimeError, ValueError) as error:
                        self.message(str(error))
                return

    def confirm_removal(self, key, description, accept, *, installed=True, extra=None, verb=None):
        if self.confirmation or key not in self.tiles or self.draft is not None:
            return
        tile, button = self.tiles[key]

        def respond(accepted):
            if self.confirmation is not prompt:
                return
            self.confirmation = None
            self.overlay.remove_overlay(prompt)
            self.content.set_can_target(True)
            self.content.set_can_focus(True)
            current = self.tiles.get(key)
            if not current or current[1] != button or not button.is_sensitive() or self.closed.is_set():
                self._restore_selection()
                return
            button.grab_focus()
            if accepted:
                try:
                    accept()
                except (OSError, RuntimeError, ValueError) as error:
                    self.message(str(error))

        label = verb or (_("Uninstall") if installed else _("Remove"))
        prompt = RemovalPrompt(tile, button, description, label, respond, extra)
        self.confirmation = prompt
        self._cancel_hold()
        self.content.set_can_target(False)
        self.content.set_can_focus(False)
        self.overlay.add_overlay(prompt)
        prompt.cancel.grab_focus()

    def remove_program(self, work):
        self.set_sensitive(False)

        def done(notice):
            if not self.closed.is_set():
                self.set_sensitive(True)
                self.reload(notice)

        def remove():
            try:
                work()
            except (OSError, RuntimeError, ValueError) as error:
                GLib.idle_add(done, str(error), priority=GLib.PRIORITY_DEFAULT)
            else:
                GLib.idle_add(done, "", priority=GLib.PRIORITY_DEFAULT)

        threading.Thread(target=remove, daemon=True).start()

    def _key(self, controller, key, code, state):
        if self.confirmation is not None:
            return self.confirmation.navigate(key)
        if key in (Gdk.KEY_x, Gdk.KEY_X, Gdk.KEY_y, Gdk.KEY_Y, Gdk.KEY_Delete) and not state & (
                Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK | Gdk.ModifierType.SUPER_MASK):
            arrange = key in (Gdk.KEY_x, Gdk.KEY_X)
            if arrange and self.x_down:
                return True
            if arrange:
                self.x_down = True
            self._tile_action(arrange)
            return True
        if key == Gdk.KEY_Escape and self.draft is None:
            # Only the system switcher closes a launcher.
            return True
        return super()._key(controller, key, code, state)

    def populate(self, tiles, count, notice="", detail=""):
        summary = _("1 app") if count == 1 else _("{count} apps").format(count=count)
        self.show_tiles(tiles, summary + detail, notice, order_path=self.layout_file)

    def discover(self, read, show):
        self.discovery = Discovery(self, read, show)
        self.reload = self.discovery.refresh
        if self.selection_only:
            # Do not focus a temporary command tile ahead of the first app.
            self.message(_("Reading SD card…"))
        else:
            show([], _("Reading SD card…"))
        self.window.present()
        self.reload()

    def request(self, item):
        """The dashboard reads only this launcher's private session directory.
        It starts the guest as a separate supervised app with its own display.
        A pending request is never overwritten by a fast second tap.
        """
        if os.environ.get("DIAMOND_TASKS") != "1":
            return False
        try:
            value = str(item).encode("utf-8")
            if not value or len(value) >= 4096 or any(b < 32 for b in value):
                raise ValueError(_("Invalid application entry"))
            if self.button_watch is not None and os.environ.get("DIAMOND_UNIFIED_LAUNCHER") == "1":
                if os.environ.get("DIAMOND_LAUNCH_LABELS") == "1" and str(item) in self.tiles:
                    title = self.tiles[str(item)][0].name
                    label = " ".join("".join(c if c.isprintable() else " " for c in title).split())[:80].encode()
                    if label and len(value) + len(label) + 1 < 4096:
                        value += b"\t" + label
                os.write(self.button_fd, b"G" + value)
                return True
            with tempfile.NamedTemporaryFile(dir="/tmp", prefix=".diamond-open-") as request:
                request.write(value)
                request.flush()
                os.link(request.name, "/tmp/.diamond-open")
        except FileExistsError:
            pass
        except (OSError, ValueError) as error:
            self.message(str(error))
        return True

    def start(self, item, spawn, wait, failed=str):
        # Standalone launchers also work with older dashboards. All blocking
        # process waits and validation stay outside the GTK event handler.
        if self.closed.is_set() or self.starting or self.child is not None or self.request(item):
            return
        self.starting = True
        self.set_sensitive(False)

        def progress(text):
            if self.closed.is_set():
                raise RuntimeError(_("Launcher closed"))
            GLib.idle_add(self.message, text)

        def watch(process):
            notice = ""
            try:
                notice = wait(process)
            finally:
                GLib.idle_add(self._returned, process, notice, priority=GLib.PRIORITY_DEFAULT)

        def started(process, error):
            self.starting = False
            if self.closed.is_set():
                if process is not None and process.poll() is None:
                    process.terminate()
            elif process is None:
                self.set_sensitive(True)
                self.message(error)
                self._restore_selection()
            else:
                self.child = process
                self.show_guest()
                threading.Thread(target=watch, args=(process,), daemon=True).start()

        def launch():
            try:
                process = spawn(item, progress)
            except (OSError, ValueError, RuntimeError) as error:
                GLib.idle_add(started, None, failed(error), priority=GLib.PRIORITY_DEFAULT)
                return
            GLib.idle_add(started, process, "", priority=GLib.PRIORITY_DEFAULT)

        threading.Thread(target=launch, daemon=True).start()

    def show_guest(self):
        # The J36 X11 supervisor fits a single main window to the panel.
        self.window.set_visible(False)
        self.window.unrealize()
        if self.guest_input:
            self.guest_input(True)

    def show_launcher(self):
        if self.guest_input:
            self.guest_input(False)
        self.window.present()
        self._restore_selection()

    def _returned(self, process, notice):
        if self.closed.is_set() or self.child is not process:
            return
        self.child = None
        self.set_sensitive(True)
        self.message(notice or "")
        self.show_launcher()
        self.reload(notice or "")

    def _shutdown(self, *_):
        self.closed.set()
        if self.control:
            self.control.close()
        if self.button_watch is not None:
            GLib.source_remove(self.button_watch)
            self.button_watch = None
            os.close(self.button_fd)
        if self.discovery:
            self.discovery.stop()
        if self.child is not None and self.child.poll() is None:
            self.child.terminate()
        return False


class Discovery:
    """Watch active collections without revalidating packages on every tick."""

    def __init__(self, panel, read, show):
        self.panel, self.read, self.show = panel, read, show
        self.generation = 0
        self.watch = None
        self.checking = False
        self.timer = GLib.timeout_add(1000, self._poll)
        self.panel.connect("map", lambda _: self._poll())

    def stop(self):
        self.generation += 1
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = None

    def refresh(self, notice=""):
        self.generation += 1
        self.watch = None
        if not self.panel.keys:
            self.panel.message(_("Reading SD card…"))
        threading.Thread(target=self._scan, args=(self.generation, notice), daemon=True).start()

    def _scan(self, generation, notice):
        watch = Watch()
        try:
            result = self.read(watch)
        except (RuntimeError, OSError, ValueError) as error:
            result, notice = None, str(error)
        # A continuously repainting GTK surface on a slow CPU can starve
        # default-idle callbacks. Deliver scan results at normal event priority.
        GLib.idle_add(self._loaded, generation, result, notice, watch, priority=GLib.PRIORITY_DEFAULT)

    def _loaded(self, generation, result, notice, watch):
        if generation == self.generation:
            self.watch = watch
            self.show(result, notice)
        return GLib.SOURCE_REMOVE

    def _idle(self):
        return (self.panel.get_mapped() and self.panel.is_sensitive() and
                self.panel.confirmation is None and self.panel.draft is None and self.panel.held is None)

    def _poll(self):
        if self.timer and self.watch and not self.checking and self._idle():
            self.checking = True
            threading.Thread(target=self._check, args=(self.watch,), daemon=True).start()
        return GLib.SOURCE_CONTINUE

    def _check(self, watch):
        GLib.idle_add(self._checked, watch, watch.changed(), priority=GLib.PRIORITY_DEFAULT)

    def _checked(self, watch, changed):
        self.checking = False
        if changed and self.timer and watch is self.watch and self._idle():
            self.refresh()
        return GLib.SOURCE_REMOVE


def browse(stack, roots, entries, choose, hint, returned=None):
    """An in-window folder picker, also usable on displays with a single X11 surface."""
    previous = stack.get_visible_child()
    page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    header = Gtk.Box(spacing=12, margin_start=16, margin_top=8, margin_end=16)
    back = Gtk.Button(label=_("‹  Back"), height_request=41, width_request=106)
    path = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.START, hexpand=True)
    header.append(back)
    header.append(path)
    page.append(header)
    current = None
    history = []

    def close():
        discovery.stop()
        stack.set_visible_child(previous)
        stack.remove(page)
        if returned:
            returned()

    def up(*_args):
        nonlocal current
        if history:
            previous_folder = current
            current = history.pop()
            refresh()
            if panel.selection_only:
                panel.selection = str(previous_folder)
        else:
            close()

    def enter(folder):
        nonlocal current
        history.append(current)
        current = folder
        refresh()

    def select(item):
        close()
        choose(item)

    def read(watch):
        folder, dirs, files = read_folder(roots, current, watch)
        tiles = [Tile(d.name if folder else f"{d.parent.name}/{d.name}", _("Folder"), str(d),
                      lambda d=d: enter(d), symbol="▸") for d in dirs]
        if folder:
            tiles.extend(entries(folder, files, watch, select))
        return folder, tiles

    def display(result, notice):
        nonlocal current
        current, tiles = result or (current, [])
        root = next((root for root in roots if current and current.is_relative_to(root)), None)
        label = f"{root.parent.name}/{current.relative_to(root.parent)}/" if root else _("SD card")
        path.set_text(label)
        panel.show_tiles(tiles, label, notice or ("" if tiles else hint))
        if tiles and not panel.selection_only:
            panel.buttons[0][0].grab_focus()

    def refresh():
        panel.show_tiles([], "")
        discovery.refresh()

    def key(_controller, keyval, *_args):
        if keyval in (Gdk.KEY_Escape, Gdk.KEY_BackSpace):
            up()
            return True
        return False

    panel = Collection(_("Add apps"), selection_only=getattr(previous, "selection_only", False))
    if panel.selection_only:
        back.set_can_target(False)
    page.append(panel)
    keys = Gtk.EventControllerKey()
    keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
    keys.connect("key-pressed", key)
    page.add_controller(keys)
    back.connect("clicked", up)
    discovery = Discovery(panel, read, display)
    page.connect("unrealize", lambda _: discovery.stop())
    stack.add_named(page, "folders")
    stack.set_visible_child(page)
    refresh()
