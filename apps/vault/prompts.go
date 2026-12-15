// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"sync/atomic"
	"time"
)

// A website does not report its sign-in result back to the USB key. Use
// explicit local cancellation and known CTAP failures, never a successful
// signature, as the signal to silence automatic follow-up requests.
type promptPause struct {
	site, reason string
	until        time.Time
}

type promptUI struct {
	notify func(string)
	paused atomic.Pointer[promptPause]
}

func (ui *promptUI) pause(site, reason string, now time.Time) {
	if validRP(site) {
		ui.paused.Store(&promptPause{site, reason, now.Add(time.Minute)})
	}
}

func (ui *promptUI) active(now time.Time) *promptPause {
	p := ui.paused.Load()
	if p != nil && !now.Before(p.until) {
		ui.paused.CompareAndSwap(p, nil)
		return nil
	}
	return p
}

func (ui *promptUI) blocked(site string, now time.Time) bool {
	p := ui.active(now)
	return p != nil && p.site == site
}

func (ui *promptUI) failed(site string, code byte, now time.Time) {
	switch code {
	case 0x19:
		ui.pause(site, "Passkey already saved on this device", now)
	case 0x2e:
		ui.pause(site, "No matching passkey on this device", now)
	case 0x28:
		ui.pause(site, "No free passkey slots", now)
	}
}
