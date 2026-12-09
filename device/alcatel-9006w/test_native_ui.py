"""Native UI event-loop regressions without opening a display or modem."""
import importlib.util
from pathlib import Path
import queue
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).parent / "applications"))
import touchui
from phone import Phone


class NativeUIRegressionTests(unittest.TestCase):
    def test_touch_keyboard_can_enter_every_printable_ascii_character(self):
        letters = "".join(touchui.LETTER_ROWS)
        available = set(letters + letters.upper() + "".join(touchui.SYMBOL_ROWS) + " ")
        self.assertTrue(set(map(chr, range(32, 127))) <= available)

    def test_destroyed_page_callback_does_not_stop_result_pump(self):
        w = object.__new__(touchui.Window)
        messages, callbacks = [], []
        w.message = SimpleNamespace(set=messages.append)
        w.message_label = SimpleNamespace(configure=lambda **kw: None)
        w.root = SimpleNamespace(after=lambda delay, fn: callbacks.append((delay, fn)))
        w.results = queue.Queue()
        w.busy = True
        def expired(result):
            raise touchui.tk.TclError("widget has been destroyed")
        w.results.put(({"message": "sent"}, None, expired, False))
        w.results.put(({"message": "next request"}, None, lambda result: messages.append("still working"), False))
        w.drain()
        self.assertFalse(w.busy)
        self.assertIn("still working", messages)
        self.assertEqual(callbacks[-1][0], 80)

    def test_sms_completion_does_not_clear_a_new_editor(self):
        p = object.__new__(Phone)
        edits, requests = [], []
        old = SimpleNamespace(get=lambda *args: "message", winfo_exists=lambda: False,
                              delete=lambda *args: edits.append("old"))
        p.body_text = old
        p.recipient = SimpleNamespace(get=lambda: "+15555550123")
        p.page_name = "Messages"
        p.message = SimpleNamespace(set=lambda text: None)
        p.hide_keyboard = lambda: None
        def request(method, args, callback):
            requests.append(callback)
            return True
        p.request = request
        p.send_message()
        p.body_text = SimpleNamespace(winfo_exists=lambda: True, delete=lambda *args: edits.append("new"))
        requests[0]({"message": "sent"})
        self.assertEqual(edits, [])


if __name__ == "__main__":
    unittest.main()
