// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//go:build linux

package main

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"syscall"
	"time"
)

// Multiple WCN36xx firmware exchanges can precede IFF_UP. Allow the
// driver to finish or report its own error, without unbounded retries.
const wifiLinkDeadline = 45 * time.Second

func wifiLinkIsUp(data []byte) bool {
	if len(data) > 32 {
		return false
	}
	flags, err := strconv.ParseUint(strings.TrimSpace(string(data)), 0, 32)
	return err == nil && flags&syscall.IFF_UP != 0
}

// A missing or malformed flag is not evidence of a down interface.
func wifiLinkIsDown(data []byte) bool {
	if len(data) > 32 {
		return false
	}
	flags, err := strconv.ParseUint(strings.TrimSpace(string(data)), 0, 32)
	return err == nil && flags&syscall.IFF_UP == 0
}

func wifiKernelTimerExpired(err error, output []byte) bool {
	var exit *exec.ExitError
	return !errors.Is(err, context.DeadlineExceeded) && !errors.Is(err, context.Canceled) &&
		errors.As(err, &exit) && exit.ExitCode() == 2 &&
		strings.TrimSpace(string(output)) == "RTNETLINK answers: Timer expired"
}

// Never retry against a replacement netdev or a stopped/ambiguous DSP.
func wifiRetryState(netRoot, remoteRoot, iface string, originalIndex []byte) bool {
	if iface == "" || filepath.Base(iface) != iface || iface == "." || iface == ".." || len(originalIndex) > 32 {
		return false
	}
	index, err := strconv.ParseUint(strings.TrimSpace(string(originalIndex)), 10, 32)
	if err != nil || index == 0 {
		return false
	}
	current, err := os.ReadFile(filepath.Join(netRoot, iface, "ifindex"))
	if err != nil || strings.TrimSpace(string(current)) != strings.TrimSpace(string(originalIndex)) {
		return false
	}
	flags, err := os.ReadFile(filepath.Join(netRoot, iface, "flags"))
	if err != nil || !wifiLinkIsDown(flags) {
		return false
	}
	paths, err := filepath.Glob(filepath.Join(remoteRoot, "remoteproc*", "device", "of_node", "compatible"))
	if err != nil {
		return false
	}
	matches := 0
	for _, p := range paths {
		data, err := os.ReadFile(p)
		if err != nil {
			return false
		}
		for _, compatible := range strings.Split(string(data), "\x00") {
			if compatible == "qcom,pronto-v2-pil" {
				matches++
				state, err := os.ReadFile(filepath.Join(filepath.Dir(filepath.Dir(filepath.Dir(p))), "state"))
				if err != nil || strings.TrimSpace(string(state)) != "running" {
					return false
				}
				break
			}
		}
	}
	return matches == 1
}

// An empty private regular file is an explicit offline diagnostic opt-in.
// Never follow a symlink, read a device, or accept a malformed marker.
func wifiControlOnly(path string) (bool, error) {
	info, err := os.Lstat(path)
	if os.IsNotExist(err) {
		return false, nil
	}
	if err != nil {
		return false, err
	}
	if !info.Mode().IsRegular() || info.Mode().Perm()&0077 != 0 || info.Size() != 0 {
		return false, errors.New("invalid Wi-Fi diagnostic marker")
	}
	return true, nil
}

// Experimental board-specific quiet period before the first WLAN HAL request.
// A running remoteproc and registered netdev do not establish firmware readiness.
// This is a bounded timing experiment, not a claim that the firmware is ready.
const wifiStartupSettle = 8 * time.Second

func waitWifiStartupSettle(ctx context.Context, duration, interval time.Duration, stable func() bool) error {
	if duration <= 0 || interval <= 0 {
		return errors.New("invalid Wi-Fi settling interval")
	}
	if err := ctx.Err(); err != nil {
		return err
	}
	if !stable() {
		return errors.New("WCNSS/interface changed during settling; link-up refused")
	}
	timer := time.NewTimer(duration)
	defer timer.Stop()
	ticker := time.NewTicker(interval)
	defer ticker.Stop()
	for {
		select {
		case <-ctx.Done():
			return ctx.Err()
		case <-ticker.C:
			if !stable() {
				return errors.New("WCNSS/interface changed during settling; link-up refused")
			}
		case <-timer.C:
			if err := ctx.Err(); err != nil {
				return err
			}
			if !stable() {
				return errors.New("WCNSS/interface changed during settling; link-up refused")
			}
			return nil
		}
	}
}

