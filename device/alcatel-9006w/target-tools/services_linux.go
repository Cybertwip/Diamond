// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//go:build linux

package main

import (
	"context"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"os"
	"os/exec"
	"os/signal"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"syscall"
	"time"
)

const serviceRoot = "/run/diamond-services"
const serviceSocket = serviceRoot + "/control"

// Services are actual owned child processes, never PIDs recovered from files.
// There is no shell command field in the control protocol.
type serviceProcess struct {
	name string
	cmd  *exec.Cmd
	done chan struct{}
	err  error
}

type serviceManager struct {
	ctx      context.Context
	mu       sync.Mutex
	children []*serviceProcess
	states   map[string]string
	brokerWG sync.WaitGroup
}

func (m *serviceManager) state(name, value string) {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.states[name] = value
	data, _ := json.MarshalIndent(m.states, "", "  ")
	_ = os.WriteFile("/run/diagnostics/services-state.json.new", append(data, '\n'), 0644)
	_ = os.Rename("/run/diagnostics/services-state.json.new", "/run/diagnostics/services-state.json")
}

// Bound logs while preserving the initial failure details. Secrets are not
// arguments of any launched service; PIN/password/SMS values travel on D-Bus.
type boundedLog struct {
	mu        sync.Mutex
	f         *os.File
	remaining int64
}

func (l *boundedLog) Write(p []byte) (int, error) {
	l.mu.Lock()
	defer l.mu.Unlock()
	n := len(p)
	if l.remaining > 0 {
		q := p
		if int64(len(q)) > l.remaining {
			q = q[:l.remaining]
		}
		if _, err := l.f.Write(q); err != nil {
			return 0, err
		}
		l.remaining -= int64(len(q))
	}
	return n, nil
}

func (m *serviceManager) start(name string, args ...string) (*serviceProcess, error) {
	if m.ctx.Err() != nil {
		return nil, m.ctx.Err()
	}
	flags := os.O_CREATE | os.O_WRONLY | os.O_TRUNC
	remaining := int64(4 * 1024 * 1024)
	// Preserve the first broker or modem manager failure across supervised retries.
	if name == "diamond-services" || name == "ModemManager" {
		flags = os.O_CREATE | os.O_WRONLY | os.O_APPEND
		if info, e := os.Stat("/run/diagnostics/" + name + ".log"); e == nil {
			remaining -= info.Size()
			if remaining < 0 {
				remaining = 0
			}
		}
	}
	f, err := os.OpenFile("/run/diagnostics/"+name+".log", flags, 0600)
	if err != nil {
		return nil, err
	}
	command := append([]string{"service", name}, args...)
	cmd := exec.Command("/sbin/diamond-app", command...)
	cmd.Env = []string{"PATH=/bin:/sbin:/usr/bin:/usr/sbin"}
	cmd.SysProcAttr = &syscall.SysProcAttr{Setpgid: true}
	log := &boundedLog{f: f, remaining: remaining}
	cmd.Stdout, cmd.Stderr = log, log
	if err := cmd.Start(); err != nil {
		f.Close()
		m.state(name, err.Error())
		return nil, err
	}
	p := &serviceProcess{name: name, cmd: cmd, done: make(chan struct{})}
	m.mu.Lock()
	m.children = append(m.children, p)
	m.mu.Unlock()
	m.state(name, "starting")
	go func() {
		p.err = cmd.Wait()
		f.Close()
		if p.err != nil {
			m.state(name, "exited: "+p.err.Error())
		} else {
			m.state(name, "stopped")
		}
		close(p.done)
	}()
	return p, nil
}

func (m *serviceManager) run(timeout time.Duration, path string, args ...string) ([]byte, error) {
	ctx, cancel := context.WithTimeout(m.ctx, timeout)
	defer cancel()
	cmd := exec.CommandContext(ctx, path, args...)
	cmd.Env = []string{"PATH=/bin:/sbin:/usr/bin:/usr/sbin"}
	cmd.SysProcAttr = &syscall.SysProcAttr{Setpgid: true}
	cmd.Cancel = func() error { return syscall.Kill(-cmd.Process.Pid, syscall.SIGKILL) }
	cmd.WaitDelay = 2 * time.Second
	output, err := cmd.CombinedOutput()
	if ctx.Err() != nil {
		return output, fmt.Errorf("command interrupted: %w (process result: %v)", ctx.Err(), err)
	}
	return output, err
}

// Machine-readable firmware queries must not interpret diagnostics as a path or MAC.
// Keep the same timeout, identity and layout checks; stderr stays in a private log.
func (m *serviceManager) queryFirmware(args ...string) ([]byte, error) {
	ctx, cancel := context.WithTimeout(m.ctx, 20*time.Second)
	defer cancel()
	cmd := exec.CommandContext(ctx, "/bin/sh", append([]string{"/sbin/diamond-firmware"}, args...)...)
	cmd.Env = []string{"PATH=/bin:/sbin:/usr/bin:/usr/sbin"}
	cmd.SysProcAttr = &syscall.SysProcAttr{Setpgid: true}
	cmd.Cancel = func() error { return syscall.Kill(-cmd.Process.Pid, syscall.SIGKILL) }
	cmd.WaitDelay = 2 * time.Second
	f, err := os.OpenFile("/run/diagnostics/firmware-query.log", os.O_CREATE|os.O_WRONLY|os.O_APPEND, 0600)
	if err != nil {
		return nil, err
	}
	defer f.Close()
	remaining := int64(1024 * 1024)
	if info, err := f.Stat(); err == nil {
		remaining -= info.Size()
	}
	cmd.Stderr = &boundedLog{f: f, remaining: remaining}
	return cmd.Output()
}

