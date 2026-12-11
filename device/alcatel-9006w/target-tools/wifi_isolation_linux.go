// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//go:build linux

package main

import (
	"errors"
	"os"
	"strings"
)

// This diagnostic marker is never a general radio setting. Only the private
// persistent eMMC marker can omit modem startup. Malformed markers fail closed.
func wifiModemIsolation(marker, storageKind string) (bool, error) {
	info, err := os.Lstat(marker)
	if os.IsNotExist(err) {
		return false, nil
	}
	if err != nil {
		return false, err
	}
	if !info.Mode().IsRegular() || info.Mode().Perm() != 0600 || info.Size() != 0 {
		return false, errors.New("invalid Wi-Fi modem isolation marker")
	}
	kind, err := os.ReadFile(storageKind)
	if err != nil || strings.TrimSpace(string(kind)) != "emmc" {
		return false, errors.New("Wi-Fi modem isolation requires persistent eMMC")
	}
	return true, nil
}
