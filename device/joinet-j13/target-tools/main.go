// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Diagnostic-only target. Recovery requires a verified board-specific backend.
package main

import (
	"encoding/json"
	"fmt"
	"io"
	"os"
	"strings"
)

func field(path string) string {
	b, err := os.ReadFile(path)
	if err != nil {
		return "unavailable"
	}
	return strings.TrimSpace(strings.ReplaceAll(string(b), "\x00", " "))
}
func run(args []string, out, errOut io.Writer) int {
	if len(args) != 1 {
		fmt.Fprintln(errOut, "Usage: diamond-target status | battery | brom | adfu")
		return 2
	}
	switch args[0] {
	case "status":
		report := map[string]any{"board": "joinet-j13", "profile": "hardware-identified-storage-and-recovery-unverified", "architecture": "arm", "platform": "ATM702X", "recovery_family": "Actions ADFU", "kernel": field("/proc/sys/kernel/osrelease"), "model": field("/proc/device-tree/model"), "compatible": field("/proc/device-tree/compatible"), "recovery_entry_confirmed": true, "recovery_protocol_verified": false, "recovery_verified": false, "flash_enabled": false}
		// Diagnostic only: do not force CPU state on the stock Actions kernel.
		report["cpu"] = map[string]any{
			"expected_cores": 4,
			"possible":       field("/sys/devices/system/cpu/possible"),
			"present":        field("/sys/devices/system/cpu/present"),
			"online":         field("/sys/devices/system/cpu/online"),
		}
		if err := json.NewEncoder(out).Encode(report); err != nil {
			return 1
		}
		return 0
	case "battery":
		if err := json.NewEncoder(out).Encode(batteryReport(os.DirFS("/"))); err != nil {
			return 1
		}
		return 0
	case "brom", "adfu":
		fmt.Fprintln(errOut, "J13 uses Actions ADFU, not MediaTek BROM. Physical Volume Up recovery entry is documented; programmatic ADFU reboot is not verified. No reboot or hardware changes performed.")
		return 3
	default:
		fmt.Fprintln(errOut, "Unknown command")
		return 2
	}
}
func main() { os.Exit(run(os.Args[1:], os.Stdout, os.Stderr)) }