func (m *serviceManager) ready(p *serviceProcess, check func() bool, maximum time.Duration) error {
	ticker := time.NewTicker(100 * time.Millisecond)
	defer ticker.Stop()
	timer := time.NewTimer(maximum)
	defer timer.Stop()
	for {
		select {
		case <-m.ctx.Done():
			return m.ctx.Err()
		case <-p.done:
			return fmt.Errorf("%s exited before readiness: %v", p.name, p.err)
		case <-timer.C:
			return fmt.Errorf("%s readiness timed out", p.name)
		case <-ticker.C:
			if check() {
				m.state(p.name, "running")
				return nil
			}
		}
	}
}

func isSocket(path string) bool {
	i, err := os.Stat(path)
	return err == nil && i.Mode()&os.ModeSocket != 0
}

func dbusNameOwned(data []byte) bool {
	if len(data) > 4096 {
		return false
	}
	answers := 0
	for _, line := range strings.Split(string(data), "\n") {
		if strings.TrimSpace(line) == "boolean true" {
			answers++
		}
		if strings.TrimSpace(line) == "boolean false" {
			return false
		}
	}
	return answers == 1
}

func (m *serviceManager) busNameOwned(name string) bool {
	// Query the bus itself; never trigger activation of the service being
	// checked through the deliberately non-setuid dbus launch helper.
	out, err := m.run(2*time.Second, "/sbin/diamond-app", "service", "dbus-send", "--system", "--type=method_call", "--print-reply",
		"--dest=org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus.NameHasOwner", "string:"+name)
	return err == nil && dbusNameOwned(out)
}

func (m *serviceManager) startPolicyKit() {
	directory := "/run/diamond-services/var/lib/polkit-1"
	if info, err := os.Lstat(directory); err == nil && !info.IsDir() {
		m.state("polkitd", "private authority state is not a directory")
		return
	}
	if err := os.MkdirAll(directory, 0700); err != nil {
		m.state("polkitd", err.Error())
		return
	}
	if err := os.Chmod(directory, 0700); err != nil {
		m.state("polkitd", err.Error())
		return
	}
	if err := os.Chown(directory, 103, 103); err != nil {
		m.state("polkitd", err.Error())
		return
	}
	polkit, err := m.start("polkitd")
	if err != nil {
		return
	}
	if err := m.ready(polkit, func() bool { return m.busNameOwned("org.freedesktop.PolicyKit1") }, 12*time.Second); err != nil {
		m.state("polkitd", err.Error())
	}
}

func (m *serviceManager) startObserved(name string, args ...string) {
	p, err := m.start(name, args...)
	if err != nil {
		return
	}
	// A living background child is a running process, not proof of time sync,
	// entropy quality or audio hardware availability. Those have own status.
	if err := m.ready(p, func() bool { return true }, time.Second); err != nil {
		m.state(name, err.Error())
	}
}

