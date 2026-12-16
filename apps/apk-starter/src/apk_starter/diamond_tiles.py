# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Touch and keyboard app collection shared by Diamond's GTK launchers."""
from dataclasses import dataclass
from hashlib import blake2s
from pathlib import Path
from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, GLib, Gtk, Pango


# Consistent colors for each app even when the card or sort order changes.
COLORS = ("#00769a", "#8b3092", "#087968", "#b33759", "#3058aa", "#bc4c16", "#6042a4", "#467510")
CSS = """
.diamond-collection { background: #0b0c10; color: white; padding: 12px 16px; }
.diamond-collection label { color: white; text-shadow: none; }
.diamond-collection .platform { font-size: 28px; font-weight: 300; }
.diamond-collection .caption { font-size: 13px; opacity: 0.85; }
.diamond-collection button {
    background: transparent; border: 0; border-radius: 0; box-shadow: none;
    color: white; font-size: 15px; padding: 5px 10px; min-height: 32px;
}
.diamond-collection button.command { background: #252830; }
.diamond-collection button.tile { padding: 9px 11px; }
.diamond-collection button.tile .glyph { font-size: 37px; font-weight: 300; }
.diamond-collection button.tile .name { font-size: 16px; font-weight: 600; }
.diamond-collection button.tile .action { font-size: 12px; opacity: 0.92; }
.diamond-collection button:hover { box-shadow: inset 0 0 0 2px rgba(255,255,255,0.55); }
.diamond-collection button:focus-visible { outline: 3px solid white; outline-offset: -3px; }
.diamond-collection button:active { box-shadow: inset 0 0 0 4px #0b0c10; opacity: 0.8; }
""" + "".join(f".diamond-collection button.tint{i} {{ background: {color}; }}\n"
              for i, color in enumerate(COLORS))

_style = None


@dataclass(frozen=True)
class Tile:
    name: str
    action: str
    key: str
    activate: Callable[[], None] | None
    icon: Path | None = None
    symbol: str = ""
    wide: bool = False

    def button(self):
        color = blake2s(self.key.encode("utf-8", "replace"), digest_size=1).digest()[0] % len(COLORS)
        button = Gtk.Button(hexpand=True, tooltip_text=f"{self.name} · {self.action}")
        button.add_css_class("tile")
        button.add_css_class(f"tint{color}")
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        icon = None
        if self.icon is not None:
            try:
                icon = Gtk.Image.new_from_paintable(Gdk.Texture.new_from_filename(str(self.icon)))
                icon.set_pixel_size(48)
            except GLib.Error:
                pass
        if icon is None:
            words = self.name.split()
            initials = "".join(word[0] for word in words[:2]) or "?"
            icon = Gtk.Label(label=self.symbol or initials.upper())
            icon.add_css_class("glyph")
        icon.set_vexpand(True)
        body.append(icon)
        for value, style in ((self.name, "name"), (self.action, "action")):
            text = Gtk.Label(label=value, xalign=0, ellipsize=Pango.EllipsizeMode.END, width_chars=1)
            text.add_css_class(style)
            body.append(text)
        button.set_child(body)
        if self.activate is None:
            button.set_sensitive(False)
        else:
            button.connect("clicked", lambda _button: self.activate())
        return button


class Collection(Gtk.Box):
    """Relayout on actual viewport changes. Keep tiles and focus while resizing."""

    def __init__(self, title: str, commands):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=9)
        global _style
        if _style is None:
            _style = Gtk.CssProvider()
            _style.load_from_string(CSS)
            Gtk.StyleContext.add_provider_for_display(self.get_display(), _style,
                                                      Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.add_css_class("diamond-collection")
        heading = Gtk.Box(spacing=6)
        meta = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
        self.title = Gtk.Label(label=title, xalign=0, ellipsize=Pango.EllipsizeMode.END)
        self.title.add_css_class("platform")
        self.summary = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END)
        self.summary.add_css_class("caption")
        meta.append(self.title)
        meta.append(self.summary)
        heading.append(meta)
        self.commands = []
        for name, callback in commands:
            button = Gtk.Button(label=name, valign=Gtk.Align.CENTER)
            button.add_css_class("command")
            button.connect("clicked", lambda _, call=callback: call())
            self.commands.append(button)
            heading.append(button)
        self.append(heading)
        self.grid = Gtk.Grid(row_spacing=7, column_spacing=7, column_homogeneous=True,
                             valign=Gtk.Align.START, hexpand=True)
        self.scroll = Gtk.ScrolledWindow(child=self.grid, vexpand=True,
                                        hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.append(self.scroll)
        self.notice = Gtk.Label(wrap=True, xalign=0, visible=False, wrap_mode=Pango.WrapMode.WORD_CHAR)
        self.notice.add_css_class("caption")
        self.append(self.notice)
        self.buttons = []
        self.width = 0
        self.scroll.get_hadjustment().connect("changed", self._resize)

    def message(self, text):
        self.notice.set_text(text)
        self.notice.set_visible(bool(text))

    def show_tiles(self, tiles: list[Tile], summary: str, message=""):
        self.summary.set_text(summary)
        self.message(message)
        self.buttons = [(tile.button(), tile.wide) for tile in tiles]
        self._layout()

    def _resize(self, adjustment):
        width = int(adjustment.get_page_size())
        if width > 0 and self.width != width:
            self.width = width
            GLib.idle_add(self._layout)

    def _layout(self):
        while (child := self.grid.get_first_child()) is not None:
            self.grid.remove(child)
        width = self.width or 300
        columns = min(8, max(2, (width + 7) // 146))
        height = min(156, max(112, (width + 7) // columns - 10))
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
        return GLib.SOURCE_REMOVE
