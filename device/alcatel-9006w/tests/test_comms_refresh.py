# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Communications layout and workflow regressions; no modem/network is used."""
import os
from pathlib import Path
import sys
import tkinter as tk
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "applications"))
from alice import Alice
from phone import Phone
from touchui import Window


class CallLabels(unittest.TestCase):
    def test_voice_hero_never_uses_a_ready_or_connected_placeholder(self):
        self.assertEqual(Phone.call_state({"state": "active"}), "Connected")
        self.assertEqual(Phone.call_state({"state": "incoming"}), "Incoming call")
        self.assertEqual(Phone.call_state({"state": "uncertain"}), "Call status unavailable")
        self.assertEqual(Phone.call_state({}), "No call in progress")


@unittest.skipUnless(os.environ.get("DISPLAY"), "requires an X11 test display")
class CommsRefresh(unittest.TestCase):
    def create(self, cls, viewport):
        with patch.object(Window, "poll", lambda self: None), patch.object(Alice, "poll", lambda self: None):
            app = cls()
        self.addCleanup(app.root.destroy)
        app.root.geometry(f"{viewport[0]}x{viewport[1]}+0+0")
        app.root.update()
        return app

    def settle(self, app):
        complete = tk.BooleanVar(master=app.root)
        app.root.after(210, lambda: complete.set(True))
        app.root.wait_variable(complete)
        app.root.update()

    def visible_inside_root(self, widget, root):
        self.assertTrue(widget.winfo_ismapped(), str(widget))
        self.assertGreaterEqual(widget.winfo_width(), 40, str(widget))
        self.assertGreaterEqual(widget.winfo_height(), 40, str(widget))
        x = widget.winfo_rootx() - root.winfo_rootx()
        y = widget.winfo_rooty() - root.winfo_rooty()
        self.assertGreaterEqual(x, 0)
        self.assertGreaterEqual(y, 0)
        self.assertLessEqual(x + widget.winfo_width(), root.winfo_width())
        self.assertLessEqual(y + widget.winfo_height(), root.winfo_height())

    def test_primary_actions_fit_on_both_pixi_viewports(self):
        for viewport in ((1024, 600), (600, 1024)):
            with self.subTest(viewport=viewport):
                phone = self.create(Phone, viewport)
                for tab in phone.tabs.values():
                    self.visible_inside_root(tab, phone.root)
                self.visible_inside_root(phone.dial_button, phone.root)
                phone.show("Messages")
                phone.show_keyboard(phone.body_text)
                self.settle(phone)
                self.visible_inside_root(phone.send_button, phone.root)
                alice = self.create(Alice, viewport)
                self.visible_inside_root(alice.inbox_button, alice.root)
                self.visible_inside_root(alice.contacts_button, alice.root)
                alice.new_message()
                self.settle(alice)
                self.visible_inside_root(alice.send_button, alice.root)
                self.assertTrue(alice.editor.winfo_ismapped())

    def test_phone_rejects_blank_sms_without_dispatch(self):
        phone = self.create(Phone, (1024, 600))
        phone.recipient.insert(0, "+15550102030")
        phone.body_text.insert("1.0", "  ")
        with patch.object(phone, "request") as request:
            phone.send_message()
            request.assert_not_called()

    def test_phone_marks_pending_and_keeps_a_newer_draft(self):
        phone = self.create(Phone, (1024, 600))
        phone.recipient.insert(0, "+15550102030")
        phone.body_text.insert("1.0", "Hello")
        def accept(method, args, callback):
            self.assertEqual(method, "messages.send")
            callback({"accepted": True, "operation_id": args["request_id"]})
            return True
        with patch.object(phone, "request", side_effect=accept):
            phone.send_message()
        self.assertEqual(phone.send_button.cget("state"), "disabled")
        phone.body_text.insert("end-1c", " again")
        phone.sms_outcome({"id": phone.pending_sms["request_id"], "state": "succeeded"})
        phone.root.update()
        self.assertEqual(phone.sms_count.cget("text"), "11 characters")
        self.assertEqual(phone.send_button.cget("state"), "normal")

    def test_phone_uses_original_recipient_when_device_accepts_late(self):
        phone = self.create(Phone, (1024, 600))
        phone.recipient.insert(0, "+15550102030")
        phone.body_text.insert("1.0", "Hello")
        with patch.object(phone, "request", return_value=True) as request:
            phone.send_message()
        _, args = request.call_args.args
        accepted = request.call_args.kwargs["callback"]
        phone.recipient.delete(0, "end")
        phone.recipient.insert(0, "+15550102040")
        accepted({"accepted": True, "operation_id": args["request_id"]})
        phone.sms_outcome({"id": args["request_id"], "state": "succeeded"})
        self.assertEqual(phone.body_text.get("1.0","end-1c"), "Hello")

    def test_alice_keyboard_highlights_then_activates_conversation(self):
        alice = self.create(Alice, (600, 1024))
        incoming = {"id":"demo", "number":"+15550102030", "text":"Hello",
                    "direction":"incoming", "unread":False}
        alice.render_page({"messages": [incoming], "more": True})
        self.assertEqual(alice.inbox_summary.cget("text"), "1 conversation")
        # Incomplete cursor metadata must not enable an invalid page request.
        self.assertEqual(alice.older_button.cget("state"), "disabled")
        def accept(method, args, callback, **kwargs):
            self.assertEqual(method, "inbox.get")
            callback(incoming)
            return True
        with patch.object(alice, "request", side_effect=accept) as request:
            alice.listbox._step(1)
            request.assert_not_called()
            alice.listbox._notify()
        self.assertEqual(alice.deck.current, "conversation")
        self.assertEqual(alice.detail_title.cget("text"), incoming["number"])
        self.assertEqual(alice.recipient.cget("state"), "readonly")

    def test_alice_preserves_draft_when_navigating_back_and_composing(self):
        alice = self.create(Alice, (1024, 600))
        alice.new_message()
        alice.recipient.insert(0, "+15550102030")
        alice.editor.insert("1.0", "Draft")
        alice.open_inbox()
        self.assertTrue(alice.inbox_button.selected)
        alice.new_message()
        alice.root.update()
        self.assertEqual(alice.deck.current, "conversation")
        self.assertFalse(alice.inbox_button.selected)
        self.assertEqual(alice.editor.get("1.0", "end-1c"), "Draft")
        self.assertEqual(alice.compose_count.cget("text"), "5 characters")


if __name__ == "__main__":
    unittest.main()
