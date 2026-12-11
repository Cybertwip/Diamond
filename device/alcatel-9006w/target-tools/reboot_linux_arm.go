// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Copyright (c) 2026, Cybertwip contributors.

//go:build linux && arm

package main

import (
	"errors"
	"runtime"
	"syscall"
	"unsafe"
)

const targetCanReboot = true

func systemShutdown(action string) error {
	command := syscall.LINUX_REBOOT_CMD_POWER_OFF
	if action == "reboot" {
		command = syscall.LINUX_REBOOT_CMD_RESTART
	} else if action != "poweroff" {
		return errors.New("invalid shutdown operation")
	}
	powerTransitionStage(action, "syncing-filesystems")
	syscall.Sync()
	powerTransitionStage(action, "entering-kernel-power-action")
	if err := syscall.Reboot(command); err != nil {
		return err
	}
	return errors.New("kernel returned from shutdown; completion is not confirmed")
}

// The inspected 9006W stock kernel has CONFIG_MSM_DLOAD_MODE=y. Its vendor
// restart path handles RESTART2("edl"); mainline requires the separately
// registered Diamond EDL handler checked by identifyEDLHandler first. No
// physical registers or device blocks are accessed by this userspace helper.
// See the source-root README.md and the source provenance JSON for this evidence.
// Call only for an explicit command or the verified early physical-key chord.
// Never call from status/help, a watchdog, or an automatic retry.
func rebootEDL() error {
	command := [4]byte{'e', 'd', 'l', 0}
	// A direct reboot syscall does not sync mounted filesystems. Keep this
	// inside the target-only operation so every explicit EDL request flushes
	// pending writes before the one restart attempt, without involving init.
	syscall.Sync()
	_, _, errno := syscall.Syscall6(syscall.SYS_REBOOT,
		syscall.LINUX_REBOOT_MAGIC1, syscall.LINUX_REBOOT_MAGIC2,
		syscall.LINUX_REBOOT_CMD_RESTART2, uintptr(unsafe.Pointer(&command[0])), 0, 0)
	runtime.KeepAlive(command)
	if errno != 0 {
		return errno
	}
	// A successful restart does not return to userspace. Do not claim the
	// target entered EDL if a modified kernel unexpectedly returns success.
	return errors.New("kernel returned from the restart syscall; EDL entry is not confirmed")
}
