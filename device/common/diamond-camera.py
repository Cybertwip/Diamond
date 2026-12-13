#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Diamond Camera: explicit local capture or one user-entered network stream."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import ctypes
import fcntl
import os
from pathlib import Path
import re
import shutil
import signal
import stat
import struct
import subprocess
import sys
import threading
import time
import tkinter as tk
from urllib.parse import parse_qsl, urlsplit
import uuid
import zlib

BG, RAIL, PANEL, INK = "#0a0c10", "#12161c", "#20262e", "#f5f8fc"
MUTED, ACCENT, LINE = "#aebac8", "#ffe06e", "#363e47"
V4L2_QUERYCAP = 0x80685600
VIDEO_CAPTURE, VIDEO_CAPTURE_MPLANE, DEVICE_CAPS = 0x1, 0x1000, 0x80000000
VIDEO_NODE = re.compile(r"video[0-9]{1,4}\Z", re.ASCII)
NET_FORMATS = "rtsp,image2,mjpeg,mpjpeg,matroska,avi,flv,mov,mpegts,h264,hevc,asf"
PROBE_TIMEOUT, STALL_TIMEOUT = 10.0, 8.0
FEEDS = 2
SD_OUTPUT = Path("/tmp/diamond-camera")
DECODER_WRAPPER = "--diamond-internal-decoder"
PR_SET_PDEATHSIG, PR_SET_NO_NEW_PRIVS = 1, 38


@dataclass(frozen=True)
class Source:
    kind: str
    address: str
    label: str
    detail: str = ""
    channel: int | None = None
    usb: bool = False


def camera_inputs(fd):
    """Drivers can expose front and rear sensors on the same capture node."""
    inputs = []
    for index in range(16):
        # struct v4l2_input, including trailing alignment on ARM EABI.
        data = bytearray(80)
        struct.pack_into("=I", data, 0, index)
        try:
            fcntl.ioctl(fd, 0xc050561a, data, True)  # VIDIOC_ENUMINPUT
        except OSError:
            break
        if struct.unpack_from("=I", data, 36)[0] == 2:  # V4L2_INPUT_TYPE_CAMERA
            name = data[4:36].split(b"\0", 1)[0].decode("utf8", "replace").strip()
            inputs.append((index, name or f"Lens {index+1}"))
    return inputs if len(inputs) > 1 else [(None, "")]


def next_lens(devices, current, occupied):
    """Prefer the other internal lens. Exclusive nodes belong to one feed."""
    choices = [s for s in devices if s.address not in occupied]
    if current and not current.usb and sum(not s.usb for s in choices) > 1:
        choices = [s for s in choices if not s.usb]
    if current not in choices or len(choices) < 2:
        return None
    return choices[(choices.index(current) + 1) % len(choices)]


def capture_devices(directory=Path("/dev")):
    devices = []
    for node in directory.glob("video*"):
        if not VIDEO_NODE.fullmatch(node.name):
            continue
        fd = -1
        try:
            fd = os.open(node, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC)
            if not stat.S_ISCHR(os.fstat(fd).st_mode):
                continue
            cap = bytearray(104)
            fcntl.ioctl(fd, V4L2_QUERYCAP, cap, True)
            caps, effective = struct.unpack_from("=II", cap, 84)
            if not (effective if caps & DEVICE_CAPS else caps) & (VIDEO_CAPTURE | VIDEO_CAPTURE_MPLANE):
                continue
            name = cap[16:48].split(b"\0", 1)[0].decode("utf-8", "replace")
            name = " ".join(name.split()) or "Camera"
            bus = cap[48:80].split(b"\0", 1)[0]
            kind = "USB camera" if bus.startswith(b"usb") else "Device camera"
            for channel, lens in camera_inputs(fd):
                devices.append(Source("local", str(node), lens or name, f"{kind} · {node.name}",
                                      channel, bus.startswith(b"usb")))
        except OSError:
            continue
        finally:
            if fd >= 0:
                os.close(fd)
    return sorted(devices, key=lambda source: int(Path(source.address).name[5:]))


def network_source(raw):
    url = raw.strip()
    invalid = ValueError("Enter an RTSP, HTTP or HTTPS camera address.")
    if not url or len(url) > 1024 or any(ord(c) < 33 or ord(c) > 126 for c in url):
        raise invalid
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError:
        raise invalid from None
    if (parsed.scheme not in {"rtsp", "http", "https"} or not parsed.hostname or
            "\\" in url or "#" in url or port == 0 or "%" in parsed.hostname):
        raise invalid
    if (parsed.username is not None or parsed.password is not None or
            any(re.search(r"(pass|credential|auth|token|secret|api.?key|^user(name)?$)", name, re.I)
                for name, _ in parse_qsl(parsed.query, keep_blank_values=True))):
        raise ValueError("Use a camera URL without embedded credentials.")
    return Source("network", url, "Network camera", parsed.scheme.upper() + " stream")


