// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//go:build linux

package main

import "time"

// The service manager is the sole writer of its state JSON. Observe manual
// clock changes from other processes without replacing unrelated service state.
func (m *serviceManager) monitorClock() {
	ticker := time.NewTicker(2 * time.Second)
	defer ticker.Stop()
	previous := ""
	for {
		select {
		case <-m.ctx.Done():
			return
		case <-ticker.C:
		}
		var anchor *clockAnchor
		raw := int64(-1)
		if persistentClockStorage() == nil {
			if a, err := readClockAnchor(clockAnchorPath); err == nil {
				if value, err := readClockCounter(); err == nil {
					raw = value
					anchor = &a
				}
			}
		}
		status := clockLiveStatus(time.Now().Unix(), raw, anchor)
		if status != previous {
			m.state("clock", status)
			previous = status
		}
	}
}
