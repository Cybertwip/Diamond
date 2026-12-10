#!/usr/bin/python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Alice messaging: persistent SMS inbox and explicit, asynchronous replies."""
import tkinter as tk
import uuid

from touchui import Window, BG, PANEL, FG, MUTED, ACCENT


class Alice(Window):
    def __init__(self):
        super().__init__("Alice")
        self.rows = []
        self.current = None
        self.before = []
        self.page = {}
        self.compose_target = None
        self.draft_generation = 0
        self.pending = None
        self.received_signature = None

        heading = self.card(self.body)
        heading.pack(fill="x", pady=(0,8))
        self.label(heading, "Alice", font=("DejaVu Sans", 20)).pack(side="left", padx=12, pady=6)
        self.label(heading, "SMS", fg=ACCENT).pack(side="left", padx=8)
        self.button(heading, "Contacts", self.contacts).pack(side="left", padx=8)
        self.status_label = self.label(heading, "Waiting for SMS…", fg=MUTED, font=("DejaVu Sans", 10), wraplength=310, justify="right")
        self.status_label.pack(side="right", padx=12)

        content = self.frame(self.body)
        content.pack(fill="both", expand=True)
        left = self.card(content, "Inbox")
        left.pack(side="left", fill="both", expand=False, padx=(0,6))
        list_area = self.frame(left)
        list_area.pack(fill="both", expand=True)
        self.listbox = tk.Listbox(list_area, width=22, bg=PANEL, fg=FG,
                                 selectbackground=ACCENT, selectforeground=BG,
                                 font=("DejaVu Sans", 13), activestyle="none", exportselection=False)
        self.list_scroll(list_area, self.listbox)
        self.listbox.bind("<<ListboxSelect>>", self.select_message)
        paging = self.frame(left)
        paging.pack(fill="x", pady=4)
        self.button(paging, "Latest", self.latest).pack(side="left", fill="x", expand=True)
        self.older_button = self.button(paging, "Older", self.older)
        self.older_button.pack(side="left", fill="x", expand=True)

        right = self.card(content, "Conversation")
        right.pack(side="left", fill="both", expand=True, padx=(6,0))
        self.detail_title = self.label(right, "Select a message", fg=MUTED, anchor="w", font=("DejaVu Sans", 14, "bold"))
        self.detail_title.pack(fill="x")
        self.detail = tk.Text(right, height=3, width=27, wrap="word", bg=PANEL, fg=FG,
                              font=("DejaVu Sans", 13), relief="flat", state="disabled")
        actions = self.frame(right)
        actions.pack(side="top", fill="x")
        self.button(actions, "Reply", self.reply).pack(side="left", padx=2)
        self.more_button = self.button(actions, "More text", self.more_text)
        self.more_button.pack(side="left", padx=2)
        self.button(actions, "New message", self.new_message, tone="primary").pack(side="right", padx=2)

        compose = self.frame(right)

        self.label(compose, "To").pack(side="left", padx=4)
        self.recipient = self.entry(compose)
        self.recipient.pack(side="left", fill="x", expand=True)
        self.editor = tk.Text(right, height=2, width=27, wrap="word", bg=PANEL, fg=FG,
                              insertbackground=FG, font=("DejaVu Sans", 14), relief="flat")
        self.editor.bind("<FocusIn>", lambda _e: self.show_keyboard(self.editor))
        self.send_button = self.button(right, "Send SMS", self.send_message, tone="positive")
        self.send_button.pack(side="bottom", anchor="e")
        self.editor.pack(side="bottom", fill="x", pady=4)
        compose.pack(side="bottom", fill="x", pady=4)
        self.detail.pack(fill="both", expand=True, pady=4, ipadx=5, ipady=5)
        # Neither Return, keyboard Done, focus changes nor polling sends SMS.

    def poll(self):
        if self.active_contacts is not None:
            self.active_contacts.poll()
        else:
            self.request("notifications.snapshot", callback=self.update_snapshot, quiet=True)
        self.root.after(1000, self.poll)

    def contacts(self):
        from contact_ui import ContactsPanel
        if self.active_contacts is None:
            ContactsPanel(self, on_message=self.contact_message,
                          on_call=lambda value: self.request("phone.dial", {"number": value}))

    def contact_message(self, value):
        if self.pending:
            self.message.set("The previous SMS is still completing; your draft is preserved.")
            return
        self.compose_target = None
        self.draft_generation += 1
        self.recipient.delete(0, "end")
        self.recipient.insert(0, value)
        self.message.set("SIM contact selected. Press Send SMS only when your message is ready.")

    def update_snapshot(self, snapshot):
        if snapshot.get("storage_error"):
            label = "Inbox storage needs attention; modem messages are preserved"
        elif snapshot.get("available") and snapshot.get("sms_supported"):
            label = f"SMS · {snapshot.get('unread', 0)} unread"
        else:
            label = "SMS unavailable · saved messages remain readable"
        self.status_label.configure(text=label)
        if self.pending:
            operation = next((op for op in snapshot.get("operations", []) if op.get("id") == self.pending["id"]), None)
            if operation:
                self.finish_send(operation)
            else:
                self.request("notifications.operation", {"request_id": self.pending["id"]},
                             callback=self.finish_then_refresh, quiet=True)
                return
        self.refresh()

    def refresh(self):
        args = {"limit": 20}
        if self.before:
            args["before"] = self.before[-1]
        self.request("inbox.list", args, callback=self.render_page, quiet=True)

    def render_page(self, page):
        self.page = page
        self.older_button.configure(state="normal" if page.get("more") else "disabled")
        rows = page.get("messages", [])
        signature = [(r.get("id"), r.get("unread"), r.get("state"), r.get("text"), r.get("display_name")) for r in rows]
        if signature == self.received_signature:
            return
        self.received_signature = signature
        self.rows = rows
        selected = self.current.get("id") if self.current else None
        self.listbox.delete(0, "end")
        for index, row in enumerate(rows):
            marker = "● " if row.get("unread") else "  "
            label = row.get("display_name") or row.get("number") or "Unknown sender"
            if row.get("direction") == "outgoing":
                label = "To " + label + " · " + row.get("state", "unknown")
            self.listbox.insert("end", marker + label)
            if row.get("id") == selected:
                self.listbox.selection_set(index)

    def latest(self):
        self.before.clear()
        self.refresh()

    def older(self):
        if self.page.get("more"):
            self.before.append(self.page["next_before"])
            self.refresh()

    def select_message(self, _event=None):
        selected = self.listbox.curselection()
        if not selected or selected[0] >= len(self.rows):
            return
        mid = self.rows[selected[0]]["id"]
        self.request("inbox.get", {"id": mid}, callback=lambda result: self.show_message(mid, result))

    def show_message(self, mid, result):
        if result.get("id") != mid:
            return
        self.current = result
        identity = result.get("display_name") or result.get("number") or "Unknown sender"
        self.detail_title.configure(text=identity + " · " + result.get("state", ""))
        self.detail.configure(state="normal")
        self.detail.delete("1.0", "end")
        self.detail.insert("end", result.get("text", ""))
        self.detail.configure(state="disabled")
        self.more_button.configure(state="normal" if result.get("truncated") else "disabled")
        if result.get("unread"):
            self.request("notifications.action", {"action": "read", "id": mid, "request_id": uuid.uuid4().hex}, quiet=True)

    def more_text(self):
        if not self.current or not self.current.get("truncated"):
            return
        mid = self.current["id"]
        def append(result):
            if not self.current or self.current.get("id") != mid:
                return
            self.current.update(truncated=result.get("truncated"), next_offset=result.get("next_offset"))
            self.detail.configure(state="normal")
            self.detail.insert("end", result.get("text", ""))
            self.detail.configure(state="disabled")
            self.more_button.configure(state="normal" if result.get("truncated") else "disabled")
        self.request("inbox.get", {"id": mid, "offset": self.current["next_offset"]}, callback=append, quiet=True)

    def new_message(self):
        self.draft_generation += 1
        self.compose_target = None
        self.recipient.delete(0, "end")
        self.editor.delete("1.0", "end")
        self.recipient.focus_set()
        self.message.set("Compose a new SMS. Send SMS is the only action that sends it.")

    def reply(self):
        if not self.current or self.current.get("direction") != "incoming":
            self.message.set("Select an incoming SMS to reply.")
            return
        if self.editor.get("1.0", "end-1c"):
            self.message.set("Your draft is preserved. Send it or use New message before choosing another reply.")
            return
        self.draft_generation += 1
        self.compose_target = (self.current["id"], self.current["number"])
        self.recipient.delete(0, "end")
        self.recipient.insert(0, self.current["number"])
        self.editor.focus_set()
        self.message.set("Write your reply, then tap Send SMS.")

    def send_message(self):
        if self.pending:
            self.message.set("The previous send is still completing; your draft is preserved.")
            return
        recipient = self.recipient.get()
        body = self.editor.get("1.0", "end-1c")
        rid = uuid.uuid4().hex
        args = {"number": recipient, "text": body, "request_id": rid}
        method = "messages.send"
        if self.compose_target and recipient == self.compose_target[1]:
            method = "notifications.action"
            args = {"action": "reply", "id": self.compose_target[0], "text": body, "request_id": rid}
        draft = {"id": rid, "generation": self.draft_generation, "number": recipient,
                 "text": body, "editor": self.editor}
        def accepted(result):
            if result.get("operation_id") == rid and result.get("accepted") is True:
                self.pending = draft
                self.send_button.configure(state="disabled")
                self.message.set("Sending SMS… Your draft stays until the modem accepts it.")
        if self.request(method, args, callback=accepted):
            self.hide_keyboard()

    def finish_then_refresh(self, operation):
        self.finish_send(operation)
        self.refresh()

    def finish_send(self, operation):
        pending = self.pending
        if not pending or operation.get("id") != pending["id"] or operation.get("state") not in ("succeeded", "failed", "unknown"):
            return
        self.pending = None
        success = operation["state"] == "succeeded"
        if (success and self.draft_generation == pending["generation"] and self.editor is pending["editor"]
                and self.editor.winfo_exists() and self.recipient.get() == pending["number"]
                and self.editor.get("1.0", "end-1c") == pending["text"]):
            self.editor.delete("1.0", "end")
        self.send_button.configure(state="normal", text="Send again" if operation["state"] == "unknown" else "Send SMS")
        self.message.set(operation.get("message", "Send status updated."))


if __name__ == "__main__":
    Alice().run()
