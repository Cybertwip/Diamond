// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//go:build linux

package main

import (
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"strings"
	"syscall"
	"time"
)

var wwanControlName = regexp.MustCompile("^wwan[0-9]{1,3}(qmi|at)[0-9]{1,3}$")
var modemNetName = regexp.MustCompile("^[A-Za-z0-9_-]{1,15}$")
var modemRuleMetadata = regexp.MustCompile("^ENV\\{[A-Z0-9_]+\\}[+:-]?$")

type modemPort struct{ subsystem, name, sysfs string }

func (p modemPort) key() string { return p.subsystem + "/" + p.name }
func (p modemPort) event(action string) string {
	return "action=" + action + ",subsystem=" + p.subsystem + ",name=" + p.name + ",uid=qcom-soc"
}

func descendant(path, parent string) bool {
	return strings.HasPrefix(path, parent+string(filepath.Separator))
}

func scanModemPorts(sysfs, processor string) ([]modemPort, error) {
	// remoteprocN is a class child. RPMSG WWAN and BAM-DMUX interfaces are
	// siblings of that class child under its physical platform device.
	physical, err := filepath.EvalSymlinks(filepath.Join(processor, "device"))
	if err != nil {
		return nil, err
	}
	root, err := filepath.EvalSymlinks(filepath.Join(sysfs, "devices"))
	if err != nil || !descendant(physical, root) {
		return nil, errors.New("modem processor is not a physical sysfs device")
	}
	compatible, err := os.ReadFile(filepath.Join(physical, "of_node", "compatible"))
	if err != nil || !isMsm8916ModemCompatible(compatible) {
		return nil, errors.New("modem platform identity changed during discovery")
	}
	var ports []modemPort
	for _, subsystem := range []string{"wwan", "net"} {
		entries, err := os.ReadDir(filepath.Join(sysfs, "class", subsystem))
		if err != nil {
			if os.IsNotExist(err) {
				continue
			}
			return nil, err
		}
		if len(entries) > 256 {
			return nil, errors.New("modem interface enumeration exceeds bound")
		}
		for _, entry := range entries {
			name := entry.Name()
			if (subsystem == "wwan" && !wwanControlName.MatchString(name)) || (subsystem == "net" && !modemNetName.MatchString(name)) {
				continue
			}
			path, err := filepath.EvalSymlinks(filepath.Join(sysfs, "class", subsystem, name))
			if err != nil || !descendant(path, physical) {
				continue
			}
			if subsystem == "wwan" {
				kind, err := os.ReadFile(filepath.Join(path, "type"))
				value := strings.TrimSpace(string(kind))
				if err != nil || (value != "QMI" && value != "AT") || (value == "QMI" && !strings.Contains(name, "qmi")) || (value == "AT" && !strings.Contains(name, "at")) {
					continue
				}
			} else {
				device, err := filepath.EvalSymlinks(filepath.Join(path, "device"))
				if err != nil || !descendant(device, physical) {
					continue
				}
				driver, err := filepath.EvalSymlinks(filepath.Join(device, "driver"))
				if err != nil || filepath.Base(driver) != "bam-dmux" {
					continue
				}
			}
			ports = append(ports, modemPort{subsystem, name, path})
			if len(ports) > 32 {
				return nil, errors.New("too many physical MSM8916 modem ports")
			}
		}
	}
	sort.Slice(ports, func(i, j int) bool { return ports[i].key() < ports[j].key() })
	return ports, nil
}

