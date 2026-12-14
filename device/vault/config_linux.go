// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"os"
	"syscall"
)

func ensureConfigFS() error {
	const path = "/sys/kernel/config"
	if _, e := os.Stat(path + "/usb_gadget"); e == nil {
		return nil
	}
	return syscall.Mount("configfs", path, "configfs", syscall.MS_NOSUID|syscall.MS_NOEXEC|syscall.MS_NODEV, "")
}
