// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"diamond/sdcheck"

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
	stock          func() error
	debug          func(bool) error
	hid            func(string, bool) error
	profile        string
	token, mode    string
	seen, retried  bool
	lost, deadline time.Time
	nextCardCheck  time.Time
	closeProfiles  func() error
	usbPower       func() string
	autoCharge     bool
	unplugged      time.Time
}

func (s *usbSession) publish(name, value string) {
	if err := publishRadio(s.run+name, value+"\n"); err != nil {
		fmt.Fprintln(os.Stderr, err)
	}
}

func (s *usbSession) renew(now time.Time) {
	s.token = strconv.FormatInt(now.UnixNano(), 10)
	s.publish("attachment", s.token)
	if s.g.card.path != "" {
		s.publish("pc-available", s.token)
	} else {
		os.Remove(s.run + "pc-available")
	}
}

func (s *usbSession) selectMode(next string, now time.Time) error {
	if next == "pc" && !s.g.canShare() {
		return errors.New("SD card unavailable or changed")
	}
	if err := s.debug(false); err != nil {
		return err
	}
	s.mode, s.seen, s.retried = "", false, false
	s.autoCharge, s.unplugged = false, time.Time{}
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
	} else {
		if next != "charge" && s.stock != nil {
			if err := s.stock(); err != nil {
				return err
			}
		}
		if err := s.g.configure(next); err != nil {
			return err
		}
	}
	s.mode = next
	// A storage host may take arbitrarily long to enumerate or reset the
	// bus. Rebinding on a timer yanks the disk from the host during probe.
	if next == "debug" {
		s.deadline = now.Add(6 * time.Second)
	}
	s.publish("mode-state", next)
	return nil
}

func (s *usbSession) passive(now time.Time, reason string) {
	if err := s.selectMode("standard", now); err != nil {
		s.fail(now, err)
		return
	}
	s.publish("mode-error", reason)
}

// Do not require a working ACM driver to recover from a failed handoff.
// Preserve the local control channel even if the old owner cannot release.
func (s *usbSession) fail(now time.Time, cause error) {
	if s.mode == "" {
		if err := s.selectMode("charge", now); err != nil {
			fmt.Fprintln(os.Stderr, "USB cleanup:", err)
			s.mode = "error"
			s.publish("mode-state", s.mode)
		}
	}
	s.publish("mode-error", cause.Error())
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
	// Stop serial I/O and release the card before handing the UDC to HID.
	if next == "charge" {
		// A manual choice stays in effect across cable changes.
		s.autoCharge = false
	}
	if s.mode != next {
		s.publish("mode-error", "")
		s.publish("switching", next)
		defer os.Remove(s.run + "switching")
		if next == "pc" && s.g.publicLock != "" {
			request, err := sdcheck.RequestPublicShare(s.g.publicLock, 3*time.Second)
			if err != nil {
				s.publish("mode-error", err.Error())
				return true
			}
			defer request.Close()
		}
		if err := s.selectMode(next, now); err != nil {
			s.fail(now, err)
			return true
		}
	}
	s.publish("mode-error", "")
	return true
}

// The shared power policy owns the idle timer. Only this process owns
// the gadget. Recheck the actual power input and data link at handoff.
func (s *usbSession) idleCharge(now time.Time, idle string) bool {
	if s.usbPower == nil {
		return false
	}
	if s.mode == "charge" && s.autoCharge {
		if s.usbPower() != "0" {
			s.unplugged = time.Time{}
		} else if s.unplugged.IsZero() {
			s.unplugged = now
		} else if now.Sub(s.unplugged) >= time.Second {
			s.renew(now)
			s.passive(now, "")
			return true
		}
	}
	if idle == "" || s.token != idle || s.mode != "standard" || s.g.lun != "" ||
		s.profile != "" || s.seen || s.usbPower() != "1" || field(s.g.root+"enable") != "1" ||
		field(s.g.root+"state") != "DISCONNECTED" {
		return false
	}
	if err := s.selectMode("charge", now); err != nil {
		s.fail(now, err)
	} else {
		s.autoCharge = true
	}
	return true
}

