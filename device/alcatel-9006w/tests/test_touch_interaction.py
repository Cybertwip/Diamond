# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Real Tk widgets on a test display; no hardware/service operations."""
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'applications'))

@unittest.skipUnless(os.environ.get('DISPLAY'), 'requires X11')
class TouchInteraction(unittest.TestCase):
    def test_button_releases_and_drag_cancels(self):
        import tkinter as tk
        from comms_ui import Action
        root=tk.Tk();self.addCleanup(root.destroy)
        calls=[];b=Action(root,'Tap',lambda:calls.append(1),width=100);b.pack();root.update()
        p=SimpleNamespace(x=20,y=20)
        b._press(p);self.assertTrue(b.pressed)
        b._release(p);self.assertFalse(b.pressed);self.assertEqual(calls,[1])
        b._press(p);b._move(SimpleNamespace(x=60,y=20));b._release(p)
        self.assertFalse(b.pressed);self.assertEqual(calls,[1])
        b._press(p);b._cancel_press();b._release(p)
        self.assertFalse(b.pressed);self.assertEqual(calls,[1])
        b._press(p);b.configure(state='disabled');b._release(p)
        self.assertFalse(b.pressed);self.assertEqual(calls,[1])

    def test_phone_swipe_back_preserves_draft(self):
        from phone import Phone
        from touchui import Window
        with patch.object(Window,'poll',lambda self:None):p=Phone()
        self.addCleanup(p.root.destroy);p.root.update()
        p.show('Messages');p.recipient.insert(0,'12345');p.show('Recent');p.root.update()
        p._gesture_back();p.root.update();self.assertEqual(p.page_name,'Messages')
        self.assertEqual(p.recipient.get(),'12345')
        p._gesture_back();p.root.update();self.assertEqual(p.page_name,'Dial')

    def test_alice_swipe_back_returns_to_inbox(self):
        from alice import Alice
        from touchui import Window
        with patch.object(Window,'poll',lambda self:None):a=Alice()
        self.addCleanup(a.root.destroy);a.root.update()
        a.open_conversation();a.root.update();self.assertEqual(a.deck.current,'conversation')
        a._gesture_back();a.root.update();self.assertEqual(a.deck.current,'inbox')
