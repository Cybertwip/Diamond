#!/usr/bin/python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
import tkinter as tk
import uuid
from tkinter import font as tkfont
from comms_ui import (CommsWindow, BG, CARD, PANEL, FG, MUTED, ACCENT, face,
                      short, timestamp, rounded, icon, initials, fit, ScreenDeck)


class Phone(CommsWindow):
    def __init__(self):
        super().__init__("Phone")
        self.phone = {}
        self.pending_sms = None
        self.saved_messages = None
        self.ussd_reply = ""
        header = self.app_header(self.body, "Phone", "CELLULAR", "call")
        self.state_label = self.header_status(header, "Connecting…")
        nav = self.command_strip(self.body)
        self.tabs = {}
        sections = (("Dial", "Keypad", "keypad"), ("Calls", "Calls", "call"),
                    ("Messages", "SMS", "message"), ("SIM", "SIM", "sim"))
        for column, (name, title, glyph) in enumerate(sections):
            nav.columnconfigure(column, weight=1, uniform="phone-nav")
            tab = self.button(nav, title, lambda n=name: self.show(n), glyph=glyph,
                              height=44, font_px=13, width=70)
            tab.grid(row=0, column=column, sticky="ew", padx=2)
            self.tabs[name] = tab
        nav.columnconfigure(4, weight=1, uniform="phone-nav")
        self.button(nav, "Contacts", self.contacts, height=44, font_px=13, width=70).grid(
            row=0, column=4, sticky="ew", padx=2)
        self.deck=ScreenDeck(self.body)
        self.deck.pack(fill="both",expand=True)
        self.page_name=""
        for name,build in (("Dial",self.dial_page),("Calls",self.calls_page),
                           ("Messages",self.messages_page),("Recent",self.recent_page),("SIM",self.sim_page),("USSD",self.ussd_page)):
            self.page=self.deck.add(name);build()
        self.show("Dial")
        self.status_callback = self.update_status

    def contacts(self):
        from contact_ui import ContactsPanel
        if self.active_contacts is None:
            ContactsPanel(self, on_message=self.contact_message,
                          on_call=self.contact_call)

    def contact_call(self,value):
        # Populate the dialer first. Never auto-send a call from an accidental card tap.
        self.show("Dial")
        self.number.delete(0,"end");self.number.insert(0,value)
        self.message.set("SIM contact selected. Tap Call to dial.")

    def contact_message(self, value):
        self.show("Messages")
        if self.pending_sms or (self.body_text.get("1.0","end-1c") and self.recipient.get()!=value):
            self.message.set("Finish your existing SMS draft before changing recipient.");return
        self.recipient.delete(0, "end")
        self.recipient.insert(0, value)
        self.message.set("SIM contact selected. Compose your message and press Send explicitly.")

    def show(self, name):
        if self.page_name == name:return
        previous=self.page_name
        self.hide_keyboard()
        self.page_name=name;self.page=self.deck.pages[name]
        self.deck.show(name,back=(previous=="Recent" and name=="Messages") or (previous=="Calls" and name=="Dial"))
        for title, tab in self.tabs.items():
            tab.set_selected(title == {"Recent": "Messages", "USSD": "Dial"}.get(name, name))
        self.render_phone()

    def back_view(self):
        if self.page_name=="Recent":self.show("Messages")
        elif self.page_name!="Dial":self.show("Dial")

    def centered(self,parent,max_width=560):
        # A single full-height screen, centered rather than two side-by-side panels.
        shell=self.frame(parent);shell.pack(fill="both",expand=True)
        card=self.card(shell)
        def fit_width(event=None):
            width=max(1,shell.winfo_width()); w=min(width,max_width)
            card.place(relx=.5,y=0,anchor="n",width=w,relheight=1)
        shell.bind("<Configure>",fit_width);shell.after_idle(fit_width)
        return card

    def dial_page(self):
        card=self.centered(self.page,480)
        heading=self.frame(card);heading.pack(fill="x",pady=(0,7))
        identity=self.section_title(heading,"Keypad")
        identity.pack(side="left",fill="x",expand=True)
        self.own_number_label=self.label(identity,"My number: not reported",font=face(12,True),fg=MUTED,anchor="w")
        self.own_number_label.pack(fill="x",pady=(2,0))
        self.button(heading,"Carrier codes",lambda:self.show("USSD"),glyph="sim",height=42).pack(side="right")
        self.number=tk.Entry(card,font=face(32,True),bg=CARD,fg=FG,insertbackground=ACCENT,justify="center",width=1,highlightthickness=0,bd=0)
        self.number.pack(fill="x",ipady=4)
        tk.Frame(card, height=2, bg=ACCENT).pack(fill="x", padx=6, pady=(0,5))
        controls=self.frame(card);controls.pack(side="bottom",fill="x",pady=(5,0))
        self.button(controls,"+",lambda:self.number.insert("insert","+"),glyph=None,width=52,height=46,radius=23).pack(side="left",padx=(0,8))
        self.dial_button=self.button(controls,"Call",self.dial,tone="positive",height=46,radius=23)
        self.dial_button.pack(side="left",fill="x",expand=True)
        self.button(controls,"",self.delete_digit,glyph="backspace",width=52,height=46,radius=23).pack(side="right",padx=(8,0))
        keys=self.frame(card);keys.pack(fill="both",expand=True)
        letters={"2":"ABC","3":"DEF","4":"GHI","5":"JKL","6":"MNO","7":"PQRS","8":"TUV","9":"WXYZ","0":"+"}
        for i,chars in enumerate(("123","456","789","*0#")):
            keys.rowconfigure(i,weight=1,uniform="keyrow")
            for j,char in enumerate(chars):
                keys.columnconfigure(j,weight=1,uniform="keycol")
                self.button(keys,char,lambda c=char:self.dial_key(c),font_px=24,secondary=letters.get(char," "),height=42,width=55,radius=26).grid(row=i,column=j,sticky="nsew",padx=5,pady=3)

    def dial(self):
        number=self.number.get().strip()
        if not number:self.message.set("Enter a phone number.");return
        def accepted(result):
            if result.get("kind")=="ussd":
                self.ussd_outcome(result)
            else:
                self.show("Calls")
        self.request("phone.dial",{"number":number},callback=accepted)

    def ussd_page(self):
        card=self.centered(self.page,700)
        heading=self.frame(card);heading.pack(fill="x",pady=(0,5))
        self.button(heading,"Keypad",lambda:self.show("Dial"),glyph="left",height=42).pack(side="left",padx=(0,8))
        self.section_title(heading,"Carrier codes","USSD · CELLULAR SERVICE").pack(side="left",fill="x",expand=True)
        self.ussd_state_label=self.label(card,"",fg=MUTED,anchor="w",justify="left",wraplength=650)
        self.ussd_state_label.pack(fill="x",pady=4)
        actions=self.frame(card);actions.pack(side="bottom",fill="x",pady=(6,0))
        self.ussd_cancel=self.button(actions,"Cancel session",lambda:self.request("phone.ussd.cancel",callback=self.ussd_outcome),height=40)
        self.ussd_cancel.pack(side="left")
        self.ussd_send=self.button(actions,"Reply",self.reply_ussd,tone="positive",height=40)
        self.ussd_send.pack(side="right")
        self.ussd_entry=self.entry(card,width=1)
        self.ussd_entry.pack(side="bottom",fill="x",pady=4,ipady=4)
        self.ussd_text=tk.Text(card,wrap="word",bg=PANEL,fg=FG,font=face(15),height=2,width=1,padx=8,pady=8,bd=0,state="disabled")
        self.ussd_text.pack(fill="both",expand=True)
        self.ussd_displayed=None

    def ussd_outcome(self,result):
        self.ussd_reply=result.get("reply", "") if not result.get("cancelled") else "Session cancelled."
        self.phone["ussd_prompt"]=""
        self.ussd_entry.delete(0,"end")
        self.hide_keyboard()
        self.show("USSD")
        self.render_phone()

    def reply_ussd(self):
        self.request("phone.ussd.respond",{"response":self.ussd_entry.get()},callback=self.ussd_outcome)

    def render_ussd(self):
        p=self.phone;state=p.get("ussd_state")
        explanation={1:"Enter a carrier service code on the keypad and tap Call.",2:"Waiting for the network…",3:"The network is awaiting a reply."}.get(state,"USSD service is not ready.")
        self.ussd_state_label.configure(text=explanation)
        value=p.get("ussd_prompt") or self.ussd_reply or "No network response yet."
        if value != self.ussd_displayed:
            self.ussd_text.configure(state="normal");self.ussd_text.delete("1.0","end");self.ussd_text.insert("1.0",value);self.ussd_text.configure(state="disabled")
            self.ussd_displayed=value
        self.ussd_send.configure(state="normal" if state==3 else "disabled")
        self.ussd_cancel.configure(state="normal" if state in (2,3) else "disabled")

    def calls_page(self):
        card=self.centered(self.page,700)
        self.section_title(card,"Current calls","VOICE SERVICE").pack(fill="x",pady=(0,7))
        actions=self.frame(card);actions.pack(side="bottom",fill="x",pady=(6,0))
        self.answer_button=self.button(actions,"Answer",lambda:self.call_action("answer"),tone="positive",height=48,radius=24)
        self.answer_button.pack(side="left",fill="x",expand=True,padx=(0,5))
        self.end_button=self.button(actions,"Decline / End",lambda:self.call_action("hangup"),glyph="end",tone="danger",height=48,radius=24)
        self.end_button.pack(side="left",fill="x",expand=True,padx=(5,0))
        self.button(actions,"Keypad",lambda:self.show("Dial"),glyph="keypad",height=48,radius=24).pack(side="right",padx=(10,0))
        self.voice_note=self.label(card,"",wraplength=630,justify="left",anchor="w",fg=MUTED,font=face(12))
        self.voice_note.pack(side="bottom",fill="x",pady=(6,0))
        self.call_hero=tk.Canvas(card,bg=CARD,height=145,width=1,bd=0,highlightthickness=0)
        self.call_title_font=tkfont.Font(root=card,font=face(23,True))
        self.call_state_font=tkfont.Font(root=card,font=face(13,True))
        self.call_hero.pack(fill="x",pady=(0,6));self.call_hero.bind("<Configure>",lambda e:self.paint_call_hero())
        self.call_list=self.card_list(card,empty="No calls to display",on_select=self.update_call_actions,row_height=59)
        self.call_list.pack(fill="both",expand=True)
        self.call_paths=[];self.calls=[];self.hero_call={}

    def paint_call_hero(self):
        c=self.call_hero;c.delete("art");w,h=c.winfo_width(),c.winfo_height()
        if w<8:return
        rounded(c,1,1,w-2,h-2,17,"#223546")
        call=self.hero_call
        name=call.get("display_name") or call.get("number") or "No active call"
        state=self.call_state(call)
        color=ACCENT if call else MUTED
        diameter=min(58,max(28,h-30))
        cx=16+diameter/2
        cy=h/2
        c.create_oval(cx-diameter/2,cy-diameter/2,cx+diameter/2,cy+diameter/2,
                      fill="#37576c",outline="",tags="art")
        mark=initials(call.get("display_name")) if call else ""
        if mark:
            c.create_text(cx,cy,text=mark,font=face(21,True),fill=FG,tags="art")
        else:
            size=min(26,diameter-8)
            icon(c,"call",cx-size/2,cy-size/2,size,color)
        left=30+diameter
        width=max(0,w-left-12)
        c.create_text(left,h*.25,text=fit(state,self.call_state_font,width),anchor="w",
                      font=self.call_state_font,fill=color,tags="art")
        c.create_text(left,h*.53,text=fit(name,self.call_title_font,width),anchor="w",
                      font=self.call_title_font,fill=FG,tags="art")
        if call and call.get("display_name"):
            c.create_text(left,h*.78,text=fit(call.get("number"),self.call_state_font,width),
                          anchor="w",font=self.call_state_font,fill=MUTED,tags="art")

    @staticmethod
    def call_state(call):
        if not call:
            return "No call in progress"
        return {"incoming":"Incoming call","waiting":"Call waiting","active":"Connected",
                "held":"On hold","dialing":"Dialing…","ringing_out":"Ringing…"}.get(
                    call.get("state"), "Call status unavailable")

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
        card=self.card(self.page);card.pack(fill="both",expand=True)
        header=self.frame(card);header.pack(fill="x",pady=(0,6))
        self.section_title(header,"New message","SMS COMPOSER").pack(side="left",fill="x",expand=True)
        self.button(header,"Recent SMS",lambda:self.show("Recent"),glyph="message",height=44).pack(side="right")
        self.label(card,"Recipient",fg=MUTED,font=face(13,True)).pack(anchor="w")
        self.recipient=self.entry(card,numeric=True,width=1)
        self.recipient.pack(fill="x",pady=(2,7),ipady=5)
        actions=self.frame(card);actions.pack(side="bottom",fill="x",pady=(7,0))
        self.sms_count=self.label(actions,"0 characters",font=face(12,True),fg=MUTED)
        self.sms_count.pack(side="left")
        self.send_button=self.button(actions,"Send SMS",self.send_message,tone="positive",height=46,radius=20)
        self.send_button.pack(side="right")
        self.body_text=tk.Text(card,height=2,width=1,wrap="word",font=face(15),bg=PANEL,fg=FG,insertbackground=ACCENT,padx=10,pady=8)
        self.body_text.pack(fill="both",expand=True)
        self.body_text.bind("<FocusIn>",lambda e:self.show_keyboard(self.body_text))
        self.body_text.bind("<Button-1>",lambda e:self.show_keyboard(self.body_text))
        self.track_editor(self.body_text,self.update_sms_count)

    def update_sms_count(self):
        count=len(self.body_text.get("1.0","end-1c"))
        self.sms_count.configure(text=f"{count} character"+("" if count==1 else "s"))

    def recent_page(self):
        card=self.card(self.page);card.pack(fill="both",expand=True)
        header=self.frame(card);header.pack(fill="x",pady=(0,6))
        self.button(header,"Compose",lambda:self.show("Messages"),glyph="left",height=44).pack(side="left",padx=(0,8))
        self.section_title(header,"Recent messages","SAVED SMS").pack(side="left",fill="x",expand=True)
        self.message_list=self.card_list(card,empty="No messages",on_select=self.select_message)
        self.message_list.pack(fill="both",expand=True)
        self.messages=[]

    def select_message(self,event=None):
        indexes=self.message_list.curselection()
        if not indexes or indexes[0]>=len(self.messages):return
        item=self.messages[indexes[0]]
        self.contact_message(item.get("number",""))

    def send_message(self):
        if getattr(self, "pending_sms", None):
            self.message.set("The previous SMS is still completing; your draft is preserved.")
            return
        recipient_text=self.recipient.get()
        number, body=recipient_text.strip(), self.body_text.get("1.0","end-1c")
        if not number or not body.strip():
            self.message.set("Enter both a recipient and a message.")
            return
        args = {"number":number, "text":body, "request_id": uuid.uuid4().hex}
        editor = self.body_text
        def accepted(result):
            if result.get("accepted") is True and result.get("operation_id") == args["request_id"]:
                self.pending_sms = {**args, "editor": editor, "recipient_text": recipient_text}
                self.send_button.configure(state="disabled")
                self.message.set("Sending SMS… Your draft stays until the modem accepts it.")
        if self.request("messages.send",args,callback=accepted): self.hide_keyboard()

    def sms_outcome(self, result):
        pending = self.pending_sms
        if not pending or result.get("id") != pending["request_id"] or result.get("state") not in ("succeeded", "failed", "unknown"):
            return
        if (result["state"] == "succeeded"
                and self.body_text is pending["editor"] and self.body_text.winfo_exists()
                and self.body_text.get("1.0", "end-1c") == pending["text"]
                and self.recipient.get() == pending.get("recipient_text",pending["number"])):
            self.body_text.delete("1.0", "end")
        self.pending_sms = None
        self.send_button.configure(state="normal",text="Send again" if result["state"]=="unknown" else "Send SMS")
        self.message.set(result.get("message", "SMS status updated."))

    def update_inbox(self, result):
        self.saved_messages = list(reversed(result.get("messages", [])))
        self.phone["messages"] = self.saved_messages
        self.render_phone()

    def sim_page(self):
        card=self.centered(self.page,740)
        self.section_title(card,"SIM & cellular","RADIO AND SUBSCRIBER DETAILS").pack(fill="x",pady=(0,7))
        self.sim_status=self.label(card,"",anchor="w",justify="left",wraplength=690,font=face(14))
        self.sim_status.pack(fill="x",pady=(0,8))
        self.sim_status.bind("<Configure>",lambda event:self.sim_status.configure(wraplength=max(80,event.width-8)))
        actions=self.frame(card)
        actions.pack(side="bottom",fill="x")
        self.label(actions,"SIM PIN",font=face(12,True),fg=MUTED).pack(anchor="w")
        row=self.frame(actions);row.pack(fill="x",pady=(3,5))
        self.pin=self.entry(row,secret=True,numeric=True,width=7)
        self.pin.pack(side="left",padx=(0,6),ipady=8)
        self.button(row,"Unlock SIM",self.unlock,glyph="check",height=44).pack(side="left",padx=(0,8))
        self.button(row,"Enable modem",lambda:self.request("phone.enable"),tone="primary",height=44).pack(side="right")
        note=self.label(actions,"Your SIM controls PIN retry limits. Diamond never retries automatically.",
                        font=face(12),fg=MUTED,wraplength=650,justify="left",anchor="w")
        note.pack(fill="x")
        note.bind("<Configure>",lambda event:note.configure(wraplength=max(80,event.width-8)))

    def unlock(self):
        if self.request("phone.unlock", {"pin":self.pin.get()}):
            self.pin.delete(0,"end")
            self.hide_keyboard()

    def update_status(self, state):
        if self.message.get() == "Connecting to device services…":
            self.message.set("Choose a section above to switch views.")
        self.phone = state.get("phone", {})
        if self.saved_messages is not None:
            self.phone["messages"] = self.saved_messages
        self.render_phone()
        if self.pending_sms:
            self.request("notifications.operation", {"request_id": self.pending_sms["request_id"]},
                         callback=self.sms_outcome, quiet=True)
        elif self.page_name in ("Messages","Recent"):
            self.request("inbox.list", {"limit": 32}, callback=self.update_inbox, quiet=True)

    def render_phone(self):
        p = self.phone
        own_numbers=p.get("own_numbers", [])
        own_number=", ".join(own_numbers) if own_numbers else "Not reported"
        self.own_number_label.configure(text=short("My number: "+own_number,42))
        physical=p.get("sim_card_present")
        sim_label=("Present" if physical is True else "Absent" if physical is False else
                   "Reported by modem" if p.get("sim_present") else "Not confirmed")
        if not p.get("available"):
            self.state_label.configure(text="No cellular service", fg=MUTED)
            note = p.get("error","Waiting for modem service…")
        else:
            quality = p.get("signal_percent")
            signal = f"{quality}%" if p.get("signal_recent") and quality is not None else "Signal unknown"
            network=p.get("operator") if p.get("registered") else p.get("registration_label", "Not registered")
            self.state_label.configure(text=short(f"{network or 'Phone'} · {signal}", 28), fg=ACCENT if p.get("registered") else MUTED)
            note = ("Voice capability reported." if p.get("voice_supported") else "Modem has not exposed voice service.")
            if not p.get("registered"):
                note += " Network registration is not complete; calls and SMS may fail."
            if not p.get("audio_route_ready"):
                note += " Host call audio has not been configured; call control alone does not establish two-way audio."
        if self.page_name in ("Dial","Calls"):
            calls=[c for c in p.get("calls",[]) if c.get("state")!="terminated"]
            self.calls=calls;self.call_paths=[c["path"] for c in calls]
            self.call_list.set_rows([{"id":c["path"],"title":c.get("display_name") or c.get("number") or "Unknown caller",
                                      "subtitle":c.get("number", ""),"meta":c.get("state","").replace("_"," ").capitalize(),"icon":"call"} for c in calls])
            if len(calls)<=1:self.call_list.pack_forget()
            elif not self.call_list.winfo_manager():self.call_list.pack(fill="both",expand=True)
            self.voice_note.configure(text=note)
            self.dial_button.configure(state="normal" if p.get("available") and (p.get("voice_supported") or p.get("ussd_supported")) else "disabled")
            self.update_call_actions()
        elif self.page_name in ("Messages","Recent"):
            messages=list(reversed(p.get("messages",[])))
            self.messages=messages
            self.message_list.set_rows([{"id":item.get("id",index),"title":item.get("display_name") or item.get("number") or "Unknown sender",
                "subtitle":item.get("text",""),"meta":timestamp(item.get("timestamp")),"unread":item.get("unread",False),"icon":"message"} for index,item in enumerate(messages)])
        elif self.page_name == "USSD":
            self.render_ussd()
        elif self.page_name == "SIM":
            enabled = ", ".join(p.get("capability_names", [])) or "Unknown"
            supported = ", ".join(p.get("supported_capability_names", [])) or "Unknown"
            features = " / ".join(label + (": yes" if p.get(key) else ": not exposed") for label,key in
                                  (("Voice","voice_supported"),("SMS","sms_supported"),("Data","data_supported"),("USSD","ussd_supported"))) if p.get("available") else "Capabilities unavailable"
            self.sim_status.configure(text=note+f"\n{p.get('manufacturer','')} {p.get('model','')}\n"
                f"SIM: {sim_label} · Application: {p.get('sim_application_state','unknown')} · Lock: {p.get('unlock_required','unknown')}\n"
                f"My number: {own_number}\n"
                f"SIM operator: {p.get('sim_operator') or 'Not reported'} · Current network: {p.get('operator') or 'Not reported'}\n"
                f"Radio: {p.get('state','unavailable')} · Registration: {p.get('registration_label','Unknown')}\n"
                f"Active: {enabled} · Supported: {supported}\n{features}")


if __name__ == "__main__":
    Phone().run()