// One link transaction per boot. A definite timeout is not proof that
// the remote firmware is ready to accept another calibration transfer.
func wifiLinkBringup(ctx context.Context, start func() ([]byte, error)) ([]byte, error) {
	if err := ctx.Err(); err != nil {
		return nil, err
	}
	return start()
}

// Only static, recognized driver messages are exposed to the service status.
// Keep all other kernel data in the existing private snapshot.
func wifiLinkKernelDiagnosis(data []byte) string {
	log := string(radioKernelTail(data))
	if strings.Contains(log, "wcn36xx: ERROR Timeout! No SMD response to req 55") &&
		strings.Contains(log, "wcn36xx: ERROR Failed to push NV to chip") {
		return "WLAN HAL NV transfer timed out (request 55); firmware acknowledgement absent"
	}
	if strings.Contains(log, "timeout waiting for nv upload ack") {
		return "WCNSS control NV acknowledgement timed out"
	}
	if strings.Contains(log, "expected cold boot completion") {
		return "WCNSS control cold-boot completion not received"
	}
	return ""
}

// The link preflight contains no credentials. Keep the kernel/ip diagnostic
// bounded and single-line so the broker can report it without log flooding.
func wifiLinkFailure(err error, output []byte) string {
	const limit = 512
	if len(output) > limit {
		output = output[:limit]
	}
	detail := strings.Join(strings.Fields(string(output)), " ")
	if detail == "" {
		detail = err.Error()
	}
	if errors.Is(err, context.DeadlineExceeded) {
		return "Wi-Fi link deadline expired; completion unknown, no retry: " + detail
	}
	if errors.Is(err, context.Canceled) {
		return "Wi-Fi link cancelled; completion unknown: " + detail
	}
	if wifiKernelTimerExpired(err, output) {
		return "Wi-Fi driver link timeout; no automatic retry: " + detail
	}
	return "Wi-Fi driver could not enable interface: " + detail
}

func wifiUnicastAddress(data []byte) (net.HardwareAddr, error) {
	if len(data) > 64 {
		return nil, errors.New("Wi-Fi address exceeds its bound")
	}
	value := strings.TrimSpace(string(data))
	if len(value) != 17 || value[2] != ':' || value[5] != ':' || value[8] != ':' || value[11] != ':' || value[14] != ':' {
		return nil, errors.New("Wi-Fi address must contain exactly six hexadecimal octets")
	}
	address, err := net.ParseMAC(value)
	if err != nil || len(address) != 6 || address[0]&1 != 0 {
		return nil, errors.New("Wi-Fi address is not a six-byte unicast address")
	}
	var any byte
	for _, value := range address {
		any |= value
	}
	if any == 0 {
		return nil, errors.New("Wi-Fi address is all zero")
	}
	return address, nil
}

// The persistent fallback is explicitly locally administered, not an invented
// factory identity. Never overwrite an existing invalid file or follow a link.
func localWifiAddress(ctx context.Context, path string, random func(context.Context, []byte) error) (net.HardwareAddr, error) {
	read := func() (net.HardwareAddr, error) {
		fd, err := syscall.Open(path, syscall.O_RDONLY|syscall.O_NOFOLLOW|syscall.O_NONBLOCK|syscall.O_CLOEXEC, 0)
		if err != nil {
			return nil, err
		}
		f := os.NewFile(uintptr(fd), path)
		defer f.Close()
		info, err := f.Stat()
		if err != nil {
			return nil, err
		}
		if !info.Mode().IsRegular() || info.Mode().Perm()&0077 != 0 || info.Size() > 64 {
			return nil, errors.New("saved local Wi-Fi address has invalid type, permissions or length")
		}
		data, err := io.ReadAll(io.LimitReader(f, 65))
		if err != nil {
			return nil, err
		}
		address, err := wifiUnicastAddress(data)
		if err == nil && address[0]&2 == 0 {
			err = errors.New("saved fallback Wi-Fi address is not locally administered")
		}
		return address, err
	}
	if address, err := read(); err == nil || !errors.Is(err, os.ErrNotExist) {
		return address, err
	}
	if ctx.Err() != nil {
		return nil, ctx.Err()
	}
	address := make(net.HardwareAddr, 6)
	if err := random(ctx, address); err != nil {
		return nil, err
	}
	address[0] = (address[0] | 2) & 0xfe
	// The storage supervisor creates a root-private system directory. Do not
	// create or chmod an arbitrary parent while selecting a network address.
	parent, err := os.Lstat(filepath.Dir(path))
	if err != nil || !parent.IsDir() || parent.Mode().Perm()&0077 != 0 {
		return nil, errors.New("private system storage is not ready for a local Wi-Fi address")
	}
	f, err := os.OpenFile(path, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0600)
	if errors.Is(err, os.ErrExist) {
		return read()
	}
	if err != nil {
		return nil, err
	}
	if _, err = io.WriteString(f, address.String()+"\n"); err == nil {
		err = f.Sync()
	}
	closeErr := f.Close()
	if err != nil {
		return nil, err
	}
	if closeErr != nil {
		return nil, closeErr
	}
	return read()
}

