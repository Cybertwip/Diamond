#!/usr/bin/env python3
"""Diamond Books. Keyboard, controller and touch share the same navigation."""
import functools
import queue
import sys
import threading
import tkinter as tk
from tkinter import font
from pathlib import Path

from library import Document, State, discover, identity, page_lines

ROOTS = (("DIAMOND", Path("/tmp/books-share")), ("SD card", Path("/tmp/books-sd")),
         ("Device", Path("/tmp/books-device")))
SOURCES = (("Project Gutenberg", "https://www.gutenberg.org/", "Free classics in EPUB"),
           ("Amazon Kindle", "https://www.amazon.com/Kindle-eBooks/b?node=154606011", "Eligible DRM-free purchases only"))
GOLD = "#ffc66e"
MUTED = "#aab8c4"
PANEL = "#1b2734"
INK = "#eef2f6"
BG = "#0e151f"


class Reader:
    def __init__(self, root, roots=ROOTS, folder=Path("/tmp/books-state")):
        self.win = root
        self.roots = roots
        self.state = State(folder)
        self.canvas = tk.Canvas(root, highlightthickness=0, bg=BG)
        self.canvas.pack(fill="both", expand=True)
        self.mode = "shelf"
        self.dark = self.state.data.get("dark") is True
        self.size = self.state.data.get("size", 22)
        if self.size not in range(16, 39, 2):
            self.size = 22
        self.page = self.offset = self.selected = self.top = self.source = 0
        self.index = self.first = 0
        self.pending = self.down = self.doc = None
        self.notice = ""
        self.targets = []
        self.history = {}
        self.zoom = 1
        self.pan = 0
        self.books = []
        self.scanning = False
        self.refresh()
        root.bind("<Configure>", self.resize)
        root.bind("<KeyPress>", lambda e: self.key(e.keysym))
        root.bind("<ButtonPress-1>", lambda e: setattr(self, "down", (e.x, e.y)))
        root.bind("<ButtonRelease-1>", self.tap)
        root.bind("<Button-3>", lambda e: self.back())
        root.bind("<Button-4>", lambda e: self.move(-1))
        root.bind("<Button-5>", lambda e: self.move(1))
        root.bind("<MouseWheel>", lambda e: self.move(-1 if e.delta > 0 else 1))
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.after_idle(self.draw)

    def resize(self, e):
        if e.widget == self.win:
            if self.pending:
                self.win.after_cancel(self.pending)
            self.pending = self.win.after(80, self.draw)

    @functools.lru_cache(maxsize=36)
    def face(self, px, bold=False, serif=False):
        return font.Font(self.win, family="DejaVu Serif" if serif else "DejaVu Sans",
                         size=-int(px), weight="bold" if bold else "normal")

    def text(self, x, y, text, px=15, color=INK, bold=False, width=0, anchor="w", serif=False):
        f = self.face(px, bold, serif)
        text = str(text).replace("\n", " ")[:320]
        if width and f.measure(text) > width:
            hi, lo = len(text), 0
            while lo < hi:
                mid = (lo+hi+1)//2
                if f.measure(text[:mid]+"…") <= width:
                    lo = mid
                else:
                    hi = mid-1
            text = text[:lo]+"…"
        self.canvas.create_text(x, y, text=text, fill=color, anchor=anchor, font=f)

    def fill(self, x, y, width, height, color):
        self.canvas.create_rectangle(x, y, x+width, y+height, fill=color, outline="")

    def button(self, x, y, w, label, command, active=False):
        self.fill(x, y, w, 40, GOLD if active else PANEL)
        self.text(x+w//2, y+20, label, 14, BG if active else INK, True, w-6, "center")
        self.targets.append((x, y, x+w, y+40, command))

    def refresh(self):
        if self.scanning:
            return
        self.scanning = True
        results = queue.SimpleQueue()

        def scan():
            try:
                results.put(discover(self.roots))
            except OSError:
                results.put([])

        def publish():
            try:
                self.books = results.get_nowait()
            except queue.Empty:
                self.win.after(40, publish)
                return
            self.scanning = False
            self.selected = min(self.selected, max(0, len(self.books)-1))
            if self.mode == "shelf":
                self.draw()

        # Keep removable-card I/O off Tk's first paint and its event thread.
        threading.Thread(target=scan, daemon=True).start()
        self.win.after(20, publish)

    def shelf(self):
        self.text(24, 35, "Books", 30, INK, True, serif=True)
        self.button(self.w-326, 16, 90, "Refresh", self.reload)
        self.button(self.w-228, 16, 120, "Get books", self.help, True)
        self.button(self.w-100, 16, 78, "Close", self.close)
        self.text(24, 82, f"LIBRARY    /    {len(self.books)}", 13, MUTED, True)
        if not self.books and self.scanning:
            self.text(self.w//2, self.h//2, "Finding books…", 18, MUTED, anchor="center")
            return
        if not self.books:
            self.text(self.w//2, self.h//2-28, "Your next read", 30, GOLD, True, anchor="center", serif=True)
            self.text(self.w//2, self.h//2+14, "Copy EPUB, PDF, FB2, CBZ, HTML or text files into books/.",
                      16, INK, width=self.w-30, anchor="center")
            self.button(self.w//2-78, self.h//2+50, 156, "Find books", self.help, True)
            return
        self.top = min(max(self.selected-self.visible+1, self.top), self.selected)
        for j, (source, path) in enumerate(self.books[self.top:self.top+self.visible]):
            i = j+self.top
            y = 104+j*68
            active = i == self.selected
            color = ("#73cecb", "#f6b882", "#bcaff8", "#a3ce8c")[i % 4]
            self.fill(22, y, self.w-44, 62, "#293b4c" if active else PANEL)
            if active:
                self.fill(22, y, 3, 62, GOLD)
            self.fill(40, y+9, 32, 44, color)
            self.fill(44, y+9, 2, 44, BG)
            self.fill(49, y+17, 18, 2, BG)
            self.fill(49, y+22, 12, 1, BG)
            self.text(91, y+21, path.stem.replace("_", " "), 18, INK, True, self.w-230, serif=True)
            self.text(91, y+44, source+"    ·    "+path.suffix[1:].upper(), 13, MUTED)
            self.text(self.w-44, y+31, "Read  ›", 14, GOLD, True, anchor="e")
            self.targets.append((22, y, self.w-22, y+62, lambda i=i: self.open(i)))
        if len(self.books) > self.visible:
            self.button(self.w-170, self.h-50, 65, "↑", lambda: self.move(-self.visible))
            self.button(self.w-96, self.h-50, 65, "↓", lambda: self.move(self.visible))

    def reload(self):
        self.notice = ""
        self.refresh()
        self.draw()

    def help(self):
        self.mode = "help"
        self.notice = ""
        self.draw()

    def guide(self):
        self.button(22, 14, 92, "‹  Library", self.back)
        self.text(136, 34, "Get books", 24, INK, True, serif=True)
        for i, (name, url, sub) in enumerate(SOURCES):
            self.button(24+i*216, 72, 204, name, lambda i=i: self.choose(i), i == self.source)
        name, url, sub = SOURCES[self.source]
        side = min(244, self.h-172, self.w//3)
        try:
            import qrcode
            qr = qrcode.QRCode(border=4)
            qr.add_data(url)
            qr.make(fit=True)
            cells = qr.get_matrix()
            step = max(1, side//len(cells))
            self.fill(24, 140, len(cells)*step, len(cells)*step, "#ffffff")
            for y, row in enumerate(cells):
                for x, dark in enumerate(row):
                    if dark:
                        self.fill(24+x*step, 140+y*step, step, step, "#000000")
        except ImportError:
            self.text(24, 165, "Open on your phone", 15, MUTED)
        left = 44+side
        self.text(left, 154, sub, 16, GOLD, True, self.w-left-12)
        lines = ["Scan with your phone or visit", "amazon.com/kindle" if self.source else "gutenberg.org",
                 "Download a DRM-free EPUB or PDF" if not self.source else "After purchase, look for EPUB or PDF",
                 "to your computer." if not self.source else "in Manage Your Content and Devices.",
                 "Copy the file to DIAMOND/books/,", "eject the drive, then refresh the library."]
        for i, line in enumerate(lines):
            self.text(left, 199+i*27, line, 15, INK, i == 1, self.w-left-10)

    def choose(self, n):
        self.source = n % len(SOURCES)
        self.draw()

    def open(self, i):
        self.selected = i
        path = self.books[i][1]
        try:
            self.doc = Document.open(path)
            self.book_id = identity(path)
            entry = self.state.data.get(self.book_id, {})
            self.record = entry if isinstance(entry, dict) else {}
            self.page, self.offset = self.position(self.record.get("at"))
            self.bookmark = self.position(self.record["mark"]) if "mark" in self.record else None
            self.history.clear()
            self.mode, self.notice, self.zoom, self.pan = "read", "", 1, 0
            self.draw()
        except Exception as error:
            self.fail(error)

    def position(self, point):
        if not isinstance(point, (list, tuple)) or len(point) != 2 or not all(type(n) is int for n in point):
            return 0, 0
        page, offset = point
        if self.doc.pages:
            return min(max(0, page), self.doc.pages-1), 0
        if not 0 <= page < len(self.doc.chapters):
            return 0, 0
        return page, max(0, min(offset, len(self.doc.chapters[page][1])-1))

    def fail(self, error):
        self.mode = "shelf"
        self.doc = None
        self.notice = "Cannot open this book. Check the file, card or DRM."
        print("Books:", str(error)[:140], file=sys.stderr)
        self.draw()

    def save(self):
        if not self.doc:
            return
        self.record["at"] = [self.page, self.offset]
        self.state.data.update({self.book_id: self.record, "dark": self.dark, "size": self.size})
        if not self.state.save():
            self.notice = "Reading position saved for this session only."

    def book(self):
        self.button(10, 8, 72, "‹ Shelf", self.back)
        self.text(96, 28, self.doc.title, 16, INK, True, self.w-417)
        self.button(self.w-310, 8, 70, "Index", self.contents)
        self.button(self.w-234, 8, 62, "Mark", self.mark, self.bookmark == (self.page, self.offset))
        self.button(self.w-166, 8, 50, "Night" if not self.dark else "Day", self.theme)
        self.button(self.w-110, 8, 47, "−", lambda: self.scale(-1))
        self.button(self.w-57, 8, 47, "+", lambda: self.scale(1))
        paper, ink = ("#171e24", "#ebdfc6") if self.dark else ("#f7f1df", "#23282b")
        self.fill(0, 55, self.w, self.h-111, paper)
        if self.doc.pages:
            height = (self.h-115)*self.zoom
            raw = self.doc.render(self.page, self.w-8, height, self.dark)
            image = tk.PhotoImage(data=raw, format="PPM")
            viewport = min(self.h-111, image.height())
            self.max_pan = image.height()-viewport
            self.pan = min(self.max_pan, max(0, self.pan))
            self.image = tk.PhotoImage(width=image.width(), height=viewport)
            self.image.tk.call(str(self.image), "copy", str(image), "-from", 0, self.pan,
                               image.width(), self.pan+viewport)
            self.canvas.create_image(self.w//2, self.h//2, image=self.image)
            label = f"{self.page+1}   /   {self.doc.pages}"
            fraction = (self.page+1)/self.doc.pages
        else:
            heading, body = self.doc.chapters[self.page]
            self.font = self.face(self.size, False, True)
            self.leading = int(self.font.metrics("linespace")*1.27)
            self.rows = max(1, (self.h-139)//self.leading)
            self.column = min(self.w-80, 40*self.size)
            lines, self.following = self.lines(body, self.offset)
            for j, line in enumerate(lines):
                self.canvas.create_text((self.w-self.column)//2, 68+j*self.leading, text=line,
                                        anchor="nw", font=self.font, fill=ink)
            fraction = (self.page+self.following/max(1, len(body)))/len(self.doc.chapters)
            label = f"{int(fraction*100)}%   ·   {heading}"
        self.fill(0, self.h-56, self.w, 56, BG)
        self.fill(0, self.h-56, self.w*fraction, 3, GOLD)
        self.button(10, self.h-47, 72, "‹ Prev", lambda: self.move(-1))
        self.button(self.w-82, self.h-47, 72, "Next ›", lambda: self.move(1), True)
        self.text(self.w//2, self.h-27, label, 14, MUTED, False, self.w-190, "center")

    def lines(self, body, start):
        return page_lines(body, start, self.column, self.rows, self.font.measure)

    def mark(self):
        current = (self.page, self.offset)
        self.bookmark = None if current == self.bookmark else current
        if self.bookmark:
            self.record["mark"] = current
        else:
            self.record.pop("mark", None)
        self.save()
        self.draw()

    def theme(self):
        self.dark = not self.dark
        self.save()
        self.draw()

    def scale(self, direction):
        if self.doc.pages:
            self.zoom = min(3, max(1, self.zoom+direction))
            self.pan = 0
        else:
            self.size = max(16, min(38, self.size+direction*2))
            self.history.clear()
        self.save()
        self.draw()

    def move(self, step):
        if self.mode == "shelf":
            self.selected = max(0, min(len(self.books)-1, self.selected+step))
        elif self.mode == "help":
            return self.choose(self.source+step)
        elif self.mode == "index":
            self.index = max(0, min(len(self.links)-1, self.index+step))
        elif self.doc.pages:
            self.page = max(0, min(self.doc.pages-1, self.page+step))
            self.pan = 0
        else:
            body = self.doc.chapters[self.page][1]
            old = (self.page, self.offset)
            if step > 0:
                if self.following < len(body):
                    self.offset = self.following
                elif self.page+1 < len(self.doc.chapters):
                    self.page += 1
                    self.offset = 0
                if old != (self.page, self.offset):
                    self.history[(self.page, self.offset)] = old
            elif self.history.get(old):
                self.page, self.offset = self.history[old]
            elif self.offset or self.page:
                if self.offset == 0:
                    self.page -= 1
                    body = self.doc.chapters[self.page][1]
                    self.offset = len(body)
                # On a cold resume only reflow the preceding screenful.
                start = max(0, self.offset-self.rows*140)
                starts = []
                while start < self.offset:
                    starts.append(start)
                    _, start = page_lines(body, start, self.column, 1, self.font.measure)
                self.offset = starts[-self.rows] if len(starts) >= self.rows else starts[0]
        if self.mode == "read":
            self.save()
        self.draw()

    def contents(self):
        self.links = []
        if self.bookmark is not None:
            self.links.append(("Saved bookmark", self.bookmark))
        if self.doc.pages:
            self.links += [(f"Page {i+1}", (i, 0)) for i in range(0, self.doc.pages, max(1, self.doc.pages//100))]
        else:
            self.links += [(name, (i, 0)) for i, (name, _) in enumerate(self.doc.chapters)]
        self.index = self.first = 0
        self.mode = "index"
        self.draw()

    def jump(self, i):
        self.page, self.offset = self.links[i][1]
        self.pan = 0
        self.mode = "read"
        self.save()
        self.draw()

    def outline(self):
        self.button(22, 14, 92, "‹  Read", self.back)
        self.text(138, 34, "Contents", 23, INK, True)
        self.first = min(max(self.index-self.visible+1, self.first), self.index)
        for j, (label, _) in enumerate(self.links[self.first:self.first+self.visible]):
            i = self.first+j
            self.button(22, 82+j*60, self.w-44, label, lambda i=i: self.jump(i), i == self.index)
        if len(self.links) > self.visible:
            self.button(self.w-174, 14, 70, "↑", lambda: self.move(-self.visible))
            self.button(self.w-96, 14, 70, "↓", lambda: self.move(self.visible))

    def draw(self):
        self.w, self.h = self.win.winfo_width(), self.win.winfo_height()
        if self.w < 100 or self.h < 100:
            return
        self.visible = max(1, (self.h-160)//68)
        self.canvas.delete("all")
        self.targets.clear()
        if self.mode == "read":
            try:
                self.book()
            except Exception as error:
                self.fail(error)
                return
        elif self.mode == "index":
            self.outline()
        elif self.mode == "help":
            self.guide()
        else:
            self.shelf()
        if self.notice:
            self.text(24, self.h-26, self.notice, 14, GOLD, width=self.w-200)
        elif self.mode == "shelf":
            self.text(24, self.h-26, "A   Read      →   Get books      B   Close", 13, MUTED)

    def tap(self, e):
        if not self.down:
            return
        x, y = self.down
        self.down = None
        dx, dy = e.x-x, e.y-y
        if abs(dx) > 54 and abs(dx) > abs(dy):
            return self.move(-1 if dx > 0 else 1)
        if abs(dy) > 45:
            if self.mode == "read" and self.doc.pages:
                self.pan -= dy
                return self.draw()
            return self.move(-1 if dy > 0 else 1)
        for x1, y1, x2, y2, command in self.targets:
            if x1 <= x <= x2 and y1 <= y <= y2:
                command()
                return
        if self.mode == "read" and 55 <= y < self.h-56:
            self.move(-1 if x < self.w//3 else 1)

    def key(self, key):
        if key in ("Escape", "BackSpace"):
            return self.back()
        if key in ("Return", "space"):
            if self.mode == "shelf":
                return self.open(self.selected) if self.books else self.help()
            if self.mode == "index":
                return self.jump(self.index)
            return self.contents() if self.mode == "read" else self.back()
        if self.mode == "shelf" and key == "Right":
            return self.help()
        if self.mode == "read":
            if key in ("m", "M"):
                return self.mark()
            if key in ("n", "N"):
                return self.theme()
            if key in ("Up", "Down") and self.doc.pages and self.max_pan:
                self.pan += (1 if key == "Down" else -1)*self.h//2
                return self.draw()
            if key in ("Up", "Down", "plus", "minus"):
                return self.scale(1 if key in ("Up", "plus") else -1)
        if key in ("Left", "Up", "Prior", "Right", "Down", "Next"):
            self.move(-1 if key in ("Left", "Up", "Prior") else 1)

    def back(self):
        if self.mode == "shelf":
            return self.close()
        if self.mode == "index":
            self.mode = "read"
        else:
            self.save()
            self.mode = "shelf"
            self.doc = None
            self.refresh()
        self.draw()

    def close(self):
        self.save()
        self.win.destroy()


if __name__ == "__main__":
    root = tk.Tk()
    root.title("Books")
    root.attributes("-fullscreen", True)
    reader = Reader(root)
    root.mainloop()
