#!/usr/bin/python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
import tkinter as tk
from touchui import Window, BG, PANEL, FG, MUTED, ACCENT


class Network(Window):
    def __init__(self):
        super().__init__("Wi-Fi")
        self.networks, self.selection = [], None
        row = self.frame()
        row.pack(fill="x")
        self.state_label = self.label(row, "Wi-Fi", anchor="w", font=("DejaVu Sans", 20, "bold"))
        self.state_label.pack(side="left", fill="x", expand=True)
        self.button(row, "Scan", lambda: self.request("wifi.scan")).pack(side="right", padx=3)
        self.button(row, "Disconnect", lambda: self.request("wifi.disconnect")).pack(side="right", padx=3)
        columns = self.frame()
        columns.pack(fill="both", expand=True, pady=8)
        self.listbox = tk.Listbox(columns, bg=PANEL, fg=FG, selectbackground=ACCENT,
                                 selectforeground=BG, activestyle="none", highlightthickness=0,
                                 exportselection=False, font=("DejaVu Sans", 17))
        self.listbox.pack(side="left", fill="both", expand=True)
        scroll = tk.Scrollbar(columns, command=self.listbox.yview, width=26)
        scroll.pack(side="left", fill="y")
        self.listbox.configure(yscrollcommand=scroll.set)
        self.listbox.bind("<<ListboxSelect>>", self.select)
        details = self.frame(columns)
        details.pack(side="left", fill="both", padx=(15, 0))
        self.selected = tk.StringVar(value="Choose a network")
        self.label(details, textvariable=self.selected, wraplength=290, anchor="w").pack(fill="x", pady=5)
        self.label(details, "Password", fg=MUTED).pack(anchor="w")
        self.password = self.entry(details, secret=True, width=20)
        self.password.pack(fill="x", pady=8, ipady=8)
        self.button(details, "Connect", self.connect).pack(fill="x", pady=6)
        self.button(details, "Forget saved network", lambda: self.request("wifi.forget")).pack(fill="x", pady=6)
        self.info = self.label(details, "", wraplength=290, justify="left", fg=MUTED, font=("DejaVu Sans", 12))
        self.info.pack(fill="x", pady=10)
        self.status_callback = self.update_status

    def select(self, event=None):
        indexes = self.listbox.curselection()
        if not indexes or indexes[0] >= len(self.networks): return
        self.selection = dict(self.networks[indexes[0]])
        self.selected.set(self.selection["ssid"])
        self.password.delete(0, "end")
        if self.selection["security"] == "open": self.hide_keyboard()

    def connect(self):
        if self.selection is None:
            self.message.set("Select a network first.")
            return
        args = {k: self.selection[k] for k in ("ssid_hex", "security")}
        args["password"] = self.password.get()
        if self.request("wifi.connect", args):
            self.password.delete(0, "end")
            self.hide_keyboard()

    def update_status(self, state):
        wifi = state.get("wifi", {})
        persistent = state.get("storage", {}).get("persistent", False)
        if not wifi.get("available"):
            self.state_label.configure(text="Wi-Fi unavailable")
            self.info.configure(text=wifi.get("error", "Radio startup is incomplete."))
            return
        addresses = ", ".join(wifi.get("addresses", []))
        current = wifi.get("state", "unknown")
        self.state_label.configure(text=f"Wi-Fi · {current}" + (" · scanning" if wifi.get("scanning") else ""))
        self.info.configure(text=(addresses or "No IP address assigned") + "\n\n" +
                            ("Saved network will be kept on this device." if persistent else
                             "Temporary storage: saved network lasts for this boot."))
        networks = wifi.get("networks", [])
        if networks != self.networks:
            chosen = self.selection.get("ssid_hex") if self.selection else None
            self.networks = networks
            self.listbox.delete(0, "end")
            for i, item in enumerate(networks):
                security = {"open": "open", "wpa-psk": "WPA/WPA2", "unsupported": "other security"}[item["security"]]
                self.listbox.insert("end", f"{item['ssid']}   {item['signal_dbm']} dBm · {security}")
                if item["ssid_hex"] == chosen: self.listbox.selection_set(i)


if __name__ == "__main__":
    Network().run()
