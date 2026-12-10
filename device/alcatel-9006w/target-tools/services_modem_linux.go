// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//go:build linux

package main

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"time"
)

func rmtfsMemoryMatches(address, size, client []byte) bool {
	parse := func(data []byte) (uint64, error) {
		if len(data) > 32 {
			return 0, errors.New("oversized memory attribute")
		}
		return strconv.ParseUint(strings.TrimPrefix(strings.TrimSpace(string(data)), "0x"), 16, 64)
	}
	base, aerr := parse(address)
	length, serr := parse(size)
	return aerr == nil && serr == nil && base == 0x86680000 && length == 0x160000 && strings.TrimSpace(string(client)) == "1"
}

func validateRmtfsMemory(directory string) error {
	address, aerr := os.ReadFile(filepath.Join(directory, "phys_addr"))
	size, serr := os.ReadFile(filepath.Join(directory, "size"))
	client, cerr := os.ReadFile(filepath.Join(directory, "client_id"))
	if aerr != nil || serr != nil || cerr != nil || !rmtfsMemoryMatches(address, size, client) {
		return errors.New("stock client1 needs base 0x86680000 and size 0x160000; rebuild with the captured RMTFS reservation")
	}
	return nil
}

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

func modemHealthState(data []byte, err error) string {
	if err != nil || len(data) > 32 {
		return "unavailable"
	}
	switch value := strings.TrimSpace(string(data)); value {
	case "offline", "suspended", "running", "crashed", "deleted", "attached", "detached":
		return value
	default:
		return "unknown"
	}
}

func (m *serviceManager) monitorModem(processor string) {
	// Recovery is disabled before the explicit start. A fatal EFS/DSP error
	// stays observable instead of repeatedly booting a failed modem every 0.7s.
	ticker := time.NewTicker(500 * time.Millisecond)
	defer ticker.Stop()
	previous := ""
	for {
		if m.ctx.Err() != nil {
			return
		}
		data, err := os.ReadFile(filepath.Join(processor, "state"))
		state := modemHealthState(data, err)
		recovery, _ := os.ReadFile(filepath.Join(processor, "recovery"))
		uptime, _ := os.ReadFile("/proc/uptime")
		var boottime float64
		if fields := strings.Fields(string(uptime)); len(fields) > 0 {
			boottime, _ = strconv.ParseFloat(fields[0], 64)
		}
		report := map[string]interface{}{"remote_processor": filepath.Base(processor), "state": state,
			"automatic_recovery_disabled": strings.TrimSpace(string(recovery)) == "disabled",
			"updated_boottime_ms":         uint64(boottime * 1000), "registration_is_separate": true}
		encoded, _ := json.Marshal(report)
		if err := os.WriteFile("/run/diagnostics/modem-health.json.new", append(encoded, '\n'), 0644); err == nil {
			_ = os.Rename("/run/diagnostics/modem-health.json.new", "/run/diagnostics/modem-health.json")
		}
		if state != previous {
			m.state("modem-processor", state)
			if state != "running" {
				m.state("modem", fmt.Sprintf("Modem processor %s; no automatic restart. Inspect rmtfs.log, modem-start.log and kernel log.", state))
			}
			if state == "crashed" {
				// Capture the crash-time kernel ring, not the stale early-boot dump.
				// This is read-only and kept private; never restart a crashed DSP.
				m.captureRadioKernel("modem-crash")
			}
			previous = state
		}
		select {
		case <-m.ctx.Done():
			return
		case <-ticker.C:
		}
	}
}

// Keep startup bounded and never automatically restart a crashed DSP.
func waitStableModem(ctx context.Context, state func() string, stable, maximum time.Duration) error {
	deadline := time.NewTimer(maximum)
	defer deadline.Stop()
	ticker := time.NewTicker(100 * time.Millisecond)
	defer ticker.Stop()
	var first time.Time
	for {
		if err := ctx.Err(); err != nil {
			return err
		}
		switch value := state(); value {
		case "running":
			if first.IsZero() {
				first = time.Now()
			}
			if time.Since(first) >= stable {
				return nil
			}
		case "crashed", "deleted", "unavailable":
			return fmt.Errorf("remote processor %s", value)
		default:
			first = time.Time{}
		}
		select {
		case <-ctx.Done():
			return ctx.Err()
		case <-deadline.C:
			return errors.New("remote processor readiness timed out")
		case <-ticker.C:
		}
	}
}
