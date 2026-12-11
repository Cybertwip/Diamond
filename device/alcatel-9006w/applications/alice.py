#!/usr/bin/python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Alice messaging: persistent SMS inbox and explicit, asynchronous replies."""
import tkinter as tk
import uuid

from comms_ui import (CommsWindow, CARD, PANEL, FG, MUTED, ACCENT, ALICE,
                      face, timestamp, short, BubbleHistory, ScreenDeck)


class Alice(CommsWindow):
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

        self.selected_request = None
        self.threads = []
        heading=self.app_header(self.body,"Alice","MESSAGES & CONVERSATIONS","message",ALICE)
        self.status_label=self.header_status(heading,"Connecting…",ALICE)
        nav=self.command_strip(self.body)
        tab_group=self.frame(nav);tab_group.pack(side="left",fill="x",expand=True)
        self.inbox_button=self.button(tab_group,"Inbox",self.open_inbox,glyph="inbox",height=44,
                                     selected=True)
        self.inbox_button.pack(side="left",fill="x",expand=True,padx=(0,5))
        self.contacts_button=self.button(tab_group,"Contacts",self.contacts,height=44)
        self.contacts_button.pack(side="left",fill="x",expand=True,padx=(0,6))
        self.button(nav,"New message",self.new_message,tone="primary",height=44).pack(side="right")

        self.deck=ScreenDeck(self.body);self.deck.pack(fill="both",expand=True)
        left=self.card(self.deck.add("inbox"));left.pack(fill="both",expand=True)
        inbox_header=self.frame(left);inbox_header.pack(fill="x",pady=(0,7))
        self.section_title(inbox_header,"Inbox","SMS CONVERSATIONS",accent=ALICE).pack(
            side="left",fill="x",expand=True)
        self.inbox_summary=self.label(inbox_header,"",font=face(12,True),fg=MUTED)
        self.inbox_summary.pack(side="right",padx=(8,0))
        paging=self.frame(left);paging.pack(side="bottom",fill="x",pady=(7,0))
        self.latest_button=self.button(paging,"Latest",self.latest,height=42)
        self.latest_button.pack(side="left",fill="x",expand=True,padx=(0,4))
        self.latest_button.configure(state="disabled")
        self.older_button=self.button(paging,"Older messages",self.older,glyph="left",height=42)
        self.older_button.pack(side="left",fill="x",expand=True,padx=(4,0))
        self.older_button.configure(state="disabled")
        self.listbox=self.card_list(left,empty="No conversations yet. Start a new SMS to get in touch.",
                                    on_select=self.select_message,row_height=68,activate_on_step=False)
        self.listbox.pack(fill="both",expand=True)

        right=self.card(self.deck.add("conversation"));right.pack(fill="both",expand=True)
        info=self.frame(right);info.pack(fill="x",pady=(0,7))
        detail_labels=self.frame(info);detail_labels.pack(side="left",fill="x",expand=True)
        self.detail_title=self.label(detail_labels,"Conversation",font=face(20,True),anchor="w",
                                     width=1)
        self.detail_title.pack(fill="x")
        self.context_label=self.label(detail_labels,"",font=face(12),fg=ALICE,anchor="w",width=1)
        self.context_label.pack(fill="x",pady=(2,0))
        self.more_button=self.button(info,"More text",self.more_text,height=42)
        self.more_button.pack(side="right",padx=(4,0));self.more_button.configure(state="disabled")
        self.reply_button=self.button(info,"Reply",self.reply,height=42)
        self.reply_button.pack(side="right",padx=(4,0));self.reply_button.configure(state="disabled")

        compose=self.frame(right);compose.pack(side="bottom",fill="x",pady=(5,0))
        compose.columnconfigure(0,weight=1)
        self.recipient=self.entry(compose,numeric=True,width=1)
        # New-message recipients are editable; existing conversations lock their destination.
        self.recipient_label=self.label(compose,"To",font=face(12,True),fg=MUTED);self.recipient_label.grid(row=0,column=0,sticky="w")
        self.recipient.grid(row=1,column=0,columnspan=2,sticky="ew",pady=(2,5),ipady=5)
        self.editor=tk.Text(compose,height=2,width=1,wrap="word",bg=PANEL,fg=FG,
                            insertbackground=ACCENT,font=face(15),padx=10,pady=8,relief="flat")
        self.editor.grid(row=2,column=0,sticky="nsew",padx=(0,9))
        actions=self.frame(compose);actions.grid(row=2,column=1,sticky="se")
        self.compose_count=self.label(actions,"0 characters",font=face(11,True),fg=MUTED)
        self.compose_count.pack(anchor="e",pady=(0,2))
        self.editor.bind("<FocusIn>",lambda e:self.show_keyboard(self.editor))
        self.editor.bind("<Button-1>",lambda e:self.show_keyboard(self.editor))
        self.send_button=self.button(actions,"Send SMS",self.send_message,tone="positive",height=46)
        self.send_button.pack(fill="x")
        self.track_editor(self.editor,self.update_compose_count)
        history=self.frame(right);history.pack(fill="both",expand=True)
        self.detail=BubbleHistory(history)
        bar=tk.Scrollbar(history,command=self.detail.yview,width=12,relief="flat",bg=PANEL,troughcolor=CARD)
        self.detail.configure(yscrollcommand=bar.set)
        bar.pack(side="right",fill="y");self.detail.pack(side="left",fill="both",expand=True)
        self.deck.show("inbox",animate=False)
        # Sending remains an explicit action; Return and keyboard Done do not send.

    def update_compose_count(self):
        count=len(self.editor.get("1.0","end-1c"))
        self.compose_count.configure(text=f"{count} character"+("" if count==1 else "s"))

    def back_view(self):
        if self.deck.current=="conversation":self.open_inbox()

    def open_inbox(self):
        self.selected_request=None
        self.hide_keyboard();self.deck.show("inbox",back=True)
        self.inbox_button.set_selected(True)

    def open_conversation(self):
        self.hide_keyboard();self.deck.show("conversation")
        self.inbox_button.set_selected(False)

    def set_recipient(self,number,editing):
        self.recipient.configure(state="normal")
        self.recipient.delete(0,"end");self.recipient.insert(0,number)
        if editing:
            self.recipient_label.grid();self.recipient.grid()
        else:
            # The address is shown in the conversation header. Keep the actual
            # recipient locked to the selected conversation (never retarget a draft).
            self.recipient.configure(state="readonly")
            self.recipient_label.grid_remove();self.recipient.grid_remove()

    def draft_conflicts(self,number):
        if self.pending or (self.editor.get("1.0","end-1c") and self.recipient.get()!=number):
            self.open_conversation()
            self.message.set("Finish your existing SMS draft before changing recipient.")
            return True
        return False


    def poll(self):
        if self.active_contacts is not None:
            self.active_contacts.poll()
        else:
            self.request("notifications.snapshot", callback=self.update_snapshot, quiet=True)
        if not self._closed:
            self._poll_job = self.root.after(1000, self.poll)

    def contacts(self):
        from contact_ui import ContactsPanel
        if self.active_contacts is None:
            ContactsPanel(self, on_message=self.contact_message,
                          on_call=lambda value: self.request("phone.dial", {"number": value}))

    def contact_message(self, value):
        if self.draft_conflicts(value):return
        self.open_conversation()
        self.current=None;self.compose_target=None;self.draft_generation+=1
        self.detail_title.configure(text="New message")
        self.context_label.configure(text="SMS · SIM contact")
        self.detail.set_messages([])
        self.more_button.configure(state="disabled");self.reply_button.configure(state="disabled")
        self.set_recipient(value,True)
        self.message.set("SIM contact selected. Tap Send SMS only when your message is ready.")

    def update_snapshot(self, snapshot):
        if self.message.get() == "Connecting to device services…":
            self.message.set("Choose a conversation, or start with New message.")
        if snapshot.get("storage_error"):
            label, color = "Inbox storage needs attention", "#ffb4a5"
        elif snapshot.get("available") and snapshot.get("sms_supported"):
            label, color = f"SMS · {snapshot.get('unread', 0)} unread", ALICE
        else:
            label, color = "Offline · saved SMS available", MUTED
        self.status_label.configure(text=label,fg=color)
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

    def render_page(self,page):
        self.page=page
        self.older_button.configure(state="normal" if page.get("more") and page.get("next_before") else "disabled")
        self.latest_button.configure(state="normal" if self.before else "disabled")
        rows=page.get("messages",[])
        signature=[(r.get("id"),r.get("number"),r.get("unread"),r.get("state"),
                    r.get("text"),r.get("display_name"),r.get("timestamp"),r.get("direction"))
                   for r in rows]
        if signature==self.received_signature:return
        self.received_signature=signature;self.rows=rows
        # Exact number matching only; never merge unrelated senders by name.
        groups={}
        for row in rows:
            key=row.get("number") or ("unknown:"+str(row.get("id")))
            groups.setdefault(key,[]).append(row)
        self.threads=list(groups.items())
        count=len(self.threads)
        self.inbox_summary.configure(text=f"{count} conversation"+("" if count==1 else "s"))
        cards=[]
        for key,entries in self.threads:
            newest=entries[0]
            cards.append({"id":key,"title":newest.get("display_name") or newest.get("number") or "Unknown sender",
                          "subtitle":("You: " if newest.get("direction")=="outgoing" else "")+newest.get("text",""),
                          "meta":timestamp(newest.get("timestamp")),"unread":any(r.get("unread") for r in entries),"icon":"message"})
        self.listbox.set_rows(cards)
        if self.current:
            # Refresh visible previews without clearing any unsent draft.
            self.render_conversation(preserve_scroll=True)

    def latest(self):
        if self.busy:return
        self.before.clear();self.refresh()

    def older(self):
        if not self.busy and self.page.get("more") and self.page.get("next_before"):
            self.before.append(self.page["next_before"]);self.refresh()

    def select_message(self,_event=None):
        selected=self.listbox.curselection()
        if not selected or selected[0]>=len(self.threads):return
        key,entries=self.threads[selected[0]]
        if self.draft_conflicts(entries[0].get("number","")):return
        mid=entries[0]["id"]
        def loaded(result):
            if self.selected_request==mid:self.show_message(mid,result)
        previous=self.selected_request
        self.selected_request=mid
        if not self.request("inbox.get",{"id":mid},callback=loaded):
            self.selected_request=previous
            if self.current:
                # A background refresh may be in flight; keep visible selection consistent.
                for i,(candidate,_) in enumerate(self.threads):
                    if candidate==self.thread_key(self.current):self.listbox.selection_set(i);break

    @staticmethod
    def thread_key(row):
        return row.get("number") or ("unknown:"+str(row.get("id")))

    def render_conversation(self,preserve_scroll=False):
        if not self.current:return
        key=self.thread_key(self.current)
        same=[r for r in self.rows if self.thread_key(r)==key and r.get("id")!=self.current.get("id")]
        same.append(self.current);same.sort(key=lambda r:r.get("sequence",0))
        self.detail.set_messages(same,preserve=preserve_scroll)

    def show_message(self,mid,result):
        if result.get("id")!=mid:return
        if self.draft_conflicts(result.get("number","")):return
        self.open_conversation()
        self.current=dict(result)
        identity=result.get("display_name") or result.get("number") or "Unknown sender"
        self.detail_title.configure(text=short(identity,42))
        self.context_label.configure(text=(result.get("number") or "Unknown sender")+"  ·  SMS")
        self.render_conversation()
        self.more_button.configure(state="normal" if result.get("truncated") else "disabled")
        self.reply_button.configure(state="normal" if result.get("direction")=="incoming" and result.get("number") else "disabled")
        if not self.pending and not self.editor.get("1.0","end-1c"):
            self.draft_generation+=1
            self.compose_target=(mid,result["number"]) if result.get("direction")=="incoming" and result.get("number") else None
            self.set_recipient(result.get("number",""),False)
        if result.get("unread"):
            self.request("notifications.action",{"action":"read","id":mid,"request_id":uuid.uuid4().hex},quiet=True)

    def more_text(self):
        if not self.current or not self.current.get("truncated"):return
        mid=self.current["id"]
        def append(result):
            if not self.current or self.current.get("id")!=mid or result.get("id")!=mid:return
            self.current["text"]+=result.get("text","")
            self.current.update(truncated=result.get("truncated"),next_offset=result.get("next_offset"))
            self.render_conversation()
            self.more_button.configure(state="normal" if result.get("truncated") else "disabled")
        self.request("inbox.get",{"id":mid,"offset":self.current["next_offset"]},callback=append,quiet=True)

    def new_message(self):
        self.selected_request=None
        self.open_conversation()
        if self.pending or self.editor.get("1.0","end-1c"):
            self.message.set("Your existing draft is preserved. Finish it before starting a new message.")
            return
        self.draft_generation+=1;self.compose_target=None;self.current=None
        self.detail_title.configure(text="New message")
        self.context_label.configure(text="SMS · enter a recipient")
        self.more_button.configure(state="disabled");self.reply_button.configure(state="disabled")
        self.detail.set_messages([]);self.set_recipient("",True)
        self.recipient.focus_set();self.show_keyboard(self.recipient,numeric=True)
        self.message.set("Compose a new SMS. Tap Send SMS when ready.")

    def reply(self):
        if not self.current or self.current.get("direction") != "incoming" or not self.current.get("number"):
            self.message.set("Select an incoming SMS with a reply address.")
            return
        if self.editor.get("1.0", "end-1c"):
            self.message.set("Your draft is still here. Finish it before starting another reply.")
            return
        self.draft_generation += 1
        self.compose_target = (self.current["id"], self.current["number"])
        self.set_recipient(self.current["number"],False)
        self.editor.focus_set()
        self.show_keyboard(self.editor)
        self.message.set("Write your reply, then tap Send SMS.")

    def send_message(self):
        if self.pending:
            self.message.set("The previous send is still completing; your draft is preserved.")
            return
        recipient_text = self.recipient.get()
        recipient = recipient_text.strip()
        body = self.editor.get("1.0", "end-1c")
        if not recipient or not body.strip():
            self.message.set("Enter both a recipient and a message.")
            return
        rid = uuid.uuid4().hex
        args = {"number": recipient, "text": body, "request_id": rid}
        method = "messages.send"
        if self.compose_target and recipient == self.compose_target[1]:
            method = "notifications.action"
            args = {"action": "reply", "id": self.compose_target[0], "text": body, "request_id": rid}
        draft = {"id": rid, "generation": self.draft_generation, "number": recipient,
                 "text": body, "recipient_text": recipient_text, "editor": self.editor}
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
                and self.editor.winfo_exists() and self.recipient.get() == pending.get("recipient_text", pending["number"])
                and self.editor.get("1.0", "end-1c") == pending["text"]):
            self.editor.delete("1.0", "end")
        self.send_button.configure(state="normal", text="Send again" if operation["state"] == "unknown" else "Send SMS")
        self.message.set(operation.get("message", "Send status updated."))


if __name__ == "__main__":
    Alice().run()
