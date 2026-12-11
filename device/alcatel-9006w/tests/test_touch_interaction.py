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

    def test_button_grows_without_changing_hit_region_or_leaving_frame(self):
        import tkinter as tk
        from comms_ui import Action
        root=tk.Tk();self.addCleanup(root.destroy)
        b=Action(root,'Tap',lambda:None,width=160,height=60);b.pack();root.update()
        bounds=lambda:b.bbox(b.find_withtag('art')[0])
        normal=bounds();size=(b.winfo_width(),b.winfo_height())
        p=SimpleNamespace(x=30,y=25)
        b._press(p);pressed=bounds()
        self.assertLess(pressed[0],normal[0]);self.assertLess(pressed[1],normal[1])
        self.assertGreater(pressed[2],normal[2]);self.assertGreater(pressed[3],normal[3])
        self.assertEqual((b.winfo_width(),b.winfo_height()),size)
        self.assertEqual(b.itemcget(b.find_withtag('art')[0],'outline'),'')
        b._release(p);self.assertEqual(bounds(),normal)
        b._press(p);b._cancel_press();self.assertEqual(bounds(),normal)

    def test_card_list_press_scale_cancels_on_drag_and_restores_on_release(self):
        import tkinter as tk
        from comms_ui import CardList
        root=tk.Tk();self.addCleanup(root.destroy)
        calls=[];b=CardList(root,on_select=lambda:calls.append(1));b.pack();root.update()
        b.set_rows([{'id':'a','title':'Example'},{'id':'b','title':'Other'}]);root.update()
        bounds=lambda:b.bbox(b.find_withtag('art')[0])
        normal=bounds();p=SimpleNamespace(x=40,y=22)
        b._down(p);self.assertLess(bounds()[0],normal[0]);self.assertEqual(b.pressed_id,'a')
        b._up(p);self.assertEqual(bounds(),normal);self.assertEqual(calls,[1]);self.assertIsNone(b.pressed_id)
        b._down(p);b._move(SimpleNamespace(x=70,y=22));b._up(p)
        self.assertEqual(bounds(),normal);self.assertEqual(calls,[1])
        b._down(p);b.set_rows([{'id':'b','title':'Other'}]);b._up(p)
        self.assertEqual(calls,[1]);self.assertIsNone(b.pressed_id)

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