func (m *serviceManager) startup() {
	// Directory ownership is established by diamond-storage before app sessions.
	if out, err := m.run(40*time.Second, "/bin/sh", "/sbin/diamond-storage", "start"); err != nil {
		m.state("storage", fmt.Sprintf("%v: %s", err, out))
		return
	}
	m.state("storage", "prepared; see /run/diamond-data/status.json")
	if source, err := restorePersistentClock(); err == nil {
		m.state("clock", source)
	} else {
		m.state("clock", "UTC not established; set date/time in Settings or via diamond-target clock-set")
	}
	go m.monitorClock()
	for _, path := range []string{"/run/dbus", "/run/diamond-services", "/run/diamond-services/var", "/run/diamond",
		"/run/diamond-services/var/lib/dbus", "/run/diamond-services/var/lib/ModemManager",
		"/run/diamond-services/var/lib/dhcpcd", "/run/diamond-services/var/log"} {
		if err := os.MkdirAll(path, 0755); err != nil {
			m.state("startup", err.Error())
			return
		}
	}
	// Create this before any service namespace binds it, and retain its inode.
	_ = os.WriteFile("/run/diamond-services/resolv.conf", []byte("# Waiting for a network lease\n"), 0644)
	if _, err := os.Lstat("/etc/resolv.conf"); os.IsNotExist(err) {
		_ = os.Symlink("/run/diamond-services/resolv.conf", "/etc/resolv.conf")
	}
	// Report ALSA/DSP readiness throughout modem startup. The watcher only
	// changes mixer settings after the exact board card has registered; media
	// audio must not depend on ModemManager successfully starting voice services.
	m.startObserved("diamond-audio", "watch")
	// MSM8916 PRNG is not a credited TRNG in this kernel. A real timing-entropy
	// daemon seeds the kernel; do not fabricate entropy or bypass getrandom.
	m.startObserved("jitterentropy-rngd", "-v")
	var machine [16]byte
	if err := randomWithContext(m.ctx, machine[:]); err != nil {
		m.state("startup", err.Error())
		return
	}
	_ = os.WriteFile("/run/diamond-services/machine-id", []byte(hex.EncodeToString(machine[:])+"\n"), 0644)
	_ = os.WriteFile("/run/diamond-services/var/lib/dbus/machine-id", []byte(hex.EncodeToString(machine[:])+"\n"), 0644)
	dbus, err := m.start("dbus-daemon", "--system", "--nofork", "--nopidfile")
	if err != nil {
		return
	}
	if err := m.ready(dbus, func() bool { return isSocket("/run/dbus/system_bus_socket") }, 10*time.Second); err != nil {
		m.state("dbus-daemon", err.Error())
		return
	}
	// Broker readiness is independent of slow radio firmware and PolicyKit.
	// A failed broker is retried by its own bounded supervisor. Never retry
	// any user request automatically (especially calls or SMS).
	m.brokerWG.Add(1)
	go func() { defer m.brokerWG.Done(); m.superviseBroker() }()

	// IPv4 loopback is required for local resolver/Chrony command traffic.
	// Failure does not block radio initialization.
	if _, err := m.run(3*time.Second, "/sbin/diamond-app", "service", "ip", "link", "set", "dev", "lo", "up"); err != nil {
		m.state("loopback", "could not enable local interface")
	} else {
		m.state("loopback", "up")
	}
	chrony := "pool 2.debian.pool.ntp.org iburst\nmakestep 1.0 3\nrtcsync\n" +
		"driftfile /run/diamond-data/system/chrony.drift\nlogdir /run/diagnostics\n"
	if err := os.WriteFile(serviceRoot+"/chrony.conf", []byte(chrony), 0600); err == nil {
		m.startObserved("chronyd", "-d", "-u", "root", "-f", serviceRoot+"/chrony.conf")
	}
	// Explicit diagnostic isolation only: a cold boot without starting WCNSS
	// distinguishes remoteproc/USB/system hangs from dashboard rendering.
	// Still stage the modem firmware and start all independent services.
	wifiOff, wifiOffErr := wifiControlOnly("/run/diamond-data/system/diagnostic-wifi-off")
	if wifiOff {
		kind, err := os.ReadFile("/run/diamond-storage-kind")
		if err != nil || strings.TrimSpace(string(kind)) != "emmc" {
			wifiOffErr = errors.New("Wi-Fi isolation marker requires persistent storage")
		}
	}
	firmwareAction := "start"
	if wifiOff || wifiOffErr != nil {
		firmwareAction = "prepare"
		m.state("wifi-diagnostic", "WCNSS cold-start omitted")
		if wifiOffErr != nil {
			m.state("wifi", wifiOffErr.Error())
		} else {
			m.state("wifi", "Wi-Fi disabled explicitly for this diagnostic boot")
		}
	}
	out, radioErr := m.run(50*time.Second, "/bin/sh", "/sbin/diamond-firmware", firmwareAction)
	_ = os.WriteFile("/run/diagnostics/firmware.log", out, 0600)
	if radioErr != nil {
		m.state("firmware", radioErr.Error())
	} else if firmwareAction == "prepare" {
		m.state("firmware", "OEM firmware staged; WCNSS startup omitted")
	} else {
		m.state("firmware", "WCNSS started")
	}
	// PolicyKit is required by ModemManager, not by the independent broker.
	m.startPolicyKit()
	// Wi-Fi readiness must not postpone cellular initialization (and vice versa).
	var radioWG sync.WaitGroup
	if firmwareAction == "start" {
		radioWG.Add(1)
		go func() { defer radioWG.Done(); m.startWifi() }()
	}
	radioWG.Add(1)
	go func() { defer radioWG.Done(); m.startModem() }()
	radioWG.Wait()
}

// Restart only an owned child which has actually exited. A slow but still
// running broker is never replaced by a second instance. Preserve authorization
// and the private socket's peer credentials; do not enable D-Bus autoactivation.
func (m *serviceManager) superviseBroker() {
	for attempt := 1; attempt <= 4; attempt++ {
		if m.ctx.Err() != nil {
			return
		}
		m.state("broker-attempt", strconv.Itoa(attempt))
		broker, err := m.start("diamond-services")
		if err == nil {
			err = m.ready(broker, func() bool {
				data, e := os.ReadFile(serviceRoot + "/broker-ready")
				return e == nil && strings.TrimSpace(string(data)) == strconv.Itoa(broker.cmd.Process.Pid) &&
					isSocket(serviceRoot+"/notifications.sock") && m.busNameOwned("org.diamond.Services1")
			}, 20*time.Second)
			if err != nil && m.ctx.Err() == nil {
				m.state("diamond-services", err.Error()+"; waiting for owned process to exit")
			}
			select {
			case <-m.ctx.Done():
				return
			case <-broker.done:
			}
		}
		if m.ctx.Err() != nil {
			return
		}
		if attempt == 4 {
			m.state("broker-attempt", "restart budget exhausted; inspect diamond-services.log")
			return
		}
		select {
		case <-m.ctx.Done():
			return
		case <-time.After(time.Duration(attempt) * 2 * time.Second):
		}
	}
}

func wifiInterface() string {
	paths, _ := filepath.Glob("/sys/class/net/*/phy80211")
	if len(paths) != 1 {
		return ""
	}
	name := filepath.Base(filepath.Dir(paths[0]))
	if name == "" || len(name) > 15 || strings.ContainsAny(name, " /\n\t") {
		return ""
	}
	return name
}

