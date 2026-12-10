# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Small native touchscreen UI shared by Phone, Wi-Fi and Alice.

The Diamond compositor supplies the Back control outside this window. No client
changes VT, framebuffer, orientation, device privileges or charging registers.
"""
import json
import queue
import threading
import tkinter as tk

BG, PANEL, FG, MUTED, ACCENT, ERROR = "#111319", "#262c36", "#f3f6fb", "#a8b6c7", "#79e9c4", "#ffad9d"
CARD, BORDER, PRIMARY, POSITIVE, DANGER = "#1b2029", "#333d4a", "#315e85", "#237459", "#85434b"
LETTER_ROWS = ("1234567890", "qwertyuiop", "asdfghjkl", "zxcvbnm@.-")
SYMBOL_ROWS = ("!@#$%^&*()", "-_=+[]{}\\|", ";:'\",.<>/?", "`~")


class Client:
    def __init__(self):
        self.bus = None

    def request(self, method, args):
        if method.startswith(("notifications.", "inbox.", "messages.", "contacts.")):
            from notifications import client_request
            return client_request(method, args)
        import dbus
        try:
            if self.bus is None:
                self.bus = dbus.SystemBus()
            owner = str(self.bus.get_name_owner("org.diamond.Services1"))
            obj = self.bus.get_object(owner, "/org/diamond/Services1", introspect=False)
        except dbus.DBusException:
            self.bus = None
            raise RuntimeError("Device services are starting or unavailable. See Diagnostics / diamond-services.log.") from None
        try:
            response = obj.get_dbus_method("Request", "org.diamond.Services1")(
                method, json.dumps(args), timeout=60)
        except dbus.DBusException:
            # The owner may exit between lookup and dispatch. Do not display
            # raw transport errors or retry a call/SMS whose outcome is unknown.
            self.bus = None
            raise RuntimeError("Device service disconnected. Check the current status before retrying.") from None
        if len(response) > 512 * 1024:
            raise RuntimeError("Device response exceeds the limit.")
        data = json.loads(response)
        if not data.get("ok"):
            raise RuntimeError(data.get("error", "Device operation failed."))
        return data["result"]


class Window:
    def __init__(self, title):
        self.root = tk.Tk(className="Diamond")
        self.root.title(title)
        self.root.configure(bg=BG)
        self.root.overrideredirect(True)
        self.root.geometry(f"{self.root.winfo_screenwidth()}x{self.root.winfo_screenheight()}+0+0")
        self.root.option_add("*Font", ("DejaVu Sans", 16))
        self.root.option_add("*Button.relief", "flat")
        self.root.option_add("*Button.borderWidth", 0)
        self.root.option_add("*Button.highlightThickness", 0)
        self.root.option_add("*Button.background", PANEL)
        self.root.option_add("*Button.foreground", FG)
        self.root.option_add("*Button.activeBackground", ACCENT)
        self.root.option_add("*Button.activeForeground", BG)
        self.root.option_add("*Entry.background", PANEL)
        self.root.option_add("*Entry.foreground", FG)
        self.root.option_add("*Entry.insertBackground", FG)
        self.root.option_add("*Entry.relief", "flat")
        self.root.option_add("*Entry.borderWidth", 0)
        self.root.option_add("*Listbox.relief", "flat")
        self.root.option_add("*Listbox.borderWidth", 0)
        self.root.option_add("*Listbox.highlightThickness", 0)
        self.root.option_add("*Listbox.selectBorderWidth", 0)
        self.root.option_add("*Text.borderWidth", 0)
        self.root.option_add("*Text.highlightThickness", 0)
        self.root.option_add("*Text.background", PANEL)
        self.root.option_add("*Text.foreground", FG)
        self.message = tk.StringVar(value="Connecting to device services…")
        self.message_label = tk.Label(self.root, textvariable=self.message, bg=BG, fg=MUTED,
                                      anchor="w", font=("DejaVu Sans", 12), wraplength=max(300, self.root.winfo_screenwidth()-28))
        self.message_label.pack(side="bottom", fill="x", padx=14, pady=5)
        self.keyboard = tk.Frame(self.root, bg=BG)
        self.body = tk.Frame(self.root, bg=BG)
        self.body.pack(fill="both", expand=True, padx=12, pady=8)
        self.focused = None
        self.upper = False
        self.symbols = False
        self.jobs, self.results = queue.Queue(maxsize=1), queue.Queue()
        self.busy = False
        self.client = Client()
        threading.Thread(target=self.worker, daemon=True, name="device-api").start()
        self._closed = False
        self._drain_job = self.root.after(80, self.drain)
        self.status_callback = lambda state: None
        self.active_contacts = None
        self._poll_job = self.root.after(100, self.poll)
        self.root.bind("<Destroy>", self._cancel_window_jobs, add="+")
        self.draw_keyboard()

    def _cancel_window_jobs(self, event):
        if event.widget is not self.root:
            return
        self._closed = True
        for attribute in ("_drain_job", "_poll_job"):
            job = getattr(self, attribute, None)
            if job is not None:
                try:
                    self.root.after_cancel(job)
                except tk.TclError:
                    pass
                setattr(self, attribute, None)

    def frame(self, parent=None):
        parent = parent or self.body
        return tk.Frame(parent, bg=parent.cget("bg"))

    def card(self, parent, title=None, subtitle=None):
        outer = tk.Frame(parent, bg=CARD, highlightbackground=BORDER, highlightthickness=1,
                         padx=14, pady=10)
        if title:
            self.label(outer, title, font=("DejaVu Sans", 16, "bold"), anchor="w").pack(fill="x", pady=(0, 4))
        if subtitle:
            self.label(outer, subtitle, font=("DejaVu Sans", 10), fg=MUTED, anchor="w").pack(fill="x", pady=(0, 8))
        return outer

    def list_scroll(self, parent, widget):
        bar = tk.Scrollbar(parent, orient="vertical", command=widget.yview, bg=CARD,
                           troughcolor=BG, relief="flat", width=16, highlightthickness=0)
        widget.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        widget.pack(side="left", fill="both", expand=True)

    def label(self, parent, text="", **kwargs):
        kwargs.setdefault("bg", parent.cget("bg"))
        kwargs.setdefault("fg", FG)
        return tk.Label(parent, text=text, **kwargs)

    def button(self, parent, label, command, **kwargs):
        tone = kwargs.pop("tone", "normal")
        color = {"primary": PRIMARY, "positive": POSITIVE, "danger": DANGER}.get(tone, PANEL)
        kwargs.setdefault("padx", 12)
        kwargs.setdefault("pady", 7)
        kwargs.setdefault("bg", color)
        kwargs.setdefault("fg", FG)
        kwargs.setdefault("activebackground", ACCENT)
        kwargs.setdefault("activeforeground", BG)
        kwargs.setdefault("disabledforeground", MUTED)
        kwargs.setdefault("font", ("DejaVu Sans", 13, "bold"))
        return tk.Button(parent, text=label, command=command, **kwargs)

    def entry(self, parent, *, secret=False, numeric=False, **kwargs):
        entry = tk.Entry(parent, show="•" if secret else "", **kwargs)
        entry.bind("<FocusIn>", lambda event: self.show_keyboard(entry, numeric))
        entry.bind("<Button-1>", lambda event: self.show_keyboard(entry, numeric))
        return entry

    def show_keyboard(self, widget, numeric=False):
        self.focused = widget
        self.keyboard.pack(side="bottom", fill="x", before=self.body)
        self.draw_keyboard(numeric)

    def hide_keyboard(self):
        self.keyboard.pack_forget()
        self.focused = None

    def key(self, value):
        w = self.focused
        if w is None or not w.winfo_exists():
            return
        if value == "⌫":
            try:
                if isinstance(w, tk.Text): w.delete("insert-1c", "insert")
                else:
                    i = w.index("insert")
                    if i: w.delete(i-1, i)
            except tk.TclError: pass
        elif value == "Done":
            self.hide_keyboard()
        elif value == "⇧":
            self.upper = not self.upper
            self.draw_keyboard()
        elif value in ("Symbols", "ABC"):
            self.symbols = value == "Symbols"
            self.draw_keyboard()
        else:
            w.insert("insert", " " if value == "Space" else value)

    def draw_keyboard(self, numeric=False):
        for child in self.keyboard.winfo_children(): child.destroy()
        rows = ["1234567890", "+*#"] if numeric else (SYMBOL_ROWS if self.symbols else LETTER_ROWS)
        for line in rows:
            row = self.frame(self.keyboard)
            row.pack(fill="x", pady=1)
            for char in (line.upper() if self.upper else line):
                self.button(row, char, lambda c=char: self.key(c), pady=4).pack(side="left", expand=True, fill="x", padx=1)
        row = self.frame(self.keyboard)
        row.pack(fill="x", pady=2)
        for label in (("⌫", "Done") if numeric else ("⇧", "ABC" if self.symbols else "Symbols", "Space", "⌫", "Done")):
            self.button(row, label, lambda c=label: self.key(c), pady=4).pack(side="left", expand=True, fill="x", padx=1)

    def worker(self):
        while True:
            method, args, callback, quiet = self.jobs.get()
            try:
                self.results.put((self.client.request(method, args), None, callback, quiet))
            except Exception as e:
                self.results.put((None, str(e)[:512], callback, quiet))

    def request(self, method, args=None, callback=None, quiet=False):
        if self.busy:
            if not quiet: self.message.set("The previous device request is still completing.")
            return False
        self.busy = True
        if not quiet:
            self.message_label.configure(fg=MUTED)
            self.message.set("Waiting for the device…")
        self.jobs.put_nowait((method, args or {}, callback, quiet))
        return True

    def drain(self):
        try:
            while True:
                result, error, callback, quiet = self.results.get_nowait()
                self.busy = False
                if error:
                    self.message_label.configure(fg=ERROR)
                    self.message.set(error)
                else:
                    if not quiet:
                        self.message_label.configure(fg=MUTED)
                        self.message.set(result.get("message", "Device request completed."))
                    if callback:
                        try:
                            callback(result)
                        except Exception as e:
                            self.message_label.configure(fg=ERROR)
                            self.message.set("Device request completed; view update failed: " + str(e)[:200])
        except queue.Empty:
            pass
        finally:
            # A delayed response can outlive the page which initiated it.
            # Never lose all subsequent results because that widget vanished.
            if not getattr(self, "_closed", False):
                try: self._drain_job = self.root.after(80, self.drain)
                except tk.TclError: pass

    def poll(self):
        if self.active_contacts is not None:
            self.active_contacts.poll()
        else:
            self.request("status", callback=self.status_callback, quiet=True)
        if not self._closed:
            self._poll_job = self.root.after(3000, self.poll)

    def run(self):
        self.root.mainloop()
