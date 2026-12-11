// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//go:build linux && arm

package main

import (
	"errors"
	"syscall"
	"unsafe"
)

func setWallClock(seconds int64) error {
	if !validClock(seconds) {
		return errors.New("UTC date outside supported range")
	}
	// ARM EABI clock_settime64, CLOCK_REALTIME. Same ABI as the shared J36
	// clock editor, avoids the time32 limit. No PMIC or partition write.
	value := [2]int64{seconds, 0}
	_, _, errno := syscall.Syscall(404, 0, uintptr(unsafe.Pointer(&value[0])), 0)
	if errno != 0 {
		return errno
	}
	return nil
}