func (m *serviceManager) startWifi() {
	processor, err := wifiRemoteproc("/sys/class/remoteproc")
	if err != nil {
		m.state("wifi", "WCNSS processor not identified")
		return
	}
	if err := wifiProcessorReady(processor); err != nil {
		m.state("wifi", err.Error())
		m.captureRadioKernel("wifi-link")
		return
	}
	go m.monitorWifi(processor)
	// The board-specific firmware staging helper rejects malformed NV before
	// any link attempt. Keep this failure separate from cellular startup.
	nv, err := os.Stat("/run/diamond-firmware/files/wlan/prima/WCNSS_qcom_wlan_nv.bin")
	if err != nil || !nv.Mode().IsRegular() || nv.Size() != 29816 {
		m.state("wifi", "Missing complete 9006W Wi-Fi NV table; inspect diamond-firmware status")
		return
	}
	m.reloadRegulatoryDB()
	// Remoteproc running precedes asynchronous SMD/NV/wcn36xx registration.
	iface := waitWifiInterface(m.ctx, wifiInterface, 20*time.Second)
	if iface == "" {
		m.state("wifi", "No unique wireless interface. Inspect WCNSS firmware/calibration logs.")
		m.captureRadioKernel("wifi-link")
		return
	}
	if err := m.prepareWifiAddress(iface); err != nil {
		m.state("wifi", err.Error())
		return
	}
	// Ask the kernel to enable the selected, validated interface before
	// launching the supplicant. A driver/firmware rejection is not an
	// authentication failure and must not be reported as a generic timeout.
	// WCN36xx HAL transactions may each wait 10 seconds. A five-second
	// userspace timeout killed ip before the kernel could report the result.
	// The 9006W logs show a second identical NV timeout followed by a
	// WCNSS watchdog crash. Do not submit a second link request to an
	// unresponsive firmware instance; a new boot is the next test boundary.
	index, indexErr := os.ReadFile(filepath.Join("/sys/class/net", iface, "ifindex"))
	if indexErr != nil || !wifiLinkIdentity("/sys/class/net", iface, index) || !wifiRetryState("/sys/class/net", "/sys/class/remoteproc", iface, index) {
		m.state("wifi", "WCNSS/interface changed before link-up; startup refused")
		return
	}
	// Optional local A/B diagnostic. Keep WCNSS, its control-channel setup,
	// watchdog and health monitoring running, but do not issue WLAN link-up.
	controlOnly, markerErr := wifiControlOnly("/run/diamond-data/system/wifi-control-only")
	if markerErr != nil {
		m.state("wifi", "Invalid Wi-Fi diagnostic marker; no link attempt")
		return
	}
	if controlOnly {
		m.state("wifi-diagnostic", "control-only: WLAN link-up deliberately omitted")
		m.state("wifi", "Control-only diagnostic; no WLAN HAL startup requested")
		m.captureRadioKernel("wifi-link")
		return
	}
	m.state("wifi-diagnostic", "normal: one WLAN link attempt")
	// Test whether the first request is racing the firmware's post-NV boot.
	// Keep the original one-attempt rule, watchdog and recovery policy.
	m.state("wifi-settle", "waiting 8 seconds before first WLAN HAL request")
	if err := waitWifiStartupSettle(m.ctx, wifiStartupSettle, 250*time.Millisecond, func() bool {
		return wifiProcessorReady(processor) == nil && wifiLinkIdentity("/sys/class/net", iface, index) && wifiRetryState("/sys/class/net", "/sys/class/remoteproc", iface, index) && wifiInterface() == iface
	}); err != nil {
		m.state("wifi-settle", "aborted; no link attempt issued")
		if wifiProcessorReady(processor) == nil {
			m.state("wifi", err.Error())
		}
		m.captureRadioKernel("wifi-link")
		return
	}
	m.state("wifi-settle", "8-second stability observation completed; first link attempt")
	endTrace, traced := wifiStartupTrace("/sys/module/wcn36xx/parameters/debug_mask")
	if traced {
		m.state("wifi-trace", "SMD/HAL metadata trace requested during startup; inspect private kernel snapshot")
	}
	out, err := wifiLinkBringup(m.ctx, func() ([]byte, error) {
		return m.run(wifiLinkDeadline, "/sbin/diamond-app", "service", "ip", "link", "set", "dev", iface, "up")
	})
	endTrace()
	if err != nil {
		kernel := m.captureRadioKernel("wifi-link")
		if reason := wifiLinkKernelDiagnosis(kernel); reason != "" {
			m.state("wifi-handshake", reason)
		}
		// Do not overwrite a recorded terminal processor failure with a
		// stale link attempt. The monitor owns later state transitions.
		if wifiProcessorReady(processor) == nil {
			m.state("wifi", wifiLinkFailure(err, out))
		}
		return
	}
	flags, err := os.ReadFile(filepath.Join("/sys/class/net", iface, "flags"))
	if err != nil || !wifiLinkIsUp(flags) || !wifiLinkIdentity("/sys/class/net", iface, index) || wifiProcessorReady(processor) != nil {
		m.state("wifi", "Link command returned but kernel IFF_UP is not confirmed; supplicant not started")
		m.captureRadioKernel("wifi-link")
		return
	}
	config := "ctrl_interface=DIR=/run/wpa_supplicant\nupdate_config=0\n"
	if err := os.WriteFile(serviceRoot+"/wpa.conf", []byte(config), 0600); err != nil {
		m.state("wifi", err.Error())
		return
	}
	wpa, err := m.start("wpa_supplicant", "-u", "-i", iface, "-D", "nl80211", "-c", serviceRoot+"/wpa.conf")
	if err != nil {
		return
	}
	if err := m.ready(wpa, func() bool {
		return isSocket("/run/wpa_supplicant/"+iface) && m.busNameOwned("fi.w1.wpa_supplicant1")
	}, 15*time.Second); err != nil {
		m.state("wifi", err.Error())
		return
	}
	// dhcpcd owns address/routes; our hook updates only the shared resolver.
	_, err = m.start("dhcpcd", "-B", "--script", "/opt/diamond/libexec/dhcp-hook.sh", iface)
	if err != nil {
		m.state("wifi", err.Error())
		return
	}
	if wifiProcessorReady(processor) != nil || !wifiLinkIdentity("/sys/class/net", iface, index) {
		m.state("wifi", "WCNSS/interface lost during service startup; reboot after inspecting diagnostics")
		return
	}
	m.state("wifi", "supplicant ready; choose a network in Settings")
}

