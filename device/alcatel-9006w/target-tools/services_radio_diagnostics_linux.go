// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//go:build linux

package main

import (
	"os"
	"time"
)

// These snapshots are not part of the public status API: kernel logs may
// contain hardware identifiers. Keep only the latest bounded tail in a
// root-private file, without clearing the kernel ring or changing hardware.
func radioKernelTail(data []byte) []byte {
	const limit = 256 * 1024
	if len(data) > limit {
		return data[len(data)-limit:]
	}
	return data
}

func (m *serviceManager) captureRadioKernel(stage string) []byte {
	switch stage {
	case "wifi-link", "wifi-crash", "modem-start", "modem-crash":
	default:
		return nil
	}
	data, err := m.run(3*time.Second, "/bin/busybox", "dmesg")
	if err != nil {
		m.state(stage+"-kernel", "live kernel capture unavailable: "+err.Error())
		return nil
	}
	path := "/run/diagnostics/" + stage + "-kernel.log"
	f, err := os.CreateTemp("/run/diagnostics", ".radio-kernel-")
	if err != nil {
		m.state(stage+"-kernel", "private kernel capture could not be created")
		return nil
	}
	defer os.Remove(f.Name())
	_, writeErr := f.Write(radioKernelTail(data))
	closeErr := f.Close()
	if writeErr != nil || closeErr != nil || os.Rename(f.Name(), path) != nil {
		m.state(stage+"-kernel", "private kernel capture could not be published")
		return nil
	}
	m.state(stage+"-kernel", "private snapshot captured; inspect "+path)
	return radioKernelTail(data)
}
