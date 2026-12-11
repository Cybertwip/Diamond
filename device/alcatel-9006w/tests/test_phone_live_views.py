# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Real Tk geometry and dispatch tests; no modem or network is used."""
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "applications"))


@unittest.skipUnless(os.environ.get("DISPLAY"), "requires an X11 test display")
class PhoneViews(unittest.TestCase):
    def setUp(self):
        from phone import Phone
        from touchui import Window
        with patch.object(Window, "poll", lambda self: None):
            self.phone = Phone()
        self.addCleanup(self.phone.root.destroy)
        self.phone.root.update()
        self.phone.update_status({"phone": {"available": True, "registered": False,
            "operator": "Detected carrier", "registration_label": "Searching",
            "sim_present": True, "sim_card_present": True, "sim_application_state": "ready",
            "own_numbers": ["+15550102030"], "signal_percent": 52, "signal_recent": True,
            "voice_supported": True, "sms_supported": True, "ussd_supported": True,
            "ussd_state": 1, "sim_operator": "Home carrier", "calls": [], "messages": []}})
        self.phone.root.update()

    def test_number_and_reception_are_visible_before_registration(self):
        p=self.phone
        self.assertIn("+15550102030",p.own_number_label.cget("text"))
        self.assertIn("Searching",p.state_label.cget("text"))
        self.assertIn("52%",p.state_label.cget("text"))
        self.assertNotIn("Detected carrier",p.state_label.cget("text"))
        p.show("SIM");p.root.update()
        for value in ("SIM: Present", "Application: ready", "Home carrier", "+15550102030"):
            self.assertIn(value,p.sim_status.cget("text"))

    def test_ussd_reply_view_and_back_navigation(self):
        p=self.phone;p.number.insert(0,"*#99#")
        def request(method,args=None,callback=None,**kwargs):
            self.assertEqual(method,"phone.dial")
            self.assertEqual(args,{"number":"*#99#"})
            callback({"kind":"ussd","reply":"Example carrier reply"})
            return True
        with patch.object(p,"request",side_effect=request):
            p.dial()
        p.root.update()
        self.assertEqual(p.page_name,"USSD")
        self.assertIn("Example carrier reply",p.ussd_text.get("1.0","end"))
        p.phone.update({"ussd_state":3,"ussd_prompt":"Choose an option"});p.render_phone()
        self.assertEqual(p.ussd_send.cget("state"),"normal")
        self.assertEqual(p.ussd_cancel.cget("state"),"normal")
        p.show("Dial");p.root.update()
        self.assertEqual(p.page_name,"Dial")
        self.assertEqual(p.number.get(),"*#99#")