func randomWithContext(ctx context.Context, destination []byte) error {
	ready := make(chan struct {
		data []byte
		err  error
	}, 1)
	go func() {
		data := make([]byte, len(destination))
		_, err := rand.Read(data)
		ready <- struct {
			data []byte
			err  error
		}{data, err}
	}()
	select {
	case <-ctx.Done():
		return ctx.Err()
	case result := <-ready:
		copy(destination, result.data)
		return result.err
	}
}

func waitWifiInterface(ctx context.Context, inspect func() string, maximum time.Duration) string {
	timer := time.NewTimer(maximum)
	defer timer.Stop()
	ticker := time.NewTicker(100 * time.Millisecond)
	defer ticker.Stop()
	for {
		if ctx.Err() != nil {
			return ""
		}
		if name := inspect(); name != "" {
			return name
		}
		select {
		case <-ctx.Done():
			return ""
		case <-timer.C:
			return ""
		case <-ticker.C:
		}
	}
}

func copyNV(source, destination string, size int64) (string, error) {
	if size <= 0 || size > 16*1024*1024 {
		return "", errors.New("NV size exceeds bound")
	}
	// Existing private copies retain modem updates. Never truncate them, and
	// never follow a link to an OEM partition or to unrelated user data.
	if info, err := os.Lstat(destination); err == nil {
		if !info.Mode().IsRegular() || info.Size() != size || info.Mode().Perm()&0077 != 0 {
			return "", errors.New("existing NV copy has wrong type, size or permissions")
		}
		f, err := os.Open(destination)
		if err != nil {
			return "", err
		}
		defer f.Close()
		h := sha256.New()
		if _, err := io.Copy(h, f); err != nil {
			return "", err
		}
		return hex.EncodeToString(h.Sum(nil)), nil
	} else if !os.IsNotExist(err) {
		return "", err
	}
	f, err := os.Open(source)
	if err != nil {
		return "", err
	}
	defer f.Close()
	tmp := destination + ".new"
	o, err := os.OpenFile(tmp, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0600)
	if err != nil {
		return "", err
	}
	defer os.Remove(tmp)
	h := sha256.New()
	n, err := io.CopyN(io.MultiWriter(o, h), f, size)
	if err != nil || n != size {
		o.Close()
		return "", fmt.Errorf("NV clone incomplete: %d of %d: %v", n, size, err)
	}
	if err = o.Sync(); err != nil {
		o.Close()
		return "", err
	}
	if err = o.Close(); err != nil {
		return "", err
	}
	if err = os.Rename(tmp, destination); err != nil {
		return "", err
	}
	return hex.EncodeToString(h.Sum(nil)), nil
}

func modemNVFiles() [][2]string {
	return [][2]string{{"modemst1", "modem_fs1"}, {"modemst2", "modem_fs2"}, {"fsg", "modem_fsg"}, {"fsc", "modem_fsc"}, {"tunning", "modem_tunning"}}
}

func (m *serviceManager) prepareNV() error {
	directory := "/run/diamond-data/system/rmtfs"
	if i, err := os.Lstat(directory); err == nil && !i.IsDir() {
		return errors.New("NV directory is not a directory")
	}
	if err := os.MkdirAll(directory, 0700); err != nil {
		return err
	}
	if err := os.Chmod(directory, 0700); err != nil {
		return err
	}
	receipt := map[string]map[string]interface{}{}
	// The stock 9006W labels the modem calibration partition "tunning".
	// RMTFS requests /boot/modem_tunning. Supply a private copy, just as
	// for the other EFS files; never invent data or write the OEM partition.
	for _, pair := range modemNVFiles() {
		out, err := m.queryFirmware("partition", pair[0])
		if err != nil {
			return fmt.Errorf("NV %s: %v", pair[0], err)
		}
		path := strings.TrimSpace(string(out))
		if !strings.HasPrefix(path, "/dev/mmcblk0p") || strings.ContainsAny(path, " \n\t") {
			return errors.New("unexpected NV block path")
		}
		info, err := os.Stat(path)
		if err != nil || info.Mode()&os.ModeDevice == 0 || info.Mode()&os.ModeCharDevice != 0 {
			return errors.New("NV source is not a block device")
		}
		data, err := os.ReadFile("/sys/class/block/" + filepath.Base(path) + "/size")
		if err != nil {
			return err
		}
		var sectors int64
		if _, err = fmt.Sscan(string(data), &sectors); err != nil || sectors <= 0 || sectors > 32768 {
			return errors.New("invalid NV source size")
		}
		digest, err := copyNV(path, filepath.Join(directory, pair[1]), sectors*512)
		if err != nil {
			return err
		}
		receipt[pair[0]] = map[string]interface{}{"bytes": sectors * 512, "private_copy_sha256": digest, "original_partition_written": false}
	}
	data, _ := json.MarshalIndent(receipt, "", "  ")
	return os.WriteFile(directory+"/copies.json", append(data, '\n'), 0600)
}