func modemPortClassified(data []byte, port modemPort) bool {
	if len(data) > 65536 {
		return false
	}
	values := map[string]string{}
	for _, line := range strings.Split(string(data), "\n") {
		key, value, ok := strings.Cut(line, "=")
		if !ok {
			continue
		}
		if _, exists := values[key]; exists {
			return false
		}
		values[key] = value
	}
	return values["ID_MM_CANDIDATE"] == "1" && values["ID_MM_QCOM_SOC"] == "1" && values["ID_MM_PHYSDEV_UID"] == "qcom-soc" &&
		values["SUBSYSTEM"] == port.subsystem && (port.subsystem != "wwan" || values["DEVNAME"] == "/dev/"+port.name) &&
		values["ID_MM_DEVICE_IGNORE"] != "1" && values["ID_MM_PORT_IGNORE"] != "1"
}

func modemPortNodeReady(devices string, port modemPort) bool {
	if port.subsystem == "net" {
		return true
	}
	info, err := os.Lstat(filepath.Join(devices, port.name))
	if err != nil || info.Mode()&os.ModeCharDevice == 0 {
		return false
	}
	st, ok := info.Sys().(*syscall.Stat_t)
	if !ok {
		return false
	}
	device := uint64(st.Rdev)
	major := (device>>8)&0xfff | (device>>32)&0xfffff000
	minor := device&0xff | (device>>12)&0xffffff00
	expected, err := os.ReadFile(filepath.Join(port.sysfs, "dev"))
	return err == nil && len(expected) <= 32 && strings.TrimSpace(string(expected)) == fmt.Sprintf("%d:%d", major, minor)
}

func prepareModemUdevRules(source, destination string) error {
	if info, err := os.Lstat(destination); err == nil && !info.IsDir() {
		return errors.New("modem udev rule staging is not a directory")
	}
	if err := os.MkdirAll(destination, 0755); err != nil {
		return err
	}
	for _, name := range []string{"77-mm-qcom-soc.rules", "80-mm-candidate.rules"} {
		path := filepath.Join(source, name)
		info, err := os.Lstat(path)
		if err != nil || !info.Mode().IsRegular() || info.Size() == 0 || info.Size() > 65536 {
			return fmt.Errorf("packaged modem rule is not a bounded regular file: %s", name)
		}
		data, err := os.ReadFile(path)
		if err != nil {
			return err
		}
		// These classifier files may set metadata, but never rename interfaces,
		// change device permissions, write sysfs or execute an external helper.
		for _, line := range strings.Split(string(data), "\n") {
			line = strings.TrimSpace(line)
			if strings.HasPrefix(line, "#") {
				continue
			}
			for _, field := range strings.Split(line, ",") {
				field = strings.TrimSpace(field)
				equals := strings.IndexByte(field, '=')
				if equals < 0 {
					if field == "" {
						continue
					}
					return fmt.Errorf("packaged modem rule has an unsupported field: %s", name)
				}
				if equals+1 < len(field) && field[equals+1] == '=' || equals > 0 && field[equals-1] == '!' {
					continue
				}
				key := strings.TrimSpace(field[:equals])
				if !modemRuleMetadata.MatchString(key) && key != "GOTO" && key != "LABEL" {
					return fmt.Errorf("packaged modem rule contains a non-metadata action: %s", name)
				}
			}
		}
		target := filepath.Join(destination, name)
		if info, err := os.Lstat(target); err == nil && !info.Mode().IsRegular() {
			return errors.New("staged modem rule is not a regular file")
		}
		if err := os.WriteFile(target, data, 0644); err != nil {
			return err
		}
	}
	entries, err := os.ReadDir(destination)
	if err != nil {
		return err
	}
	if len(entries) != 2 {
		return errors.New("unexpected additional modem udev rules")
	}
	return nil
}

func (m *serviceManager) startModemUdev() error {
	if err := prepareModemUdevRules("/opt/diamond/runtime/usr/lib/udev/rules.d", "/run/diamond-services/udev-rules"); err != nil {
		return err
	}
	if err := os.MkdirAll("/run/udev/rules.d", 0755); err != nil {
		return err
	}
	udev, err := m.start("systemd-udevd")
	if err != nil {
		return err
	}
	return m.ready(udev, func() bool { return isSocket("/run/udev/control") }, 10*time.Second)
}

