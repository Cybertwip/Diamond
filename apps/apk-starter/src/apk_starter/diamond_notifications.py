"""System cards for the Diamond APK starter. Keep desktop GTK for other hosts."""
import json
import os
import socket
import threading

SOCKET = "/tmp/diamond-alerts/android"


def available(env):
    return env.get("DIAMOND_APK_ENVIRONMENT") == "1" and os.path.exists(SOCKET)


def _connect():
    client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        client.settimeout(0.35)
        client.connect(SOCKET)
        return client
    except OSError:
        client.close()
        raise


def _send(client, kind, title, body, *, seq=1, source="Android", **fields):
    packet = dict(kind=kind, id=1, seq=seq, source=source[:80], title=title[:220],
                  body=body[:900], **fields)
    client.sendall((json.dumps(packet, ensure_ascii=False) + "\n").encode("utf-8", "replace"))


def notify(env, title, body="", *, error=False, **fields):
    if not available(env):
        return False
    try:
        with _connect() as client:
            _send(client, "error" if error else "notice", title, body, **fields)
        return True
    except OSError:
        return False


def question(env, title, body, buttons, *, check="", checked=False, danger=False, **fields):
    """None means no Diamond support. A lost reply always takes the safe first choice."""
    if not available(env):
        return None
    fallback = (buttons[0][0], False)
    try:
        with _connect() as client:
            _send(client, "prompt", title, body, actions=[label[:64] for _, label in buttons],
                  check=check[:100], checked=bool(checked), danger=danger, **fields)
            # May stay on a locked device. Only an explicit response confirms.
            client.settimeout(None)
            with client.makefile("rb") as reader:
                reply = reader.readline(80)
            if not reply.endswith(b"\n"):
                return fallback
            key, seq, index, value = map(int, reply.split())
            if (key, seq) != (1, 1) or not 0 <= index < len(buttons) or value not in (0, 1):
                return fallback
            return buttons[index][0], bool(value and check)
    except (OSError, ValueError):
        return fallback


def present(dialog, env, buttons, destructive):
    """Route the launcher's dialogs without blocking its GTK event loop."""
    if not available(env):
        return False
    from gi.repository import GLib, Gtk
    check = dialog.extra
    if check is not None and not isinstance(check, Gtk.CheckButton):
        return False
    fields = dict(danger=destructive is not None, check=check.get_label() if check else "",
                  checked=check.get_active() if check else False)
    title, body = dialog.heading, dialog.body
    if "microG" in title and buttons[-1][0] == "ok":
        body = "Google services for apps, including push messages and sign-in."
    parent = dialog.get_transient_for()

    def respond(choice):
        if parent is not None and getattr(parent, "dialog", None) is dialog:
            if check is not None:
                check.set_active(choice[1])
            dialog.respond(choice[0])
        return GLib.SOURCE_REMOVE

    def wait():
        result = question(env, title, body, buttons, **fields)
        GLib.idle_add(respond, result or (buttons[0][0], False))

    threading.Thread(target=wait, name="Diamond dialog", daemon=True).start()
    return True


class Progress:
    """Replace one card for a running job. Closing the channel removes it."""
    def __init__(self, env, title, body):
        self.client, self.seq, self.title = None, 0, title
        if available(env):
            try:
                self.client = _connect()
                self.update(body)
            except OSError:
                self.close()

    def update(self, body):
        if self.client:
            self.seq += 1
            try:
                _send(self.client, "progress", self.title, body, seq=self.seq, progress=-1)
            except OSError:
                self.close()

    def close(self):
        if self.client:
            self.client.close()
            self.client = None
