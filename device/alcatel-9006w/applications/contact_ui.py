# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Phone/Alice SIM contact picker. All device work stays in the broker."""
import tkinter as tk
import uuid

from touchui import PANEL, FG, ACCENT, MUTED


class ContactsPanel:
    def __init__(self, window, *, on_message, on_call):
        self.window, self.on_message, self.on_call = window, on_message, on_call
        self.snapshot, self.rows, self.pending, self.preview_id = {}, [], None, None
        self.offset, self.mode, self.editor_request = 0, "list", None
        window.hide_keyboard()
        self.frame = window.frame(window.body)
        self.frame.place(x=0, y=0, relwidth=1, relheight=1)
        self.frame.lift()
        header = window.frame(self.frame)
        header.pack(fill="x")
        window.label(header, "SIM contacts", font=("DejaVu Sans", 19, "bold")).pack(side="left", padx=4)
        for label, callback in (("Contacts", lambda: self.show("list")), ("New", lambda: self.show("edit")),
                                ("SD card", lambda: self.show("transfer")), ("Close", self.close)):
            window.button(header, label, callback).pack(side="left", padx=3)
        self.status = window.label(self.frame, "Waiting for the SIM contact service…", fg=MUTED,
                                   wraplength=900, justify="left", font=("DejaVu Sans", 12))
        self.status.pack(fill="x", pady=5)
        self.page = window.frame(self.frame)
        self.page.pack(fill="both", expand=True)
        window.active_contacts = self
        self.show("list")
        self.poll()

    def alive(self):
        return self.window.active_contacts is self and self.frame.winfo_exists()

    def request(self, method, args=None, callback=None, quiet=True):
        def complete(result):
            if self.alive() and callback:
                callback(result)
        return self.window.request(method, args, callback=complete, quiet=quiet)

    def close(self):
        self.window.hide_keyboard()
        self.window.active_contacts = None
        self.frame.destroy()

    def show(self, mode):
        self.window.hide_keyboard()
        self.mode = mode
        for child in self.page.winfo_children():
            child.destroy()
        window = self.window
        if mode == "list":
            self.listbox = tk.Listbox(self.page, bg=PANEL, fg=FG, selectbackground=ACCENT,
                                     font=("DejaVu Sans", 16), exportselection=False)
            self.listbox.pack(fill="both", expand=True)
            buttons = window.frame(self.page)
            buttons.pack(fill="x", pady=4)
            for label, callback in (("Previous", lambda: self.move(-32)), ("Next", lambda: self.move(32)),
                                    ("Refresh", lambda: self.action("refresh")),
                                    ("Message", lambda: self.choose(False)), ("Call", lambda: self.choose(True))):
                window.button(buttons, label, callback).pack(side="left", fill="x", expand=True, padx=3)
        elif mode == "edit":
            window.label(self.page, "New contact · saved only on the SIM", fg=MUTED).pack(anchor="w", pady=8)
            window.label(self.page, "Name").pack(anchor="w")
            self.name = window.entry(self.page)
            self.name.pack(fill="x", pady=4, ipady=5)
            window.label(self.page, "Number").pack(anchor="w")
            self.number = window.entry(self.page, numeric=True)
            self.number.pack(fill="x", pady=4, ipady=5)
            window.button(self.page, "Save on SIM", self.add).pack(anchor="e", pady=8)
        else:
            window.label(self.page, "Only a removable SD card is accepted. Put UTF-8 vCards in .Diamond-contacts on the SD card.",
                         fg=MUTED, font=("DejaVu Sans", 12), wraplength=900, justify="left").pack(fill="x", pady=8)
            self.sd_listbox = tk.Listbox(self.page, bg=PANEL, fg=FG, selectbackground=ACCENT,
                                        font=("DejaVu Sans", 14), exportselection=False)
            self.sd_listbox.pack(fill="both", expand=True)
            buttons = window.frame(self.page)
            buttons.pack(fill="x", pady=6)
            window.button(buttons, "Refresh SD", lambda: self.action("sd_list")).pack(side="left", padx=4)
            window.button(buttons, "Preview selected", self.preview).pack(side="left", padx=4)
            self.import_button = window.button(buttons, "Import preview to SIM", self.import_confirmed)
            self.import_button.pack(side="left", padx=4)
            window.button(buttons, "Export SIM to SD", lambda: self.action("export")).pack(side="left", padx=4)
        self.render()

    def poll(self):
        self.request("contacts.snapshot", callback=self.update)

    def update(self, snapshot):
        if snapshot.get("sim_token") != self.snapshot.get("sim_token"):
            self.preview_id = None
            self.rows, self.offset = [], 0
        self.snapshot = snapshot
        if self.pending:
            self.request("contacts.operation", {"request_id": self.pending}, callback=self.completed)
            return
        self.render()
        if self.mode == "list":
            self.request("contacts.list", {"offset": self.offset, "limit": 32}, callback=self.list_result)

    def render(self):
        if not self.alive():
            return
        self.status.configure(text=self.snapshot.get("status", "Waiting for SIM contacts…"))
        if self.mode == "list":
            old = tuple(self.listbox.get(0, "end"))
            rows = tuple((row.get("name") or "Unnamed") + "  ·  " +
                         (row.get("number") if row.get("callable") else "Unsupported extended number") for row in self.rows)
            if old != rows:
                self.listbox.delete(0, "end")
                for row in rows:
                    self.listbox.insert("end", row)
        elif self.mode == "transfer":
            self.status.configure(text=self.snapshot.get("sd_status", "Insert an SD card."))
            files = tuple(self.snapshot.get("sd_files", []))
            if tuple(self.sd_listbox.get(0, "end")) != files:
                self.sd_listbox.delete(0, "end")
                for name in files:
                    self.sd_listbox.insert("end", name)
            self.import_button.configure(state="normal" if self.preview_id and not self.pending else "disabled")

    def list_result(self, result):
        if result.get("sim_token") != self.snapshot.get("sim_token"):
            return
        self.rows = result.get("entries", [])
        self.more = result.get("more", False)
        self.render()

    def move(self, step):
        if step > 0 and not getattr(self, "more", False):
            return
        self.offset = max(0, self.offset + step)
        self.poll()

    def choose(self, call):
        selected = self.listbox.curselection()
        if not selected or selected[0] >= len(self.rows):
            self.window.message.set("Select a SIM contact.")
            return
        row = self.rows[selected[0]]
        if not row.get("callable"):
            self.window.message.set("That SIM entry uses an unsupported extended number; it will not be dialled partially.")
            return
        value = row["number"]
        self.close()
        (self.on_call if call else self.on_message)(value)

    def action(self, action, **args):
        if self.pending:
            self.window.message.set("The previous SIM contact action is still completing.")
            return
        rid = uuid.uuid4().hex
        request = {"action": action, "request_id": rid, "sim_token": self.snapshot.get("sim_token", ""), **args}
        edit = (self.name, self.number, self.name.get(), self.number.get()) if action == "add" and self.mode == "edit" else None
        def accepted(result):
            if result.get("accepted") and result.get("operation_id") == rid:
                self.pending = rid
                self.editor_request = edit
                if action == "import":
                    self.preview_id = None
                self.window.message.set("Contact operation queued; nothing is resent automatically.")
                self.window.hide_keyboard()
                self.render()
        self.request("contacts.action", request, callback=accepted, quiet=False)

    def add(self):
        if not self.snapshot.get("can_add"):
            self.window.message.set("This SIM phonebook is read-only in this release.")
            return
        self.action("add", name=self.name.get(), number=self.number.get())

    def preview(self):
        selected = self.sd_listbox.curselection()
        if not selected:
            self.window.message.set("Select an SD vCard to preview.")
            return
        self.preview_id = None
        self.action("import_preview", file_name=self.sd_listbox.get(selected[0]))

    def import_confirmed(self):
        if self.preview_id:
            self.action("import", preview_id=self.preview_id)

    def completed(self, operation):
        if operation.get("id") != self.pending:
            return
        if operation.get("state") not in ("succeeded", "failed", "unknown"):
            self.window.message.set(operation.get("message", "SIM contact operation in progress…"))
            return
        self.pending = None
        self.window.message.set(operation.get("message", "SIM contact operation completed."))
        if operation.get("state") == "succeeded":
            if operation.get("preview_id") and operation.get("count", 0) > 0:
                self.preview_id = operation["preview_id"]
            edit = self.editor_request
            if edit and self.mode == "edit" and edit[0] is self.name and edit[1] is self.number:
                if self.name.get() == edit[2] and self.number.get() == edit[3]:
                    self.name.delete(0, "end"); self.number.delete(0, "end")
        self.editor_request = None
        self.poll()