type wifiAddressOperations struct {
	current func() ([]byte, error)
	factory func() ([]byte, error)
	local   func() (net.HardwareAddr, error)
	apply   func(net.HardwareAddr) error
}

type wifiAddressResult struct {
	Source                 string `json:"source"`
	Applied                bool   `json:"applied"`
	FactoryAddressVerified bool   `json:"factory_address_verified"`
	OEMPartitionsWritten   bool   `json:"oem_partitions_written"`
}

func prepareWifiAddress(ops wifiAddressOperations) (wifiAddressResult, error) {
	result := wifiAddressResult{Source: "unavailable"}
	data, err := ops.current()
	if err != nil {
		return result, fmt.Errorf("read current Wi-Fi address: %w", err)
	}
	current, currentErr := wifiUnicastAddress(data)
	if currentErr == nil && current[0]&2 == 0 {
		result.Source = "existing-valid-interface-address"
		return result, nil
	}
	var address net.HardwareAddr
	if data, err := ops.factory(); err == nil {
		address, _ = wifiUnicastAddress(data)
	}
	if address != nil {
		result.Source, result.FactoryAddressVerified = "same-device-tctpersist", true
	} else {
		address, err = ops.local()
		if err != nil {
			return result, fmt.Errorf("OEM Wi-Fi address unavailable; local fallback failed: %w", err)
		}
		if address, err = wifiUnicastAddress([]byte(address.String())); err != nil || address[0]&2 == 0 {
			return result, errors.New("generated Wi-Fi fallback is not a valid local unicast address")
		}
		result.Source = "persistent-locally-administered-fallback"
	}
	if currentErr == nil && current.String() == address.String() {
		return result, nil
	}
	if err := ops.apply(address); err != nil {
		return result, fmt.Errorf("set Wi-Fi address before bringing interface up: %w", err)
	}
	data, err = ops.current()
	if err != nil {
		return result, fmt.Errorf("Wi-Fi address readback failed: %w", err)
	}
	actual, err := wifiUnicastAddress(data)
	if err != nil || actual.String() != address.String() {
		return result, errors.New("Wi-Fi address readback differs; supplicant remains stopped")
	}
	result.Applied = true
	return result, nil
}

func (m *serviceManager) prepareWifiAddress(iface string) error {
	result, err := prepareWifiAddress(wifiAddressOperations{
		current: func() ([]byte, error) { return os.ReadFile("/sys/class/net/" + iface + "/address") },
		factory: func() ([]byte, error) {
			return m.queryFirmware("wifi-address")
		},
		local: func() (net.HardwareAddr, error) {
			return localWifiAddress(m.ctx, "/run/diamond-data/system/wifi-mac", randomWithContext)
		},
		apply: func(address net.HardwareAddr) error {
			_, err := m.run(3*time.Second, "/sbin/diamond-app", "service", "ip", "link", "set", "dev", iface, "address", address.String())
			return err
		},
	})
	if result.Source == "persistent-locally-administered-fallback" {
		kind, _ := os.ReadFile("/run/diamond-storage-kind")
		if strings.TrimSpace(string(kind)) != "emmc" {
			result.Source = "temporary-locally-administered-fallback"
		}
	}
	data, _ := json.MarshalIndent(result, "", "  ")
	_ = os.WriteFile("/run/diagnostics/wifi-address.json", append(data, '\n'), 0600)
	if err == nil {
		m.state("wifi-address", result.Source)
	} else {
		m.state("wifi-address", err.Error())
	}
	return err
}
