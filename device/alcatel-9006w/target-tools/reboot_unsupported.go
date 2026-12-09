// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Copyright (c) 2026, Cybertwip contributors.

//go:build !linux || !arm

package main

import "errors"

const targetCanReboot = false

// Host builds deliberately have no reboot syscall implementation.
func rebootEDL() error {
	return errors.New("reboot-edl requires an ARM32 Linux target build")
}

func systemShutdown(action string) error {
	return errors.New("power control requires an ARM32 Linux target build")
}
