// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//go:build linux

package main

import (
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"time"
)

func wifiRemoteproc(root string) (string, error) {
	paths, err := filepath.Glob(filepath.Join(root, "remoteproc*", "device", "of_node", "compatible"))
	if err != nil {
		return "", err
	}
	found := ""
	for _, path := range paths {
		data, err := os.ReadFile(path)
		if err != nil {
			return "", err
		}
		for _, c := range strings.Split(string(data), "\x00") {
			if c == "qcom,pronto-v2-pil" {
				if found != "" {
					return "", errors.New("ambiguous WCNSS processor")
				}
				found = filepath.Dir(filepath.Dir(filepath.Dir(path)))
				break
			}
		}
	}
	if found == "" {
		return "", errors.New("WCNSS processor absent")
	}
	return found, nil
}

func wifiProcessorReady(processor string) error {
	recovery, err := os.ReadFile(filepath.Join(processor, "recovery"))
	if err != nil || strings.TrimSpace(string(recovery)) != "disabled" {
		return errors.New("WCNSS recovery policy not confirmed")
	}
	state, err := os.ReadFile(filepath.Join(processor, "state"))
	value := modemHealthState(state, err)
	if value != "running" {
		return fmt.Errorf("WCNSS processor %s; no automatic restart", value)
	}
	return nil
}

func wifiLinkIdentity(root, iface string, original []byte) bool {
	if iface == "" || filepath.Base(iface) != iface || iface == "." || iface == ".." || len(original) > 32 {
		return false
	}
	id, err := strconv.ParseUint(strings.TrimSpace(string(original)), 10, 32)
	if err != nil || id == 0 {
		return false
	}
	now, err := os.ReadFile(filepath.Join(root, iface, "ifindex"))
	if err != nil || strings.TrimSpace(string(now)) != strings.TrimSpace(string(original)) {
		return false
	}
	addr, err := os.ReadFile(filepath.Join(root, iface, "address"))
	if err != nil {
		return false
	}
	_, err = wifiUnicastAddress(addr)
	return err == nil
}

func (m *serviceManager) monitorWifi(processor string) {
	ticker := time.NewTicker(500 * time.Millisecond)
	defer ticker.Stop()
	previous := ""
	for {
		if m.ctx.Err() != nil {
			return
		}
		data, err := os.ReadFile(filepath.Join(processor, "state"))
		state := modemHealthState(data, err)
		if state != previous {
			m.state("wifi-processor", state)
			if state != "running" {
				m.state("wifi", "WCNSS processor "+state+"; no automatic restart")
			}
			if state == "crashed" {
				m.captureRadioKernel("wifi-crash")
			}
			previous = state
		}
		if state != "running" {
			return
		}
		select {
		case <-m.ctx.Done():
			return
		case <-ticker.C:
		}
	}
}

// Trace only SMD/HAL message metadata during the initial NV transaction. Do
// not enable payload-dump flags or override a developer's existing trace mask.
// Restore immediately after the link attempt, before starting the supplicant.
func wifiStartupTrace(path string) (func(), bool) {
	old, err := os.ReadFile(path)
	if err != nil || len(old) > 32 {
		return func() {}, false
	}
	value, err := strconv.ParseUint(strings.TrimSpace(string(old)), 0, 32)
	if err != nil || value != 0 {
		return func() {}, false
	}
	if err := os.WriteFile(path, []byte("260\n"), 0644); err != nil {
		return func() {}, false
	}
	return func() {
		current, err := os.ReadFile(path)
		if err == nil {
			value, err := strconv.ParseUint(strings.TrimSpace(string(current)), 0, 32)
			if err == nil && value == 260 {
				_ = os.WriteFile(path, old, 0644)
			}
		}
	}, true
}