type modemPortOperations struct {
	trigger    func(modemPort) error
	properties func(modemPort) ([]byte, error)
	nodeReady  func(modemPort) bool
	report     func(string, modemPort) error
}

type modemPortDiscovery struct {
	known     map[string]modemPort
	triggered map[string]modemPort
}

func (d *modemPortDiscovery) update(ports []modemPort, ops modemPortOperations) string {
	if d.known == nil {
		d.known = map[string]modemPort{}
		d.triggered = map[string]modemPort{}
	}
	current := map[string]modemPort{}
	for _, port := range ports {
		current[port.key()] = port
	}
	message := "Waiting for actual MSM8916 QMI/AT control ports"
	for key, port := range d.triggered {
		if now, present := current[key]; !present || now != port {
			delete(d.triggered, key)
		}
	}
	for key, port := range d.known {
		if now, present := current[key]; present && now == port {
			continue
		}
		if err := ops.report("remove", port); err == nil {
			delete(d.known, key)
		} else {
			message = "ModemManager has not acknowledged removal of a modem port"
		}
	}
	for _, port := range ports {
		if _, present := d.known[port.key()]; present {
			continue
		}
		if _, triggered := d.triggered[port.key()]; !triggered {
			if err := ops.trigger(port); err != nil {
				message = "Modem coldplug failed: " + err.Error()
				continue
			}
			d.triggered[port.key()] = port
		}
		properties, err := ops.properties(port)
		if err != nil || !modemPortClassified(properties, port) {
			message = "Waiting for packaged modem udev classification"
			continue
		}
		if !ops.nodeReady(port) {
			message = "Waiting for actual modem control device nodes"
			continue
		}
		if err := ops.report("add", port); err != nil {
			message = "ModemManager rejected a physical modem port: " + err.Error()
			continue
		}
		d.known[port.key()] = port
	}
	reported := 0
	for key, port := range current {
		if d.known[key] == port {
			reported++
		}
	}
	if reported > 0 {
		message = fmt.Sprintf("%d physical MSM8916 ports reported, %d awaiting discovery; registration and signal are measured separately", reported, len(current)-reported)
	}
	return message
}

func (m *serviceManager) monitorModemPorts(processor string, manager *serviceProcess) {
	ticker := time.NewTicker(time.Second)
	defer ticker.Stop()
	discovery := modemPortDiscovery{}
	previous := ""
	ops := modemPortOperations{
		trigger: func(port modemPort) error {
			// Replay only an identified physical modem descendant. The daemon
			// applies metadata rules; no port is opened and no radio is reset.
			return os.WriteFile(filepath.Join(port.sysfs, "uevent"), []byte("add\n"), 0200)
		},
		properties: func(port modemPort) ([]byte, error) {
			return m.run(2*time.Second, "/sbin/diamond-app", "service", "udevadm", "info", "--query=property", "--path="+port.sysfs)
		},
		nodeReady: func(port modemPort) bool { return modemPortNodeReady("/dev", port) },
		report: func(action string, port modemPort) error {
			_, err := m.run(3*time.Second, "/sbin/diamond-app", "service", "mmcli", "--report-kernel-event="+port.event(action))
			return err
		},
	}
	for {
		if m.ctx.Err() != nil {
			return
		}
		select {
		case <-manager.done:
			return
		default:
		}
		state, err := os.ReadFile(filepath.Join(processor, "state"))
		var ports []modemPort
		if modemHealthState(state, err) == "running" {
			ports, err = scanModemPorts("/sys", processor)
		}
		message := discovery.update(ports, ops)
		if err != nil {
			message = "Modem port discovery failed: " + err.Error()
		}
		if message != previous {
			m.state("modem-discovery", message)
			previous = message
		}
		select {
		case <-m.ctx.Done():
			return
		case <-manager.done:
			return
		case <-ticker.C:
		}
	}
}
