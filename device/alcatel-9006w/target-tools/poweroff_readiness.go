// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"fmt"
	"io/fs"
	"strings"
)

const poweroffReadyPath = "sys/kernel/diamond_poweroff/ready"
const poweroffReadyABI = "pm8916-verified-poweroff-v1"

func identifyPoweroffHandler(files fs.FS) (string, error) {
	data, err := readAttribute(files, poweroffReadyPath)
	if err == nil && strings.TrimSpace(string(data)) == poweroffReadyABI {
		return poweroffReadyABI, nil
	}
	// Preserve the separately inspected OEM power-off implementation. Modern
	// Diamond kernels must bind the board's final prepare/readback handler.
	if release, e := readAttribute(files, kernelReleasePath); e == nil && strings.TrimSpace(string(release)) == stockEDLRelease {
		return "inspected OEM PM8916 shutdown path", nil
	}
	return "", fmt.Errorf("poweroff refused: PM8916 shutdown handler is not ready; require /%s=%s; no restart or power request was made", poweroffReadyPath, poweroffReadyABI)
}
