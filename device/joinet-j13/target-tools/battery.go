// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"io"
	"io/fs"
	"strconv"
	"strings"
)

const batteryPath = "sys/class/power_supply/atc260x-battery/"

// Stock Linux reports these values in the power_supply ABI. Never fabricate
// capacity from terminal voltage, elapsed time, or charger current limits.
func batteryReport(root fs.FS) map[string]any {
	report := map[string]any{"supply": "atc260x-battery", "capacity_percent": nil, "capacity_source": "unavailable"}
	read := func(name string) (string, bool) {
		f, err := root.Open(batteryPath + name)
		if err != nil {
			return "", false
		}
		defer f.Close()
		data, err := io.ReadAll(io.LimitReader(f, 129))
		if err != nil || len(data) > 128 {
			return "", false
		}
		return strings.TrimSpace(string(data)), true
	}
	for _, key := range []string{"status", "health"} {
		if v, ok := read(key); ok {
			report[key] = v
		}
	}
	for _, key := range []string{"present", "voltage_now", "voltage_ocv", "current_now", "charge_now", "charge_full", "energy_now", "energy_full", "temp"} {
		if v, ok := read(key); ok {
			if n, err := strconv.ParseInt(v, 10, 64); err == nil {
				report[key] = n
			}
		}
	}
	if report["present"] == int64(0) {
		return report
	}
	if v, ok := read("capacity"); ok {
		if n, err := strconv.ParseInt(v, 10, 64); err == nil && n >= 0 && n <= 100 {
			report["capacity_percent"] = n
			report["capacity_source"] = "kernel-capacity"
		}
	}
	return report
}