func (m *serviceManager) startModem() {
	if m.ctx.Err() != nil {
		return
	}
	// Keep the complete modem service chain out of the diagnostic boot.
	// Never stop an already-running processor to manufacture a valid test.
	isolate, isolationErr := wifiModemIsolation("/run/diamond-data/system/wifi-isolate-modem", "/run/diamond-storage-kind")
	if isolationErr != nil {
		m.state("wifi-isolation", "invalid isolation marker; modem startup refused")
		m.state("modem", "startup omitted due to invalid Wi-Fi isolation marker")
		return
	}
	if isolate {
		m.state("modem", "startup deliberately omitted for Wi-Fi isolation")
		processor, err := modemRemoteproc("/sys/class/remoteproc")
		if err == nil {
			state, readErr := os.ReadFile(filepath.Join(processor, "state"))
			if readErr == nil && strings.TrimSpace(string(state)) == "offline" {
				m.state("modem-processor", "offline")
				m.state("wifi-isolation", "active: modem observed offline")
				return
			}
		}
		m.state("wifi-isolation", "invalid test: modem offline state not confirmed")
		return
	}
	if _, err := os.Stat("/run/diamond-firmware/files/modem.mdt"); err != nil {
		m.state("modem", "OEM modem firmware missing")
		return
	}
	if err := validateRmtfsMemory("/sys/class/rmtfs/qcom_rmtfs_mem1"); err != nil {
		m.state("modem", "RMTFS shared memory is incompatible; modem stays stopped: "+err.Error())
		return
	}
	processor, err := modemRemoteproc("/sys/class/remoteproc")
	if err != nil {
		m.state("modem", err.Error())
		return
	}
	if err := m.prepareNV(); err != nil {
		m.state("modem", "NV preparation failed: "+err.Error())
		return
	}
	// Linux 6.12 supplies the QRTR name service in the kernel. Do not
	// start the obsolete userspace name server (kernel integration since 5.7).
	// RMTFS is still required and its actual service registration is checked.
	m.state("qrtr-ns", "kernel name service; RMTFS registration required")
	rmt, err := m.start("rmtfs", "-o", "/run/diamond-data/system/rmtfs")
	if err != nil {
		return
	}
	// Observe the actual QRTR registration; an empty successful lookup and a
	// merely living process do not establish remote-filesystem readiness.
	if err = m.ready(rmt, func() bool {
		out, e := m.run(2*time.Second, "/sbin/diamond-app", "service", "qrtr-lookup", "14")
		return e == nil && qrtrServiceListed(out, 14)
	}, 10*time.Second); err != nil {
		m.state("modem", err.Error())
		return
	}
	if err = os.WriteFile("/run/diamond/rmtfs.ready", []byte(fmt.Sprint(rmt.cmd.Process.Pid)+"\n"), 0600); err != nil {
		return
	}
	out, err := m.run(40*time.Second, "/bin/sh", "/sbin/diamond-firmware", "modem-start")
	_ = os.WriteFile("/run/diagnostics/modem-start.log", out, 0600)
	if err != nil {
		m.state("modem", err.Error())
		m.captureRadioKernel("modem-start")
		return
	}
	go m.monitorModem(processor)
	// Wait through the observed immediate EFS/DSP crash window.
	if err := waitStableModem(m.ctx, func() string {
		data, err := os.ReadFile(filepath.Join(processor, "state"))
		return modemHealthState(data, err)
	}, 2*time.Second, 8*time.Second); err != nil {
		m.state("modem", "Modem not stable: "+err.Error()+"; inspect modem-health.json and rmtfs.log")
		m.captureRadioKernel("modem-start")
		return
	}
	if !m.busNameOwned("org.freedesktop.PolicyKit1") {
		m.state("modem", "Remote processor started; ModemManager cannot start until PolicyKit is ready")
		return
	}
	if err := m.startModemUdev(); err != nil {
		m.state("modem", "Modem control discovery unavailable: "+err.Error())
		return
	}
	// The legacy MSM8916 UIM firmware may not select a primary GW
	// provisioning session itself. Inspect it before ModemManager owns the
	// QMI port. A missing/locked/ambiguous SIM never blocks manager startup.
	if !m.busNameOwned("org.freedesktop.ModemManager1") {
		_, err := m.run(40*time.Second, "/sbin/diamond-app", "service", "diamond-sim-prepare", "prepare")
		if err != nil {
			m.state("sim-preparation", "not completed; inspect sim-preparation.json")
		} else {
			m.state("sim-preparation", "checked; inspect sim-preparation.json")
		}
	}
	// Only the userspace manager is supervised. The modem processor and
	// RMTFS remain untouched; a crashed DSP is never automatically restarted.
	m.superviseModemManager(processor)
}