// Power control runs in a separate process. Hold USB mode requests until
// the reboot or until power control cancels its own request. Acknowledge
// only after the gadget has closed the disk and the SD writer has exited.
func (s *usbSession) shutdown(now time.Time) bool {
	token, err := os.ReadFile(s.run + "shutdown")
	if err != nil || len(token) == 0 {
		return false
	}
	if field(s.run+"ejected") == string(token) {
		return true
	}
	if s.g.lun != "" || s.mode == "pc" {
		if err := s.selectMode("charge", now); err != nil {
			s.publish("mode-error", err.Error())
			return true
		}
	}
	if s.closeProfiles != nil {
		// Releasing a lease removes its grant before fuse2fs finishes.
		// A timeout while the writable mount is closing must not look idle.
		s.publish("closing-profiles", string(token))
		if err := s.closeProfiles(); err != nil {
			s.publish("mode-error", err.Error())
			return true
		}
	}
	os.Remove(s.run + "closing-profiles")
	os.Remove(s.run + "mode-request")
	s.publish("ejected", string(token))
	return true
}

func prepareUSBShutdown(run string, timeout time.Duration) (func(), error) {
	if _, err := os.Stat(run + "attachment"); os.IsNotExist(err) {
		return func() {}, nil
	}
	token := strconv.FormatInt(time.Now().UnixNano(), 10)
	if err := publishRadio(run+"shutdown", token); err != nil {
		return nil, err
	}
	cancel := func() {
		if field(run+"shutdown") == token {
			os.Remove(run + "shutdown")
		}
	}
	until := time.Now().Add(timeout)
	for time.Now().Before(until) {
		if field(run+"ejected") == token {
			return cancel, nil
		}
		time.Sleep(25 * time.Millisecond)
	}
	// A stopped or absent USB worker with no exported disk must not
	// prevent a normal reboot.
	if _, err := os.Stat(run + "switching"); os.IsNotExist(err) &&
		field(run+"closing-profiles") != token && field("/run/diamond-sd-profiles") == "unavailable" &&
		field(run+"mode-state") != "pc" && field(run+"mode-state") != "error" {
		return cancel, nil
	}
	cancel()
	return nil, errors.New("USB storage did not finish closing")
}

func (s *usbSession) tick(now time.Time) {
	if s.shutdown(now) {
		return
	}
	if s.g.probe != nil && (s.mode == "pc" || !now.Before(s.nextCardCheck)) {
		s.nextCardCheck = now.Add(200 * time.Millisecond)
		if card := s.g.probe(); card != s.g.card {
			s.g.card = card
			s.renew(now)
			if s.mode == "pc" {
				if err := s.selectMode("charge", now); err != nil {
					s.fail(now, err)
				} else {
					s.publish("mode-error", "SD card removed or changed")
				}
				return
			}
		}
	}
	if s.mode == "pc" && s.g.lun != "" && field(s.g.root+s.g.lun+"file") == "" {
		// Host ejection closes the file even when the cable stays connected.
		s.renew(now)
		s.passive(now, "")
		return
	}
	if s.token == "" {
		s.renew(now)
	}
	if s.mode == "" {
		// Make the menu and Vault usable before loading any gadget. On
		// HID builds the first selection can claim the UDC directly.
		s.publish("debug-available", "enabled")
		s.publish("mode-state", "charge")
		s.mode = "charge"
		if s.hid == nil {
			s.passive(now, "")
		}
		return
	}
	// Honor a queued local choice before a disconnect timer can invalidate
	// it. In particular a PC -> Charge -> Vault sequence needs no host ACK.
	// Consume the observation even when a simultaneous user request wins.
	var idle string
	if _, err := os.Stat(s.run + "idle"); err == nil {
		idle = field(s.run + "idle")
		os.Remove(s.run + "idle")
	}
	if s.request(now) || s.mode == "error" || s.idleCharge(now, idle) {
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
				s.fail(now, err)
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
