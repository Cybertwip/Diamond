#!/usr/bin/python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
import tkinter as tk
import uuid
from touchui import Window, BG, PANEL, FG, MUTED, ACCENT


class Phone(Window):
    def __init__(self):
        super().__init__("Phone")
        self.phone = {}
        self.pending_sms = None
        self.saved_messages = None
        row = self.card(self.body)
        row.pack(fill="x")
        self.state_label = self.label(row, "Phone", font=("DejaVu Sans", 20, "bold"), anchor="w")
        self.state_label.pack(side="left", fill="x", expand=True)
        self.tabs = {}
        for name in ("Dial", "Messages", "SIM"):
            tab = self.button(row, name, lambda n=name: self.show(n))
            tab.pack(side="left", padx=3)
            self.tabs[name] = tab
        self.button(row, "Contacts", self.contacts).pack(side="left", padx=3)
        self.page = self.frame()
        self.page.pack(fill="both", expand=True, pady=8)
        self.page_name = ""
        self.show("Dial")
        self.status_callback = self.update_status

    def contacts(self):
        from contact_ui import ContactsPanel
        if self.active_contacts is None:
            ContactsPanel(self, on_message=self.contact_message,
                          on_call=lambda value: self.request("phone.dial", {"number": value}))

    def contact_message(self, value):
        if self.page_name != "Messages":
            self.show("Messages")
        self.recipient.delete(0, "end")
        self.recipient.insert(0, value)
        self.message.set("SIM contact selected. Compose your message and press Send explicitly.")

    def show(self, name):
        self.hide_keyboard()
        for child in self.page.winfo_children(): child.destroy()
        self.page_name = name
        for title, tab in self.tabs.items():
            tab.configure(bg="#315e85" if title == name else PANEL)
        if name == "Dial": self.dial_page()
        elif name == "Messages": self.messages_page()
        else: self.sim_page()
        self.render_phone()

    def dial_page(self):
        left = self.card(self.page, "Keypad")
        left.pack(side="left", fill="both", expand=True, padx=(0,6))
        self.number = tk.Entry(left, font=("DejaVu Sans", 24), width=22)
        self.number.pack(fill="x", pady=(2,7), ipady=6)
        keys = self.frame(left)
        keys.pack(fill="both", expand=True)
        for i, chars in enumerate(("123", "456", "789", "*0#")):
            keys.rowconfigure(i, weight=1)
            for j, char in enumerate(chars):
                keys.columnconfigure(j, weight=1)
                self.button(keys, char, lambda c=char: self.dial_key(c), font=("DejaVu Sans", 22), pady=3).grid(row=i,column=j,sticky="nsew",padx=2,pady=2)
        controls = self.frame(left)
        controls.pack(fill="x", pady=4)
        self.button(controls, "+", lambda: self.number.insert("insert", "+")).pack(side="left", padx=2)
        self.button(controls, "⌫", self.delete_digit).pack(side="left", padx=2)
        self.button(controls, "Call", lambda: self.request("phone.dial", {"number": self.number.get()}), tone="positive").pack(side="right", fill="x", expand=True, padx=2)
        right = self.card(self.page, "Calls", "Current and incoming calls")
        right.pack(side="left", fill="both", expand=True, padx=(6,0))
        call_area = self.frame(right)
        call_area.pack(fill="both", expand=True)
        self.call_list = tk.Listbox(call_area, bg=PANEL, fg=FG, selectbackground=ACCENT,
                                   exportselection=False, height=4, width=27, font=("DejaVu Sans",16))
        self.list_scroll(call_area, self.call_list)
        self.call_paths = []
        row = self.frame(right)
        row.pack(fill="x", pady=5)
        self.button(row, "Answer", lambda: self.call_action("answer"), tone="positive").pack(side="left", fill="x", expand=True, padx=2)
        self.button(row, "Hang up", lambda: self.call_action("hangup"), tone="danger").pack(side="left", fill="x", expand=True, padx=2)
        self.voice_note = self.label(right, "", wraplength=360, justify="left", fg=MUTED, font=("DejaVu Sans",12))
        self.voice_note.pack(fill="x", pady=4)

    def delete_digit(self):
        i = self.number.index("insert")
        if i: self.number.delete(i-1,i)

    def dial_key(self, char):
        active = [c for c in self.phone.get("calls", []) if c.get("state") == "active"]
        if len(active) == 1:
            self.request("phone.dtmf", {"path": active[0]["path"], "tone": char})
        else: self.number.insert("insert", char)

    def call_action(self, name):
        indexes = self.call_list.curselection()
        if not indexes and len(self.call_paths) == 1: index = 0
        elif indexes: index = indexes[0]
        else:
            self.message.set("Select a current call.")
            return
        if index < len(self.call_paths):
            self.request("phone."+name, {"path": self.call_paths[index]})

    def messages_page(self):
        left = self.card(self.page, "Messages")
        left.pack(side="left", fill="both", expand=True, padx=(0,6))
        message_area = self.frame(left)
        message_area.pack(fill="both", expand=True)
        self.message_list = tk.Listbox(message_area, bg=PANEL, fg=FG, selectbackground=ACCENT,
                                      exportselection=False, width=30, font=("DejaVu Sans",13))
        self.list_scroll(message_area, self.message_list)
        self.message_list.bind("<<ListboxSelect>>", self.select_message)
        right = self.card(self.page, "Compose")
        right.pack(side="left", fill="both", expand=True, padx=(6,0))
        self.label(right, "Recipient").pack(anchor="w")
        self.recipient = self.entry(right, numeric=True)
        self.recipient.pack(fill="x", pady=4, ipady=5)
        self.body_text = tk.Text(right, height=4, width=28, wrap="word", font=("DejaVu Sans",15))
        self.body_text.pack(fill="both", expand=True, pady=4)
        self.body_text.bind("<FocusIn>", lambda e: self.show_keyboard(self.body_text))
        self.body_text.bind("<Button-1>", lambda e: self.show_keyboard(self.body_text))
        self.button(right, "Send SMS", self.send_message, tone="primary").pack(fill="x", pady=4)
        self.messages = []

    def select_message(self, event=None):
        indexes = self.message_list.curselection()
        if not indexes or indexes[0] >= len(self.messages): return
        item = self.messages[indexes[0]]
        self.recipient.delete(0,"end")
        self.recipient.insert(0,item["number"])
        self.body_text.delete("1.0","end")
        self.body_text.insert("1.0",item["text"])
        self.message.set(f"{item.get('timestamp','')} · Select and replace the text to reply.")

    def send_message(self):
        if getattr(self, "pending_sms", None):
            self.message.set("The previous SMS is still completing; your draft is preserved.")
            return
        args = {"number":self.recipient.get(), "text":self.body_text.get("1.0","end-1c"),
                "request_id": uuid.uuid4().hex}
        editor = self.body_text
        def accepted(result):
            if result.get("accepted") is True and result.get("operation_id") == args["request_id"]:
                self.pending_sms = {**args, "editor": editor}
                self.message.set("Sending SMS… Your draft stays until the modem accepts it.")
        if self.request("messages.send",args,callback=accepted): self.hide_keyboard()

    def sms_outcome(self, result):
        pending = self.pending_sms
        if not pending or result.get("id") != pending["request_id"] or result.get("state") not in ("succeeded", "failed", "unknown"):
            return
        if (result["state"] == "succeeded" and self.page_name == "Messages"
                and self.body_text is pending["editor"] and self.body_text.winfo_exists()
                and self.body_text.get("1.0", "end-1c") == pending["text"]
                and self.recipient.get() == pending["number"]):
            self.body_text.delete("1.0", "end")
        self.pending_sms = None
        self.message.set(result.get("message", "SMS status updated."))

    def update_inbox(self, result):
        self.saved_messages = list(reversed(result.get("messages", [])))
        self.phone["messages"] = self.saved_messages
        self.render_phone()

    def sim_page(self):
        self.sim_status = self.label(self.page, "", anchor="w", justify="left", wraplength=850)
        self.sim_status.pack(fill="x", pady=8)
        self.button(self.page, "Enable modem", lambda: self.request("phone.enable")).pack(anchor="w", pady=8)
        row = self.frame(self.page)
        row.pack(fill="x", pady=8)
        self.pin = self.entry(row, secret=True, numeric=True, width=12)
        self.pin.pack(side="left", padx=5, ipady=8)
        self.button(row, "Unlock SIM with PIN", self.unlock).pack(side="left")
        self.label(self.page, "Use the SIM’s correct PIN. The modem controls retry limits; this app never retries a PIN automatically.",
                   font=("DejaVu Sans",12), fg=MUTED, wraplength=850, justify="left").pack(anchor="w", pady=8)

    def unlock(self):
        if self.request("phone.unlock", {"pin":self.pin.get()}):
            self.pin.delete(0,"end")
            self.hide_keyboard()

    def update_status(self, state):
        self.phone = state.get("phone", {})
        if self.saved_messages is not None:
            self.phone["messages"] = self.saved_messages
        self.render_phone()
        if self.pending_sms:
            self.request("notifications.operation", {"request_id": self.pending_sms["request_id"]},
                         callback=self.sms_outcome, quiet=True)
        elif self.page_name == "Messages":
            self.request("inbox.list", {"limit": 32}, callback=self.update_inbox, quiet=True)

    def render_phone(self):
        p = self.phone
        if not p.get("available"):
            self.state_label.configure(text="Phone  /  No modem", fg=MUTED)
            note = p.get("error","Waiting for modem service…")
        else:
            quality = p.get("signal_percent")
            signal = f"{quality}%" if p.get("signal_recent") and quality is not None else "Signal unknown"
            self.state_label.configure(text=f"{p.get('operator') or 'Phone'} · {p.get('state')} · {signal}", fg=FG)
            note = "Voice service available." if p.get("voice_supported") else "Modem has not exposed voice service."
            if not p.get("audio_route_ready"):
                note += " Host call audio has not been configured; call control alone does not establish two-way audio."
        if self.page_name == "Dial":
            calls = [c for c in p.get("calls",[]) if c["state"] != "terminated"]
            rows = [f"{c.get('display_name') or c['number']} · {c['state']}" for c in calls]
            if tuple(rows) != self.call_list.get(0,"end"):
                self.call_list.delete(0,"end")
                for row in rows: self.call_list.insert("end",row)
            self.call_paths = [c["path"] for c in calls]
            self.voice_note.configure(text=note)
        elif self.page_name == "Messages":
            messages = list(reversed(p.get("messages",[])))
            if messages != self.messages:
                self.messages = messages
                self.message_list.delete(0,"end")
                for item in messages:
                    self.message_list.insert("end",(item.get("display_name") or item["number"])+" · "+item["text"].replace("\n"," ")[:65])
        else:
            enabled = ", ".join(p.get("capability_names", [])) or "Unknown"
            supported = ", ".join(p.get("supported_capability_names", [])) or "Unknown"
            features = " / ".join(label + (": yes" if p.get(key) else ": not exposed") for label,key in
                                  (("Voice","voice_supported"),("SMS","sms_supported"),("Data","data_supported"))) if p.get("available") else "Capabilities unavailable"
            self.sim_status.configure(text=note+f"\n{p.get('manufacturer','')} {p.get('model','')}\n"
                f"SIM: {'Present' if p.get('sim_present') else 'Not reported'} · Lock: {p.get('unlock_required','unknown')}\n"
                f"Network: {p.get('state','unavailable')} · Registration: {p.get('registration_state','unknown')}\n"
                f"Active: {enabled} · Supported: {supported}\n{features}")


if __name__ == "__main__":
    Phone().run()