// A missing D-Bus name after firmware startup must not strand the phone for
// this entire boot. Retry only after an owned process has actually exited.
func (m *serviceManager) superviseModemManager(processor string) {
	for attempt := 1; attempt <= 3; attempt++ {
		if m.ctx.Err() != nil {
			return
		}
		state, err := os.ReadFile(filepath.Join(processor, "state"))
		if modemHealthState(state, err) != "running" {
			return
		}
		if m.busNameOwned("org.freedesktop.ModemManager1") {
			m.state("modem", "Existing ModemManager owner; not launching a duplicate")
			return
		}
		m.state("modem-manager-attempt", strconv.Itoa(attempt))
		modem, err := m.start("ModemManager", "--no-auto-scan")
		if err == nil {
			if e := m.ready(modem, func() bool { return m.busNameOwned("org.freedesktop.ModemManager1") }, 15*time.Second); e != nil {
				m.state("modem", "ModemManager not ready; waiting for owned process or late bus registration")
			}
			// Discovery belongs to the particular manager process. Do not
			// send events to a new manager until it has claimed the bus.
			ticker := time.NewTicker(time.Second)
			ready := false
			discoveryStarted := false
		monitor:
			for {
				select {
				case <-m.ctx.Done():
					ticker.Stop()
					return
				case <-modem.done:
					break monitor
				case <-ticker.C:
					state, e := os.ReadFile(filepath.Join(processor, "state"))
					if modemHealthState(state, e) != "running" {
						ticker.Stop()
						return
					}
					owned := m.busNameOwned("org.freedesktop.ModemManager1")
					if owned && !ready {
						ready = true
						m.state("ModemManager", "running")
						m.state("modem", "ModemManager bus ready; discovery and SIM registration measured separately")
						if !discoveryStarted {
							discoveryStarted = true
							go m.monitorModemPorts(processor, modem)
						}
					} else if !owned && ready {
						// A living process must never be duplicated. Preserve its
						// diagnostics until it exits or claims the bus again.
						ready = false
						m.state("modem", "ModemManager lost its bus name; waiting for owned process")
					}
				}
			}
			ticker.Stop()
		}
		if m.ctx.Err() != nil {
			return
		}
		m.state("modem", "ModemManager exited; inspect private ModemManager.log")
		if attempt == 3 {
			break
		}
		select {
		case <-m.ctx.Done():
			return
		case <-time.After(time.Duration(attempt) * 3 * time.Second):
		}
	}
	m.state("modem-manager-attempt", "restart budget exhausted; inspect ModemManager.log")
}

