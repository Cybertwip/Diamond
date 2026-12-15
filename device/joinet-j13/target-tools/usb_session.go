// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"errors"
	"fmt"
	"os"
	"strconv"
	"time"
)

// A local mode selection remains valid while Android intentionally drops
// the pull-up. Host configuration gates the serial service, not the menu.
type usbSession struct {
	run            string
	g              *gadget
	debug          func(bool) error
	hid            func(string, bool) error
	profile        string
	token, mode    string
	seen, retried  bool
	lost, deadline time.Time
}

func (s *usbSession) publish(name, value string) {
	if err := publishRadio(s.run+name, value+"\n"); err != nil {
		fmt.Fprintln(os.Stderr, err)
	}
}

func (s *usbSession) renew(now time.Time) {
	s.token = strconv.FormatInt(now.UnixNano(), 10)
	s.publish("attachment", s.token)
}

func (s *usbSession) selectMode(next string, now time.Time) error {
	if err := s.debug(false); err != nil {
		return err
	}
	s.mode, s.seen, s.retried = "", false, false
	s.lost, s.deadline = time.Time{}, time.Time{}
	if s.profile != "" {
		if err := s.hid(s.profile, false); err != nil {
			return err
		}
		s.profile = ""
	}
	if next == "vault" || next == "hid" {
		if s.hid == nil || (next == "vault" && field(s.run+"vault-ready") != "1") {
			return errors.New("USB profile is unavailable")
		}
		if err := s.g.configure("charge"); err != nil {
			return err
		}
		if next == "hid" {
			os.Remove(s.run + "touch-pad")
		}
		s.profile = next
		if err := s.hid(next, true); err != nil {
			return err
		}
	} else if err := s.g.configure(next); err != nil {
		return err
	}
	s.mode = next
	// A storage host may take arbitrarily long to enumerate or reset the
	// bus. Rebinding on a timer yanks the disk from the host during probe.
	if next == "debug" {
		s.deadline = now.Add(6 * time.Second)
	}
	if s.token == "" {
		s.renew(now)
	}
	s.publish("debug-available", "enabled")
	s.publish("mode-state", next)
	return nil
}

func (s *usbSession) passive(now time.Time, reason string) {
	if err := s.selectMode("standard", now); err != nil {
		// ACM is optional for Charge Only and HID. Keep the local picker
		// usable even if the stock serial function fails to bind.
		if s.profile == "" && s.selectMode("charge", now) == nil {
			s.publish("mode-error", "USB serial unavailable: "+err.Error())
			return
		}
		// Let late modules probe without spinning in a blocking restore loop.
		s.deadline = now.Add(2 * time.Second)
		os.Remove(s.run + "mode-state")
		s.token = ""
		os.Remove(s.run + "attachment")
		reason = "USB waiting for driver: " + err.Error()
	}
	s.publish("mode-error", reason)
}

// Claim only the file we process. A tap during re-enumeration can already
// have installed the next request by the time the first one completes.
func (s *usbSession) request(now time.Time) bool {
	p := s.run + "mode-processing"
	if err := os.Rename(s.run+"mode-request", p); err != nil {
		return false
	}
	defer os.Remove(p)
	b, err := os.ReadFile(p)
	if err != nil {
		s.publish("mode-error", err.Error())
		return true
	}
	next, err := usbRequest(s.token, string(b))
	if err != nil {
		s.publish("mode-error", err.Error())
		return true
	}
	if next == "hid" && (s.hid == nil || field(s.run+"pad-available") != "enabled") {
		s.publish("mode-error", "USB gamepad is unavailable")
		return true
	}
	if next == "vault" && (s.hid == nil || field(s.run+"vault-ready") != "1") {
		s.publish("mode-error", "Vault needs the USB key driver and a saved PIN")
		return true
	}
	// selectMode stops serial I/O and releases the read-only RAM disk
	// before handing the controller to HID. Never race a second rebind.
	if s.mode != next {
		s.publish("mode-error", "")
		s.publish("switching", next)
		defer os.Remove(s.run + "switching")
		if err := s.selectMode(next, now); err != nil {
			if s.mode != "" {
				s.publish("mode-error", "USB mode unchanged: "+err.Error())
				return true
			}
			s.passive(now, "USB mode failed: "+err.Error())
			return true
		}
	}
	s.publish("mode-error", "")
	return true
}

func (s *usbSession) tick(now time.Time) {
	if s.mode == "" {
		if !now.Before(s.deadline) {
			s.passive(now, "")
		}
		return
	}
	// Honor a queued local choice before a disconnect timer can invalidate
	// it. In particular a PC -> Charge -> Vault sequence needs no host ACK.
	if s.request(now) {
		return
	}
	if s.profile != "" {
		// The selected HID driver owns the UDC. android0 is absent by design.
		if s.mode == "vault" && field(s.run+"vault-ready") != "1" {
			s.passive(now, "")
		}
		return
	}
	state := field(s.g.root + "state")
	enabled := field(s.g.root + "enable")
	connected := enabled == "1" && (state == "CONFIGURED" || state == "SUSPENDED")
	if s.mode != "charge" && !connected {
		s.debug(false)
		if s.seen && state == "DISCONNECTED" {
			if s.lost.IsZero() {
				s.lost = now
			} else if now.Sub(s.lost) >= 3*time.Second {
				s.renew(now)
				s.seen = false
				if s.mode != "standard" {
					s.passive(now, "")
				}
				return
			}
		} else {
			s.lost = time.Time{}
		}
	}
	if s.mode == "charge" {
		if enabled == "1" {
			if err := s.selectMode("charge", now); err != nil {
				s.passive(now, err.Error())
			}
		}
		return
	}
	if connected {
		s.seen, s.lost, s.deadline = true, time.Time{}, time.Time{}
		s.debug(s.mode == "debug")
		return
	}
	if !s.deadline.IsZero() && !now.Before(s.deadline) {
		if !s.retried {
			if err := s.selectMode(s.mode, now); err == nil {
				s.retried = true
				return
			}
		}
		s.passive(now, "USB host did not configure the selected mode")
	} else if s.mode == "standard" && enabled != "1" {
		s.passive(now, "")
	}
}
