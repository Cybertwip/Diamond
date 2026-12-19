# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Desktop front end to the same operations as flash vizio-m260va-mx."""
from pathlib import Path
from queue import Empty, Queue
from threading import Thread
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText


def show(execute, ports):
    root = tk.Tk()
    root.title("Diamond  ·  Vizio M260VA")
    root.minsize(740, 550)
    frame = ttk.Frame(root, padding=20)
    frame.pack(fill="both", expand=True)
    frame.columnconfigure(0, weight=1)
    frame.rowconfigure(6, weight=1)
    ttk.Label(frame, text="M260VA / M260VA-MX", font=("TkDefaultFont", 20, "bold")).grid(sticky="w")
    ttk.Label(frame, text="Experimental VGA service  ·  Confirm the UART pins and level translation before connecting.",
              wraplength=680).grid(sticky="w", pady=(4, 12))
    controls = []
    events = Queue()
    busy = False
    port = tk.StringVar()
    image = tk.StringVar()
    status = tk.StringVar(value="Select the Mega USB port to begin.")

    def section(title, row):
        box = ttk.LabelFrame(frame, text=title, padding=10)
        box.grid(row=row, column=0, sticky="ew", pady=4)
        return box

    def button(parent, text, action, col, row=0):
        widget = ttk.Button(parent, text=text, command=lambda: start(action))
        widget.grid(row=row, column=col, padx=3, sticky="ew")
        controls.append(widget)

    adapter = section("1   Arduino Mega 2560  ·  Disconnect VGA for upload", 2)
    adapter.columnconfigure(0, weight=1)
    chooser = ttk.Combobox(adapter, textvariable=port, state="readonly", width=25)
    chooser.grid(sticky="ew")
    controls.append(chooser)
    for i, (label, op) in enumerate([("Rescan", "ports"), ("Check build", "check"),
                                     ("Upload sketch…", "upload"), ("Probe", "probe")], 1):
        button(adapter, label, op, i)
    tv = section("2   TV connection  ·  Listen with D18 disconnected first", 3)
    for i, (label, op) in enumerate([("Listen only", "listen"), ("Identify NOR", "identify"),
                                     ("Save backup…", "backup")]):
        button(tv, label, op, i)
        tv.columnconfigure(i, weight=1)
    firmware = section("3   TV firmware  ·  Use a matching 8 MiB NOR backup", 4)
    firmware.columnconfigure(0, weight=1)
    path = ttk.Entry(firmware, textvariable=image, state="readonly")
    path.grid(row=0, column=0, columnspan=3, sticky="ew", padx=3, pady=(0, 8))

    def choose():
        filename = filedialog.askopenfilename(title="Select NOR image", filetypes=[("NOR image", "*.bin"), ("All", "*")])
        if filename:
            image.set(filename)
            path.xview_moveto(1)

    browse = ttk.Button(firmware, text="Browse…", command=choose)
    browse.grid(row=0, column=3, pady=(0, 8))
    controls.append(browse)
    button(firmware, "Check image", "dry", 1, 1)
    button(firmware, "Verify TV", "verify", 2, 1)
    button(firmware, "Back up and flash TV…", "flash", 3, 1)
    ttk.Label(frame, textvariable=status, wraplength=680).grid(row=5, column=0, sticky="w", pady=8)
    log = ScrolledText(frame, width=80, height=9, wrap="word", state="disabled")
    log.grid(row=6, column=0, sticky="nsew")

    def append(line):
        log.configure(state="normal")
        log.insert("end", line + "\n")
        log.see("end")
        log.configure(state="disabled")

    def report(line):
        if line:
            events.put(("log", line))

    def confirm(message):
        answer = Queue()
        events.put(("ask", (message, answer)))
        if not answer.get():
            raise ValueError("Cancelled before writing.")

    def start(action):
        nonlocal busy
        if busy:
            return
        selected = port.get()
        if action not in ("ports", "check", "dry") and not selected:
            messagebox.showinfo("USB port", "Select the Mega USB port first.")
            return
        if action in ("dry", "flash", "verify") and not image.get():
            choose()
            if not image.get():
                return
        source = Path(image.get())
        backup = None
        if action in ("backup", "flash"):
            dest = filedialog.asksaveasfilename(title="New backup file for this TV", defaultextension=".bin")
            if not dest:
                return
            backup = Path(dest)
        busy = True
        for widget in controls:
            widget.state(["disabled"])
        status.set("Working… Keep USB and power connected.")

        def work():
            try:
                if action == "ports":
                    events.put(("ports", list(ports())))
                else:
                    execute("flash" if action == "dry" else action, selected, source, backup,
                            action == "dry", report, confirm)
            except Exception as exc:
                events.put(("error", str(exc)))
            finally:
                events.put(("done", None))

        Thread(target=work).start()

    def poll():
        nonlocal busy
        try:
            while True:
                kind, value = events.get_nowait()
                if kind == "ask":
                    message, answer = value
                    answer.put(messagebox.askyesno("Confirm flash", message, icon="warning", default="no"))
                elif kind == "done":
                    for widget in controls:
                        widget.state(["!disabled"])
                    busy = False
                elif kind == "ports":
                    chooser["values"] = value
                    if port.get() not in value:
                        port.set("")
                    status.set("Select the Mega USB port." if value else "No USB serial ports found. Connect the Mega and rescan.")
                else:
                    line = ("Stopped. " if kind == "error" else "") + value
                    status.set(line.splitlines()[0][:110] if line else "Stopped.")
                    append(line)
        except Empty:
            pass
        root.after(80, poll)

    def close():
        if busy:
            messagebox.showinfo("Operation in progress", "Wait for the current operation before closing.")
        else:
            root.destroy()

    root.protocol("WM_DELETE_WINDOW", close)
    root.after(0, poll)
    start("ports")
    root.mainloop()