func qrtrServiceListed(data []byte, service uint64) bool {
	if len(data) > 65536 {
		return false
	}
	for _, line := range strings.Split(string(data), "\n") {
		fields := strings.Fields(line)
		if len(fields) < 5 {
			continue
		}
		var values [5]uint64
		valid := true
		for i := range values {
			v, e := strconv.ParseUint(fields[i], 10, 32)
			if e != nil {
				valid = false
				break
			}
			values[i] = v
		}
		if valid && values[0] == service && values[1] > 0 && values[4] > 0 {
			return true
		}
	}
	return false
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

// Run only the existing fixed shutdown commands. A killed shell must not
// leave descendants holding output pipes or storage mounts. The deadline is
// not permission to proceed with an unconfirmed stop.
func runShutdownCommand(timeout time.Duration, path string, args ...string) ([]byte, error) {
	ctx, cancel := context.WithTimeout(context.Background(), timeout)
	defer cancel()
	cmd := exec.CommandContext(ctx, path, args...)
	cmd.Env = []string{"PATH=/bin:/sbin:/usr/bin:/usr/sbin"}
	cmd.SysProcAttr = &syscall.SysProcAttr{Setpgid: true}
	cmd.Cancel = func() error { return syscall.Kill(-cmd.Process.Pid, syscall.SIGKILL) }
	cmd.WaitDelay = 2 * time.Second
	out, err := cmd.CombinedOutput()
	if ctx.Err() != nil {
		return out, fmt.Errorf("shutdown command deadline: %w (process result: %v)", ctx.Err(), err)
	}
	return out, err
}

func (m *serviceManager) stopStage(stage string) {
	m.state("shutdown", stage)
	powerTransitionStage("services", stage)
}

func (m *serviceManager) stop() error {
	m.stopStage("stopping foreground application")
	if out, err := runShutdownCommand(12*time.Second, "/sbin/diamond-app", "stop"); err != nil {
		return fmt.Errorf("foreground app did not stop: %w: %s; services and data retained", err, strings.TrimSpace(string(out)))
	}
	m.stopStage("stopping modem while remote storage is available")
	// Stop cellular processor while its remote-filesystem child still exists.
	paths, _ := filepath.Glob("/sys/class/remoteproc/remoteproc*/device/of_node/compatible")
	for _, path := range paths {
		data, _ := os.ReadFile(path)
		if !isMsm8916ModemCompatible(data) {
			continue
		}
		// compatible is a file below device/of_node. Walk to remoteprocN,
		// not the remoteproc class directory, before opening its state.
		state := filepath.Join(filepath.Dir(filepath.Dir(filepath.Dir(path))), "state")
		err := confirmRemoteprocStop(func() ([]byte, error) { return os.ReadFile(state) }, func() error {
			_, err := runShutdownCommand(20*time.Second, "/bin/busybox", "sh", "-c", "printf 'stop\\n' > \"$1\"", "sh", state)
			return err
		})
		if err != nil {
			return fmt.Errorf("modem stop unconfirmed: %w; rmtfs and private NV storage retained", err)
		}
	}
	m.stopStage("terminating owned services")
	m.mu.Lock()
	children := append([]*serviceProcess(nil), m.children...)
	m.mu.Unlock()
	for i := len(children) - 1; i >= 0; i-- {
		p := children[i]
		select {
		case <-p.done:
			continue
		default:
		}
		_ = syscall.Kill(-p.cmd.Process.Pid, syscall.SIGTERM)
	}
	if !waitServices(children, 5*time.Second) {
		for _, p := range children {
			select {
			case <-p.done:
			default:
				_ = syscall.Kill(-p.cmd.Process.Pid, syscall.SIGKILL)
			}
		}
		if !waitServices(children, 2*time.Second) {
			return errors.New("owned services have not exited after termination; data mounts retained")
		}
	}
	_ = os.Remove("/run/diamond/rmtfs.ready")
	// Mount namespaces held by children have now gone away. Flush/unmount the
	// private data bind mounts before requesting kernel poweroff.
	m.stopStage("syncing and unmounting persistent storage")
	out, err := runShutdownCommand(20*time.Second, "/bin/sh", "/sbin/diamond-storage", "stop")
	if err != nil {
		return fmt.Errorf("storage stop: %v: %s", err, out)
	}
	m.stopStage("services stopped and storage flushed")
	return nil
}

func confirmRemoteprocStop(read func() ([]byte, error), stop func() error) error {
	data, err := read()
	if err != nil {
		return err
	}
	current := strings.TrimSpace(string(data))
	if current == "offline" || current == "detached" {
		return nil
	}
	if current != "running" && current != "crashed" {
		return fmt.Errorf("unexpected processor state %q", current)
	}
	stopErr := stop()
	// A remoteproc can finish stopping between the initial state read and
	// the sysfs request. Its confirmed final state, not the exit code of
	// the write alone, determines whether its storage may be released.
	data, err = read()
	if err != nil {
		return fmt.Errorf("remoteproc state after stop: %w", err)
	}
	current = strings.TrimSpace(string(data))
	if current == "offline" || current == "detached" {
		return nil
	}
	if stopErr != nil {
		return fmt.Errorf("processor remained %q after stop: %w", current, stopErr)
	}
	return fmt.Errorf("processor remained %q after stop", current)
}

func waitServices(children []*serviceProcess, maximum time.Duration) bool {
	deadline := time.NewTimer(maximum)
	defer deadline.Stop()
	for _, p := range children {
		select {
		case <-p.done:
		case <-deadline.C:
			return false
		}
	}
	return true
}

func startServices() error {
	if err := os.MkdirAll(serviceRoot, 0700); err != nil {
		return err
	}
	if err := os.Chmod(serviceRoot, 0700); err != nil {
		return err
	}
	listener, err := net.ListenUnix("unix", &net.UnixAddr{Name: serviceSocket, Net: "unix"})
	if err != nil {
		return fmt.Errorf("service supervisor already active or socket unavailable: %w", err)
	}
	defer listener.Close()
	_ = os.Chmod(serviceSocket, 0600)
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	m := &serviceManager{ctx: ctx, states: map[string]string{}}
	startupDone := make(chan struct{})
	// All child creation must finish before stop tears down their mounts.
	// Include the broker in the same bounded quiescence wait; waiting for it
	// separately could keep a power request blocked indefinitely.
	go func() {
		defer close(startupDone)
		cardDone := make(chan struct{})
		go func() { defer close(cardDone); m.watchCard() }()
		m.startup()
		m.brokerWG.Wait()
		<-cardDone
	}()
	requests := make(chan *net.UnixConn)
	closed := make(chan struct{})
	defer close(closed)
	go func() {
		for {
			conn, err := listener.AcceptUnix()
			if err != nil {
				return
			}
			raw, err := conn.SyscallConn()
			if err != nil {
				conn.Close()
				continue
			}
			allowed := false
			_ = raw.Control(func(fd uintptr) {
				u, e := syscall.GetsockoptUcred(int(fd), syscall.SOL_SOCKET, syscall.SO_PEERCRED)
				allowed = e == nil && u.Uid == 0
			})
			_ = conn.SetReadDeadline(time.Now().Add(2 * time.Second))
			buf := make([]byte, 16)
			n, _ := conn.Read(buf)
			if !allowed || string(buf[:n]) != "stop\n" {
				conn.Close()
				continue
			}
			select {
			case requests <- conn:
			case <-closed:
				conn.Close()
				return
			}
		}
	}()
	signals := make(chan os.Signal, 1)
	signal.Notify(signals, syscall.SIGTERM, syscall.SIGINT)
	defer signal.Stop(signals)
	for {
		var requester *net.UnixConn
		select {
		case requester = <-requests:
		case <-signals:
		}
		m.stopStage("cancelling service startup")
		cancel()
		select {
		case <-startupDone:
			m.stopStage("stopping foreground app, modem, services and storage")
			err = m.stop()
		case <-time.After(12 * time.Second):
			err = errors.New("startup has not quiesced; services and data retained")
		}
		if requester != nil {
			if err != nil {
				_, _ = fmt.Fprintf(requester, "error: %s\n", err)
			} else {
				_, _ = io.WriteString(requester, "stopped\n")
			}
			requester.Close()
		}
		if err == nil {
			return nil
		}
		// Keep ownership and the stop socket alive after an unconfirmed stop.
		// The caller reports failure; a later explicit shutdown can retry.
		m.stopStage(err.Error())
	}
}

func stopServices() error {
	conn, err := net.DialTimeout("unix", serviceSocket, 2*time.Second)
	if err != nil {
		if _, e := os.Lstat(serviceSocket); os.IsNotExist(e) {
			return nil
		}
		return err
	}
	defer conn.Close()
	_ = conn.SetDeadline(time.Now().Add(80 * time.Second))
	if _, err = io.WriteString(conn, "stop\n"); err != nil {
		return err
	}
	data, err := io.ReadAll(io.LimitReader(conn, 4096))
	if err != nil {
		return err
	}
	if string(data) != "stopped\n" {
		return fmt.Errorf("%s", strings.TrimSpace(string(data)))
	}
	return nil
}
