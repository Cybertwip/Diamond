// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"errors"
	"os"
	"path/filepath"
	"strings"
)

// Detect the processor even when firmware, SIM or registration is unavailable.
func modemRemoteproc(directory string) (string, error) {
	paths, _ := filepath.Glob(filepath.Join(directory, "remoteproc*", "device", "of_node", "compatible"))
	selected := ""
	for _, path := range paths {
		data, err := os.ReadFile(path)
		if err != nil || !isMsm8916ModemCompatible(data) {
			continue
		}
		if selected != "" {
			return "", errors.New("multiple MSM8916 modem processors; no processor selected")
		}
		selected = filepath.Dir(filepath.Dir(filepath.Dir(path)))
	}
	if selected == "" {
		return "", errors.New("MSM8916 modem processor is absent")
	}
	return selected, nil
}

func isMsm8916ModemCompatible(data []byte) bool {
	// Match one complete DT string, including the upstream PIL suffix. The
	// same exact compatible identifies modem-start in diamond-firmware.sh.
	for _, compatible := range strings.Split(string(data), "\x00") {
		if compatible == "qcom,msm8916-mss-pil" {
			return true
		}
	}
	return false
}