def frame_size(area_width, area_height):
    """Respect the feed's aspect ratio inside a bounded preview canvas."""
    width = 2 * (min(480, max(112, area_width)) // 2)
    height = 2 * (min(288, max(96, area_height)) // 2)
    return width, height


def ffmpeg_command(executable, source, width, height):
    cmd = [executable, "-nostdin", "-hide_banner", "-loglevel", "error", "-max_alloc", "67108864",
           "-threads", "1", "-filter_threads", "1"]
    if source.kind == "local":
        if not VIDEO_NODE.fullmatch(Path(source.address).name) or Path(source.address).parent != Path("/dev"):
            raise ValueError("The selected camera is not a valid video device.")
        cmd += ["-f", "v4l2"]
        if source.channel is not None:
            cmd += ["-channel", str(source.channel)]
    elif source.kind == "network":
        cmd += ["-rw_timeout", "5000000", "-protocol_whitelist", "tcp,tls,udp,rtp,http,https",
                "-format_whitelist", NET_FORMATS, "-probesize", "1048576", "-analyzeduration", "3000000"]
        if source.address.lower().startswith("rtsp:"):
            cmd += ["-rtsp_transport", "tcp", "-allowed_media_types", "video"]
    else:
        raise ValueError("Unsupported camera source.")
    scaler = (f"fps=10,scale={width}:{height}:force_original_aspect_ratio=decrease,"
              f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1")
    return cmd + ["-i", source.address, "-map", "0:v:0", "-an", "-sn", "-dn", "-vf", scaler,
                  "-c:v", "rawvideo", "-pix_fmt", "rgb24", "-threads", "1", "-f", "rawvideo", "pipe:1"]


def stream_environment():
    # The entered address is the target. Don't leak it through inherited proxy config.
    return {k: v for k, v in os.environ.items() if k.lower() not in
            {"http_proxy", "https_proxy", "all_proxy", "no_proxy", "ffreport"}}


def decoder_child(parent, command):
    """Arm the parent's death signal before replacing this process with FFmpeg."""
    # preexec_fn is unsafe once Camera has reader/cleanup threads. The short
    # Python wrapper is exec'd first; there is no shell or long-lived relay.
    if parent <= 1 or not command or Path(command[0]).name != "ffmpeg" or not os.path.isabs(command[0]):
        return 125
    libc = ctypes.CDLL(None, use_errno=True)
    prctl = libc.prctl
    prctl.argtypes = (ctypes.c_int,) + (ctypes.c_ulong,) * 4
    prctl.restype = ctypes.c_int
    if (prctl(PR_SET_PDEATHSIG, signal.SIGKILL, 0, 0, 0) or os.getppid() != parent or
            prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0)):
        # A parent could have died before the wrapper registered. Fail
        # closed when reparented or if the kernel cannot enforce the guard.
        return 125
    try:
        os.execv(command[0], command)
    except OSError:
        return 126


class Preview:
    def __init__(self, command, width, height):
        self.width, self.height = width, height
        self.started = time.monotonic()
        self.last_frame = self.started
        self.newest = None
        self.cancelled = False
        decoder = shutil.which(command[0])
        if not decoder:
            raise OSError("Camera decoder is not installed.")
        wrapper = [sys.executable, "-I", "-S", str(Path(__file__).resolve()), DECODER_WRAPPER,
                   str(os.getpid()), os.path.abspath(decoder), *command[1:]]
        self.process = subprocess.Popen(wrapper, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, env=stream_environment())
        threading.Thread(target=self._read, name="camera-frames", daemon=True).start()

    def _read(self):
        stream = self.process.stdout
        try:
            while not self.cancelled:
                frame = stream.read(self.width * self.height * 3)
                if len(frame) != self.width * self.height * 3:
                    break
                self.last_frame = time.monotonic()
                self.newest = frame
        except OSError:
            pass
        finally:
            stream.close()

    def stop(self):
        if self.cancelled:
            return
        self.cancelled = True
        if self.process.poll() is None:
            self.process.terminate()
        threading.Thread(target=self._reap, name="camera-cleanup", daemon=True).start()

    def _reap(self):
        try:
            self.process.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()


def configured_output():
    if os.environ.get("DIAMOND_CAMERA_OUTPUT") == str(SD_OUTPUT) and SD_OUTPUT.is_mount():
        return SD_OUTPUT
    return None


def open_sd_output(directory):
    if os.environ.get("DIAMOND_CAMERA_OUTPUT") != str(SD_OUTPUT) or directory != SD_OUTPUT:
        raise OSError("Camera SD folder is not mounted.")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    fd = os.open(directory, flags)
    try:
        # The supervisor mounts ext4 SD beneath a private tmpfs. If it was
        # unmounted, the underlying empty directory has the tmpfs device ID.
        # Once verified, descriptor-relative I/O cannot race a later detach
        # or write into that empty underlying directory.
        if os.fstat(fd).st_dev == directory.parent.stat().st_dev:
            raise OSError("Camera SD folder is not mounted.")
    except BaseException:
        os.close(fd)
        raise
    return fd


def snapshot_rgb(directory, width, height, pixels):
    if width < 1 or height < 1 or len(pixels) != width * height * 3:
        raise ValueError("No complete frame is available.")
    stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    token = uuid.uuid4().hex
    target = f"Camera_{stamp}_{token[:12]}.png"
    temporary = f".diamond-camera-{token}"
    stride = 3 * width
    rows = b"".join(b"\x00" + pixels[i:i+stride] for i in range(0, len(pixels), stride))

    def chunk(name, value):
        return (struct.pack(">I", len(value)) + name + value +
                struct.pack(">I", zlib.crc32(name + value)))
    folder = open_sd_output(directory)
    owned = False
    published = False
    try:
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                     0o600, dir_fd=folder)
        owned = True
        with os.fdopen(fd, "wb") as output:
            output.write(b"\x89PNG\r\n\x1a\n")
            output.write(chunk(b"IHDR", struct.pack(">2I5B", width, height, 8, 2, 0, 0, 0)))
            output.write(chunk(b"IDAT", zlib.compress(rows, 3)))
            output.write(chunk(b"IEND", b""))
            output.flush()
            os.fsync(output.fileno())
        os.rename(temporary, target, src_dir_fd=folder, dst_dir_fd=folder)
        owned = False
        published = True
        os.fsync(folder)
    except OSError:
        if owned or published:
            try:
                os.unlink(temporary if owned else target, dir_fd=folder)
            except OSError:
                # A physically removed card may no longer support cleanup.
                pass
        raise
    finally:
        os.close(folder)
    return directory / target


@dataclass
class Feed:
    source: Source | None = None
    preview: Preview | None = None
    stopping: Preview | None = None
    frame: bytes | None = None
    image: tk.PhotoImage | None = None
    thumbnail: tk.PhotoImage | None = None
    message: str = "Preview is off"
    pending: Source | None = None


class LensControl(tk.Canvas):
    """Large touch targets with a vector shutter or camera reversal mark."""
    def __init__(self, parent, command, shutter=False):
        super().__init__(parent, width=66, height=66, bg=BG, bd=0, takefocus=True,
                         highlightthickness=1, highlightcolor=ACCENT, highlightbackground=BG)
        self.shutter, self.command = shutter, command
        self.pressed = False
        self.bind("<ButtonPress-1>", self.press)
        self.bind("<ButtonRelease-1>", self.release)
        self.bind("<Leave>", self.cancel)
        self.paint()

    def invoke(self):
        if self.cget("state") != "disabled":
            self.command()

    def press(self, _event):
        if self.cget("state") != "disabled":
            self.focus_set()
            self.pressed = True
            self.paint()

    def cancel(self, _event):
        self.pressed = False
        self.paint()

    def release(self, event):
        if self.pressed:
            self.cancel(event)
            self.invoke()

    def enable(self, enabled):
        self.configure(state="normal" if enabled else "disabled")
        self.paint()

    def paint(self):
        self.delete("all")
        color = INK if self.cget("state") != "disabled" else "#555e67"
        if self.shutter:
            self.create_oval(3, 3, 63, 63, outline=color, width=3)
            p = 13 if self.pressed else 8
            self.create_oval(p, p, 66-p, 66-p, fill=color, outline="")
        else:
            self.create_oval(7, 7, 59, 59, fill=LINE if self.pressed else PANEL, outline="")
            for direction in (1, -1):
                points = [(33+direction*x, 33+direction*y) for x, y in
                          [(-14, -4), (-9, -13), (3, -16), (12, -8)]]
                self.create_line(*points, fill=color, width=2, smooth=True, arrow="last",
                                 arrowshape=(6, 8, 5))
            self.create_rectangle(24, 27, 42, 39, width=2, outline=color)
            self.create_rectangle(29, 24, 36, 27, fill=color, outline="")
            self.create_oval(30, 30, 36, 36, outline=color, width=2)


class Camera:
    def __init__(self, root, discover=capture_devices, ffmpeg=None):
        self.root, self.discover = root, discover
        self.closing = False
        self.ffmpeg = ffmpeg or shutil.which("ffmpeg")
        self.mode = "local"
        self.devices = []
        self.index = 0
        self.feeds = [Feed() for _ in range(FEEDS)]
        self.tile_index = 0
        self.saved = None
        self.saving = False
        self.keys = False
        self.upper = False
        self.symbols = False
        self.output = configured_output()
        root.title("Diamond Camera")
        root.geometry(f"{root.winfo_screenwidth()}x{root.winfo_screenheight()}+0+0")
        root.configure(bg=BG)
        root.protocol("WM_DELETE_WINDOW", self.close)
        narrow = root.winfo_screenwidth() < 540
        self.top = tk.Frame(root, bg=BG)
        self.top.pack(fill="x", padx=12, pady=6)
        if not narrow:
            self.label(self.top, "CAMERA", 11, INK, BG, True).pack(side="left", padx=(0, 15))
        self.device_tab = self.button(self.top, "Device / USB", lambda: self.change_mode("local"))
        self.network_tab = self.button(self.top, "IP camera", lambda: self.change_mode("network"))
        self.exit = self.button(self.top, "Exit", self.close)
        self.device_tab.pack(side="left")
        self.network_tab.pack(side="left", padx=4)
        self.exit.pack(side="right")
        self.badge = self.label(self.top, "OFF", 9, MUTED, BG, True)
        self.badge.pack(side="right", padx=5)
        self.selector = tk.Frame(root, bg=RAIL)
        self.selector.pack(fill="x", padx=10)
        self.status = self.label(root, "", 9, MUTED, BG)
        self.status.configure(wraplength=max(220, root.winfo_screenwidth()-32), justify="center")
        self.status.pack(side="bottom", fill="x", padx=10, pady=(0, 6))
        self.deck = tk.Frame(root, bg=BG)
        self.deck.pack(side="bottom", fill="x", padx=10, pady=3)
        self.deck.columnconfigure((0, 2), weight=1, uniform="sides")
        feeds = tk.Frame(self.deck, bg=BG)
        feeds.grid(row=0, column=0, sticky="w")
        self.feed_buttons = [self.button(feeds, str(i+1) if narrow else f"Feed {i+1}",
                                         lambda i=i: self.select_tile(i)) for i in range(FEEDS)]
        for button in self.feed_buttons:
            button.pack(side="left", padx=2)
        self.capture = LensControl(self.deck, self.capture_photo, shutter=True)
        self.capture.grid(row=0, column=1)
        actions = tk.Frame(self.deck, bg=BG)
        actions.grid(row=0, column=2, sticky="e")
        self.rotate = LensControl(actions, self.switch_lens)
        self.rotate.pack(side="left")
        self.start = self.button(actions, "Preview", self.toggle, primary=True)
        self.start.pack(side="left", padx=2)
        self.body = tk.Frame(root, bg=BG)
        self.body.pack(fill="both", expand=True, padx=10, pady=(6, 0))
        self.canvas = tk.Canvas(self.body, bg="#050709", highlightthickness=0, width=1, height=1)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", self.paint)
        self.canvas.bind("<Button-1>", self.select_at)
        self.entry_var = tk.StringVar()
        for key in ("Left", "Right", "Up", "Down"):
            root.bind("<" + key + ">", self.navigate)
        root.bind("<Return>", self.activate)
        root.bind("<KP_Enter>", self.activate)
        root.bind("<space>", self.activate)
        root.bind("<Escape>", self.back)
        root.bind("<q>", self.back)
        root.bind("<F5>", lambda _e: self.refresh(True))
        root.update_idletasks()
        self.refresh(True)
        self.build_selector()
        self.canvas.focus_set()
        self.tick_timer = root.after(50, self.tick)
        self.refresh_timer = root.after(1700, self.periodic_refresh)

    @staticmethod
    def label(parent, text, size, fg=MUTED, bg=RAIL, bold=False):
        return tk.Label(parent, text=text, font=("DejaVu Sans", size, "bold" if bold else "normal"),
                        fg=fg, bg=bg, bd=0)

    @staticmethod
    def button(parent, text, command, primary=False, small=False):
        return tk.Button(parent, text=text, command=command, font=("DejaVu Sans", 10, "bold"),
                         bg=ACCENT if primary else PANEL, fg=BG if primary else INK,
                         disabledforeground="#7488a0", activebackground="#b6e9ff",
                         activeforeground=BG, relief="flat", bd=0, highlightthickness=2,
                         highlightbackground=LINE, highlightcolor=ACCENT, takefocus=True,
                         padx=6 if small else 10, pady=4 if small else 8)

    def set_status(self, message):
        self.status.configure(text=message)

    def refresh(self, force=False):
        selected = self.devices[self.index] if self.devices else None
        found = self.discover()
        if not force and found == self.devices:
            return
        self.devices = found
        self.index = next((i for i, d in enumerate(found) if d == selected), 0)
        if self.mode == "local" and hasattr(self, "source_label") and self.source_label.winfo_exists():
            self.update_source()
        for index, feed in enumerate(self.feeds):
            if (feed.preview and feed.source and feed.source.kind == "local" and
                    feed.source not in found):
                self.stop("Camera disconnected. Reconnect it, then start preview.", index)
        if force and self.mode == "local" and not self.selected.preview:
            self.set_status("Preview to start  ·  Circular shutter saves to SD" if found else
                            "Connect a USB camera or choose IP camera.")

    def periodic_refresh(self):
        self.refresh()
        self.refresh_timer = self.root.after(1700, self.periodic_refresh)

    def change_mode(self, mode):
        if mode == self.mode:
            return
        self.hide_keys()
        self.mode = mode
        self.keys = False
        self.build_selector()
        self.set_status("Enter an RTSP or direct HTTP(S) video address." if mode == "network" else
                        "Select a device, then start preview.")

    def build_selector(self):
        if self.keys:
            self.hide_keys()
        for widget in self.selector.winfo_children():
            widget.destroy()
        self.device_tab.configure(bg=ACCENT if self.mode == "local" else PANEL,
                                  fg=BG if self.mode == "local" else INK)
        self.network_tab.configure(bg=ACCENT if self.mode == "network" else PANEL,
                                   fg=BG if self.mode == "network" else INK)
        self.sidebar_controls = []
        if self.mode == "local":
            prev = self.button(self.selector, "‹", lambda: self.select(-1))
            next_ = self.button(self.selector, "›", lambda: self.select(1))
            refresh = self.button(self.selector, "Refresh", lambda: self.refresh(True))
            prev.pack(side="left", padx=4, pady=4)
            refresh.pack(side="right", padx=4)
            next_.pack(side="right")
            self.source_label = self.label(self.selector, "", 11, INK, RAIL, True)
            self.source_label.pack(fill="x", padx=6)
            self.source_detail = self.label(self.selector, "", 8, MUTED)
            self.source_detail.pack(fill="x", padx=6)
            self.sidebar_controls.extend([prev, next_, refresh])
            self.update_source()
        else:
            self.label(self.selector, "URL", 9, ACCENT, RAIL, True).pack(side="left", padx=10)
            keyboard = self.button(self.selector, "Keyboard", self.show_keys)
            keyboard.pack(side="right", padx=4)
            entry = tk.Entry(self.selector, textvariable=self.entry_var, font=("DejaVu Sans", 11),
                             relief="flat", bg=BG, fg=INK, insertbackground=ACCENT,
                             highlightthickness=2, highlightbackground=LINE, highlightcolor=ACCENT)
            entry.pack(side="left", fill="x", expand=True, padx=4, pady=5, ipady=7)
            self.entry = entry
            self.sidebar_controls.extend([entry, keyboard])
        self.action_state()
        self.paint()

    def show_keys(self):
        if self.keys:
            self.hide_keys()
            return
        self.keys = True
        self.canvas.pack_forget()
        self.keyboard = tk.Frame(self.body, bg=RAIL)
        self.keyboard.pack(side="left", fill="both", expand=True)
        self.key_controls = []
        head = self.label(self.keyboard, "STREAM ADDRESS", 9, ACCENT, RAIL, True)
        head.pack(anchor="w", padx=8, pady=(6, 2))
        self.draw_keys()

    def draw_keys(self):
        for widget in self.keyboard.winfo_children()[1:]:
            widget.destroy()
        self.key_controls = []
        self.key_rows = []
        chars_by_row = ("1234567890", "?&=%_+-~", "@!$'(),", "[]:/.;*") if self.symbols else (
            "1234567890", "qwertyuiop", "asdfghjkl", "zxcvbnm.:/")
        for chars in chars_by_row:
            row = tk.Frame(self.keyboard, bg=RAIL)
            row.pack(fill="both", expand=True, padx=4)
            keys = []
            for char in chars:
                char = char.upper() if self.upper else char
                button = self.button(row, char, lambda c=char: self.type_key(c), small=True)
                button.configure(padx=1)
                button.pack(side="left", fill="both", expand=True, padx=1, pady=1)
                self.key_controls.append(button)
                keys.append(button)
            self.key_rows.append(keys)
        row = tk.Frame(self.keyboard, bg=RAIL)
        row.pack(fill="x", padx=4, pady=(2, 4))
        keys = []
        for key, action in (("http://", lambda: self.type_key("http://")),
                            ("rtsp://", lambda: self.type_key("rtsp://")),
                            ("Aa", self.toggle_case), ("#?", self.toggle_symbols), ("⌫", self.erase_key),
                            ("OK", self.hide_keys)):
            button = self.button(row, key, action, small=True)
            button.pack(side="left", fill="x", expand=True, padx=1)
            self.key_controls.append(button)
            keys.append(button)
        self.key_rows.append(keys)
        if self.key_controls:
            self.key_controls[0].focus_set()

    def toggle_case(self):
        self.upper = not self.upper
        self.draw_keys()

    def toggle_symbols(self):
        self.symbols = not self.symbols
        self.draw_keys()

    def type_key(self, char):
        if len(self.entry_var.get()) + len(char) <= 1024:
            self.entry.insert(tk.INSERT, char)

    def erase_key(self):
        pos = self.entry.index(tk.INSERT)
        if pos:
            self.entry.delete(pos - 1)

    def hide_keys(self):
        if self.keys:
            self.keyboard.destroy()
            self.canvas.pack(side="left", fill="both", expand=True)
            self.keys = False
            self.start.focus_set()

    def select(self, step):
        if self.devices:
            self.set_status("Use Preview on a free feed or switch the active lens.")
            self.index = (self.index + step) % len(self.devices)
            self.update_source()

    def update_source(self):
        if self.devices:
            current = self.devices[self.index]
            self.source_label.configure(text=current.label[:44])
            self.source_detail.configure(text=current.detail + f" · {self.index + 1}/{len(self.devices)}")
        else:
            self.source_label.configure(text="No local camera")
            self.source_detail.configure(text="Connect a capture device")
        self.action_state()

    @property
    def selected(self):
        return self.feeds[self.tile_index]

    def select_tile(self, index):
        self.tile_index = index
        if self.selected.source in self.devices and self.mode == "local":
            self.index = self.devices.index(self.selected.source)
            self.update_source()
        self.set_status(self.selected.message + (" · No SD card for photos" if self.output is None else ""))
        self.action_state()
        self.paint()

    def select_at(self, event):
        for index, (x, y, w, h) in enumerate(self.tile_rects()):
            if x <= event.x < x + w and y <= event.y < y + h:
                self.select_tile(index)
                self.feed_buttons[index].focus_set()
                return

    def tile_rects(self):
        width, height = self.canvas.winfo_width(), self.canvas.winfo_height()
        if not (self.feeds[1-self.tile_index].preview or self.feeds[1-self.tile_index].pending):
            return [(0, 0, width, height) if i == self.tile_index else (0, 0, 0, 0) for i in range(FEEDS)]
        gap = 4
        horizontal = width >= height * 1.15
        if horizontal:
            half = (width - gap) // 2
            return [(0, 0, half, height), (half + gap, 0, width - half - gap, height)]
        half = (height - gap) // 2
        return [(0, 0, width, half), (0, half + gap, width, height - half - gap)]

    def alternative(self):
        if self.mode != "local" or not self.devices or self.selected.stopping:
            return None
        active = self.selected.source or self.devices[self.index]
        used = {(f.source or f.pending).address for f in self.feeds
                if f is not self.selected and (f.source or f.pending)}
        return next_lens(self.devices, active, used)

    def switch_lens(self):
        source = self.alternative()
        if source is None:
            return
        self.index = self.devices.index(source)
        if self.selected.preview:
            # The old decoder must release the device before -channel changes.
            self.stop("Switching camera…")
            self.selected.pending = source
        else:
            self.set_status("Selected " + source.label + "  ·  Preview is off")
        self.update_source()

    def action_state(self):
        feed = self.selected
        running = feed.preview is not None
        label = "Stop" if running else ("Connect" if self.mode == "network" else "Preview")
        self.rotate.enable(self.alternative() is not None)
        allowed = running or (feed.stopping is None and (self.mode == "network" or self.devices))
        self.start.configure(text=label, state="normal" if allowed else "disabled")
        ready = running and feed.frame is not None and not self.saving and self.output is not None
        self.capture.enable(ready)
        live = sum(bool(f.frame) for f in self.feeds)
        pending = sum(bool(f.preview) for f in self.feeds)
        self.badge.configure(text=f"● {live} LIVE" if live else ("… " if pending else "OFF"),
                             fg="#68e0bb" if live else (ACCENT if pending else MUTED))
        for i, button in enumerate(self.feed_buttons):
            is_current = i == self.tile_index
            button.configure(bg=ACCENT if is_current else PANEL, fg=BG if is_current else INK)

    def toggle(self):
        feed = self.selected
        if feed.preview:
            self.stop("Preview stopped. This camera is off.")
            return
        if feed.stopping or not self.ffmpeg:
            self.set_status("The camera decoder is not installed." if not self.ffmpeg else "Closing the previous camera …")
            return
        try:
            if self.mode == "local":
                if not self.devices:
                    return
                source = self.devices[self.index]
            else:
                source = network_source(self.entry_var.get())
            self.open_source(self.tile_index, source)
        except ValueError as error:
            self.set_status(str(error))

    def open_source(self, index, source):
        feed = self.feeds[index]
        if self.closing or (source.kind == "local" and source not in self.devices):
            return
        try:
            if any(f.source and f.source.address == source.address for f in self.feeds):
                self.set_status("This camera is already in another feed.")
                return
            if index == self.tile_index:
                self.hide_keys()
            self.root.update_idletasks()
            _x, _y, w, h = self.tile_rects()[index]
            width, height = frame_size(w - 8, h - 34)
            feed.preview = Preview(ffmpeg_command(self.ffmpeg, source, width, height), width, height)
            feed.source = source
        except (OSError, ValueError) as error:
            self.set_status(str(error) if isinstance(error, ValueError) else "Could not start the camera decoder.")
            return
        feed.message = "Opening camera…"
        if index == self.tile_index:
            self.set_status(feed.message)
        self.action_state()
        self.paint()

    def stop(self, message="Preview is off", index=None):
        index = self.tile_index if index is None else index
        feed = self.feeds[index]
        if feed.preview:
            feed.preview.stop()
            feed.stopping = feed.preview
            feed.preview = None
        feed.source = feed.pending = None
        feed.frame = None
        feed.image = feed.thumbnail = None
        feed.message = message
        if index == self.tile_index:
            self.set_status(message)
        self.action_state()
        self.paint()

    def capture_photo(self):
        feed = self.selected
        if self.output is None:
            self.set_status("Insert the app SD card and reopen Camera to save photos.")
            return
        if not feed.preview or feed.frame is None or self.saving:
            return
        self.saving, self.saved = True, None
        args = self.output, feed.preview.width, feed.preview.height, feed.frame
        self.set_status(f"Saving a photo from feed {self.tile_index + 1} …")
        self.action_state()

        def save():
            try:
                self.saved = snapshot_rgb(*args).name
            except (OSError, ValueError):
                self.saved = ""
        threading.Thread(target=save, name="camera-snapshot", daemon=True).start()

    def tick(self):
        needs_paint = False
        for index, feed in enumerate(self.feeds):
            if feed.stopping and feed.stopping.process.poll() is not None:
                feed.stopping = None
                if feed.pending is not None:
                    self.open_source(index, feed.pending)
                    feed.pending = None
                self.action_state()
            if not feed.preview:
                continue
            current = feed.preview
            frame = current.newest
            if frame is not None and frame is not feed.frame:
                first = feed.frame is None
                feed.frame = frame
                self.update_image(feed)
                needs_paint = True
                if first:
                    feed.message = "Live preview"
                    if index == self.tile_index:
                        self.set_status("Live preview · Ready to capture." if self.output else
                                        "Live preview · Insert the app SD card to save photos.")
                    self.action_state()
            delay = time.monotonic() - current.last_frame
            if current.process.poll() is not None or delay > (STALL_TIMEOUT if frame else PROBE_TIMEOUT):
                if frame:
                    message = "Camera disconnected or video stopped."
                elif feed.source.kind == "local":
                    message = "Could not open this camera. Check access or whether another app is using it."
                else:
                    message = "No video received. Check the stream address and connection."
                self.stop(message, index)
        if self.saving and self.saved is not None:
            self.saving = False
            self.set_status("Saved to SD Camera · " + self.saved if self.saved else "Could not save. Check SD storage.")
            self.action_state()
        if needs_paint:
            self.paint()
        self.tick_timer = self.root.after(50, self.tick)

    def update_image(self, feed):
        width, height = feed.preview.width, feed.preview.height
        feed.image = tk.PhotoImage(master=self.root, data=f"P6\n{width} {height}\n255\n".encode() + feed.frame, format="PPM")

    def paint(self, _event=None):
        canvas = self.canvas
        if not canvas.winfo_ismapped() or self.keys:
            return
        canvas.delete("preview")
        for i, (x, y, w, h) in enumerate(self.tile_rects()):
            if min(w, h) < 10:
                continue
            feed = self.feeds[i]
            color = ACCENT if i == self.tile_index else MUTED
            cx, cy = x+w//2, y+h//2
            def stroke(*points, ink=color):
                canvas.create_line(*points, fill=ink, width=2, tags="preview")

            if feed.image is not None:
                image = feed.image
                factor = max((image.width()+w-1)//w, (image.height()+h-1)//h, 1)
                if factor > 1:
                    feed.thumbnail = image.subsample(factor)
                    image = feed.thumbnail
                canvas.create_image(cx, cy, image=image, tags="preview")
            else:
                canvas.create_rectangle(x, y, x+w, y+h, fill="#0c1117", outline="", tags="preview")
                for fraction in (1, 2):
                    stroke(x+w*fraction//3, y, x+w*fraction//3, y+h, ink="#151d26")
                    stroke(x, y+h*fraction//3, x+w, y+h*fraction//3, ink="#151d26")
                if h > 160:
                    for radius, ink in ((32, LINE), (23, MUTED), (15, LINE), (6, color)):
                        canvas.create_oval(cx-radius, cy-16-radius, cx+radius, cy-16+radius,
                                           outline=ink, width=2, tags="preview")
                    for a in range(0, 360, 30):
                        canvas.create_arc(cx-28, cy-44, cx+28, cy+12, start=a, extent=4,
                                          outline=MUTED, style="arc", width=2, tags="preview")
                canvas.create_text(cx, cy+(43 if h>160 else 5), text=feed.message, fill=MUTED,
                                   width=w-26, justify="center", font=("DejaVu Sans", 10), tags="preview")
            # Focus corners sit outside the central subject and the saved frame.
            for a, b in ((1, 1), (-1, 1), (1, -1), (-1, -1)):
                px, py = cx-a*(w//2-8), cy-b*(h//2-8)
                stroke(px+14*a, py, px, py, px, py+14*b)
            label = feed.source.label if feed.source else "Ready"
            canvas.create_text(x+23, y+24, text=f"{i+1:02}   {label[:max(6, (w-84)//9)]}",
                               anchor="w", fill=INK, font=("DejaVu Sans", 9, "bold"), tags="preview")

    def controls(self):
        if self.keys:
            return self.key_controls
        return [self.device_tab, self.network_tab, *self.sidebar_controls, *self.feed_buttons, self.start, self.capture, self.rotate, self.exit]

    def navigate(self, event):
        active = self.root.focus_get()
        if self.keys and active in self.key_controls:
            row, col = next((i, keys.index(active)) for i, keys in enumerate(self.key_rows) if active in keys)
            if event.keysym in ("Up", "Down"):
                row = (row + (-1 if event.keysym == "Up" else 1)) % len(self.key_rows)
                col = min(col, len(self.key_rows[row]) - 1)
            else:
                col = (col + (-1 if event.keysym == "Left" else 1)) % len(self.key_rows[row])
            self.key_rows[row][col].focus_set()
            return "break"
        if isinstance(active, tk.Entry) and event.keysym in ("Left", "Right"):
            return None
        controls = [control for control in self.controls() if str(control.cget("state")) != "disabled"]
        prev = -1 if event.keysym in ("Up", "Left") else 1
        if controls:
            index = controls.index(active) if active in controls else (-1 if prev > 0 else 0)
            controls[(index + prev) % len(controls)].focus_set()
        return "break"

    def activate(self, event):
        active = self.root.focus_get()
        if isinstance(active, (tk.Button, LensControl)) and active in self.controls():
            active.invoke()
        elif isinstance(active, tk.Entry):
            if event.keysym == "space":
                return "break"
            self.toggle()
        elif self.selected.preview:
            self.capture_photo()
        else:
            self.toggle()
        return "break"

    def back(self, event):
        if event.keysym == "q" and isinstance(self.root.focus_get(), tk.Entry):
            return None
        if self.keys:
            self.hide_keys()
        elif self.selected.preview:
            self.stop("Preview stopped. This camera is off.")
        else:
            self.close()
        return "break"

    def close(self):
        if self.closing:
            return
        self.closing = True
        self.root.after_cancel(self.tick_timer)
        self.root.after_cancel(self.refresh_timer)
        children = []
        for feed in self.feeds:
            if feed.preview:
                feed.preview.stop()
            if feed.preview or feed.stopping:
                children.append((feed.preview or feed.stopping).process)
        # Reap even when the dashboard closes the last window immediately.
        for process in children:
            try:
                process.wait(timeout=0.15)
            except subprocess.TimeoutExpired:
                process.kill()
                try:
                    process.wait(timeout=0.1)
                except subprocess.TimeoutExpired:
                    pass  # parent-death guard remains armed if the device blocks
        self.root.destroy()


def install_shutdown_hooks(root, close):
    shutdown = False

    def request_close(_number, _frame):
        nonlocal shutdown
        shutdown = True

    def poll_signal():
        if shutdown:
            close()
        else:
            root.after(50, poll_signal)

    # Avoid calling Tk from an asynchronous Python signal callback.
    signal.signal(signal.SIGTERM, request_close)
    signal.signal(signal.SIGINT, request_close)
    root.after(50, poll_signal)


def main():
    root = tk.Tk()
    app = Camera(root)
    install_shutdown_hooks(root, app.close)
    root.mainloop()


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == DECODER_WRAPPER:
        parent = int(sys.argv[2]) if len(sys.argv) >= 3 and sys.argv[2].isascii() and sys.argv[2].isdecimal() else 0
        raise SystemExit(decoder_child(parent, sys.argv[3:]))
    main()
