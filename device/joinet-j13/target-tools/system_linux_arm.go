// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//go:build linux && arm

package main

import (
	"errors"
	"math"
	"os"
	"syscall"
	"unsafe"
)

func setClock(seconds int64) error {
	// The vendor 3.4 kernel uses a signed 32-bit time_t. For later dates
	// require the ARM EABI clock_settime64 syscall on a newer kernel.
	if seconds <= math.MaxInt32 {
		return syscall.Settimeofday(&syscall.Timeval{Sec: int32(seconds)})
	}
	const clockSettime64 = 404
	value := [2]int64{seconds, 0}
	_, _, errno := syscall.Syscall(clockSettime64, 0, uintptr(unsafe.Pointer(&value[0])), 0)
	if errno == syscall.ENOSYS {
		return errors.New("kernel does not support dates beyond January 2038")
	}
	if errno != 0 {
		return errno
	}
	return nil
}

func powerAction(action string) error {
	var command int
	switch action {
	case "reboot":
		command = syscall.LINUX_REBOOT_CMD_RESTART
	case "poweroff":
		command = syscall.LINUX_REBOOT_CMD_POWER_OFF
	default:
		return errors.New("unknown power action")
	}
	// A host may still have buffered writes. Let the USB worker close
	// the writable outer filesystem after eject before shutting down.
	_, usbSwitch := os.Stat(usbRun + "switching")
	_, sdSwitch := os.Stat("/run/diamond-sd-switching")
	if field(usbRun+"mode-state") == "pc" || usbSwitch == nil || sdSwitch == nil {
		return errors.New("eject DIAMOND and leave PC Mode before shutdown")
	}
	syscall.Sync()
	if err := syscall.Reboot(command); err != nil {
		return err
	}
	return errors.New("kernel returned from power action")
}
