#!/usr/bin/python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
import tkinter as tk
import uuid
from comms_ui import (CommsWindow, BG, CARD, PANEL, FG, MUTED, ACCENT, face,
                      short, timestamp, BubbleHistory, rounded, icon, initials)


class Phone(CommsWindow):
    def __init__(self):
        super().__init__("Phone")
        self.phone = {}
        self.pending_sms = None
        self.saved_messages = None
        self.dial_draft = ""
        self.sms_draft = ("", "")
        row = self.app_header(self.body, "Phone", "CALLS  /  CELLULAR", "call")
        self.state_label = self.label(row, "Connecting…", font=face(12, True), fg=MUTED, anchor="e")
        self.state_label.pack(side="right", padx=(8,0))
        self.tabs = {}
        for name in ("SIM", "Messages", "Dial"):
            tab = self.button(row, name, lambda n=name: self.show(n), height=38)
            tab.pack(side="right", padx=3)
            self.tabs[name] = tab
        self.button(row, "Contacts", self.contacts, height=38).pack(side="right", padx=3)
        self.page = self.frame()
        self.page.pack(fill="both", expand=True)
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
        if self.page_name == "Dial": self.dial_draft = self.number.get()
        if self.page_name == "Messages": self.sms_draft = (self.recipient.get(), self.body_text.get("1.0", "end-1c"))
        self.hide_keyboard()
        for child in self.page.winfo_children(): child.destroy()
        self.page_name = name
        for title, tab in self.tabs.items():
            tab.set_selected(title == name)
        if name == "Dial": self.dial_page()
        elif name == "Messages": self.messages_page()
        else: self.sim_page()
        self.render_phone()

    def dial_page(self):
        self.page.columnconfigure(0,weight=4,uniform="phone")
        self.page.columnconfigure(1,weight=6,uniform="phone")
        self.page.rowconfigure(0,weight=1)
        left = self.card(self.page)
        left.grid(row=0,column=0,sticky="nsew",padx=(0,6))
        self.label(left, "Dial a number", font=face(15, True), fg=MUTED).pack(anchor="w")
        self.number = tk.Entry(left,font=face(30),bg=CARD,fg=FG,insertbackground=ACCENT,justify="center",width=1,highlightthickness=0,bd=0)
        self.number.insert(0,self.dial_draft)
        self.number.pack(fill="x",pady=(3,7),ipady=4)
        self.number.icursor("end")
        controls = self.frame(left)
        controls.pack(side="bottom",fill="x",pady=(7,0))
        self.button(controls,"+",lambda:self.number.insert("insert","+"),width=48,height=44).pack(side="left",padx=(0,5))
        self.dial_button = self.button(controls,"Call",lambda:self.request("phone.dial",{"number":self.number.get()}),tone="positive",height=44)
        self.dial_button.pack(side="left",fill="x",expand=True)
        self.button(controls,"",self.delete_digit,glyph="backspace",width=48,height=44).pack(side="right",padx=(5,0))
        keys=self.frame(left);keys.pack(fill="both",expand=True)
        letters={"2":"ABC","3":"DEF","4":"GHI","5":"JKL","6":"MNO","7":"PQRS","8":"TUV","9":"WXYZ","0":"+"}
        for i,chars in enumerate(("123","456","789","*0#")):
            keys.rowconfigure(i,weight=1,uniform="keyrow")
            for j,char in enumerate(chars):
                keys.columnconfigure(j,weight=1,uniform="keycol")
                self.button(keys,char,lambda c=char:self.dial_key(c),font_px=25,secondary=letters.get(char," "),height=48,width=55).grid(row=i,column=j,sticky="nsew",padx=3,pady=3)
        right=self.card(self.page)
        right.grid(row=0,column=1,sticky="nsew",padx=(6,0))
        self.label(right,"Calls",font=face(19,True)).pack(anchor="w")
        self.label(right,"Current and incoming calls",font=face(12),fg=MUTED).pack(anchor="w",pady=(0,8))
        action_row=self.frame(right);action_row.pack(side="bottom",fill="x",pady=(8,0))
        self.answer_button=self.button(action_row,"Answer",lambda:self.call_action("answer"),tone="positive",height=46)
        self.answer_button.pack(side="left",fill="x",expand=True,padx=(0,4))
        self.end_button=self.button(action_row,"Hang up",lambda:self.call_action("hangup"),tone="danger",height=46)
        self.end_button.pack(side="left",fill="x",expand=True,padx=(4,0))
        self.voice_note=self.label(right,"",wraplength=480,justify="left",anchor="w",fg=MUTED,font=face(12))
        self.voice_note.pack(side="bottom",fill="x",pady=(6,0))
        self.call_hero=tk.Canvas(right,bg=CARD,height=128,width=1,bd=0,highlightthickness=0)
        self.call_hero.pack(fill="x",pady=(0,6));self.call_hero.bind("<Configure>",lambda e:self.paint_call_hero())
        self.call_list=self.card_list(right,empty="No calls to display",on_select=self.update_call_actions,row_height=59)
        self.call_list.pack(fill="both",expand=True)
        self.call_paths=[]
        self.calls=[]
        self.hero_call={}

    def paint_call_hero(self):
        c=self.call_hero;c.delete("art");w,h=c.winfo_width(),c.winfo_height()
        if w<8:return
        rounded(c,1,1,w-2,h-2,15,"#24384d")
        call=self.hero_call;name=call.get("display_name") or call.get("number") or "No active call"
        state=call.get("state","").replace("_"," ").capitalize() if call else "Ready when cellular service is available"
        cy=h/2;c.create_oval(22,cy-32,86,cy+32,fill="#3b5a70",outline="",tags="art")
        mark=initials(call.get("display_name")) if call else ""
        if mark:c.create_text(54,cy,text=mark,font=face(23,True),fill=FG,tags="art")
        else:icon(c,"call",40,cy-14,28,ACCENT)
        c.create_text(105,cy-25,text=short(name,31),font=face(22,True),fill=FG,anchor="w",tags="art")
        c.create_text(105,cy+1,text=short(state,48),font=face(14,True),fill=ACCENT if call else MUTED,anchor="w",tags="art")
        if call and call.get("display_name"):c.create_text(105,cy+24,text=short(call.get("number"),32),font=face(13),fill=MUTED,anchor="w",tags="art")

    def update_call_actions(self):
        indices=self.call_list.curselection()
        call=self.calls[indices[0]] if indices else (self.calls[0] if len(self.calls)==1 else {})
        if call!=self.hero_call:
            self.hero_call=call;self.paint_call_hero()
        self.answer_button.configure(state="normal" if call.get("state")=="incoming" else "disabled")
        self.end_button.configure(state="normal" if call.get("state") in ("incoming","waiting","active","held","dialing","ringing_out") else "disabled")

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
        left=self.card(self.page,"Messages","Recent SMS")
        left.pack(side="left",fill="both",expand=False,padx=(0,6))
        left.configure(width=335)
        left.pack_propagate(False)
        self.message_list=self.card_list(left,empty="No messages",on_select=self.select_message)
        self.message_list.pack(fill="both",expand=True)
        right=self.card(self.page,"Compose","Send a text message or open Alice for your inbox")
        right.pack(side="left",fill="both",expand=True,padx=(6,0))
        self.recipient=self.entry(right,numeric=True)
        self.recipient.insert(0,self.sms_draft[0]);self.recipient.pack(fill="x",pady=(0,5),ipady=6)
        self.send_button=self.button(right,"Send SMS",self.send_message,tone="positive",height=42)
        self.send_button.pack(side="bottom",anchor="e")
        self.body_text=tk.Text(right,height=2,width=1,wrap="word",font=face(15),bg=PANEL,fg=FG,insertbackground=ACCENT,padx=8,pady=8)
        self.body_text.insert("1.0",self.sms_draft[1]);self.body_text.pack(side="bottom",fill="x",pady=(5,6))
        self.body_text.bind("<FocusIn>",lambda e:self.show_keyboard(self.body_text))
        self.body_text.bind("<Button-1>",lambda e:self.show_keyboard(self.body_text))
        self.preview=BubbleHistory(right,empty="Choose a message to preview it here.")
        self.preview.pack(fill="both",expand=True)
        self.messages=[]

    def select_message(self,event=None):
        indexes=self.message_list.curselection()
        if not indexes or indexes[0]>=len(self.messages): return
        item=self.messages[indexes[0]]
        self.preview.set_messages([item])
        if self.body_text.get("1.0","end-1c"):
            self.message.set("Your existing draft is preserved.")
            return
        self.recipient.delete(0,"end");self.recipient.insert(0,item.get("number",""))
        self.message.set("Write a reply, then tap Send SMS.")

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
        self.button(self.page, "Enable modem", lambda: self.request("phone.enable"), tone="primary").pack(anchor="w", pady=8)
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
            self.state_label.configure(text="No cellular service", fg=MUTED)
            note = p.get("error","Waiting for modem service…")
        else:
            quality = p.get("signal_percent")
            signal = f"{quality}%" if p.get("signal_recent") and quality is not None else "Signal unknown"
            self.state_label.configure(text=short(f"{p.get('operator') or 'Phone'} · {signal}", 28), fg=ACCENT)
            note = "Voice service available." if p.get("voice_supported") else "Modem has not exposed voice service."
            if not p.get("audio_route_ready"):
                note += " Host call audio has not been configured; call control alone does not establish two-way audio."
        if self.page_name == "Dial":
            calls=[c for c in p.get("calls",[]) if c.get("state")!="terminated"]
            self.calls=calls;self.call_paths=[c["path"] for c in calls]
            self.call_list.set_rows([{"id":c["path"],"title":c.get("display_name") or c.get("number") or "Unknown caller",
                                      "subtitle":c.get("number", ""),"meta":c.get("state","").replace("_"," ").capitalize(),"icon":"call"} for c in calls])
            if len(calls)<=1:self.call_list.pack_forget()
            elif not self.call_list.winfo_manager():self.call_list.pack(fill="both",expand=True)
            self.voice_note.configure(text=note)
            self.dial_button.configure(state="normal" if p.get("available") and p.get("voice_supported") else "disabled")
            self.update_call_actions()
        elif self.page_name == "Messages":
            messages=list(reversed(p.get("messages",[])))
            self.messages=messages
            self.message_list.set_rows([{"id":item.get("id",index),"title":item.get("display_name") or item.get("number") or "Unknown sender",
                "subtitle":item.get("text",""),"meta":timestamp(item.get("timestamp")),"unread":item.get("unread",False),"icon":"message"} for index,item in enumerate(messages)])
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
