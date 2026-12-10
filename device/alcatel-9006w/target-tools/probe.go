// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Copyright (c) 2026, Cybertwip contributors.

package main

import (
	"bytes"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"path"
	"runtime"
	"sort"
	"strconv"
	"strings"
)

const (
	maxAttributeBytes = 64 * 1024
	maxClassEntries   = 64
)

// readAttribute has no caller-supplied path in the CLI. Every status path is
// listed below, and every per-device suffix is an explicit readable attribute.
func readAttribute(files fs.FS, name string) ([]byte, error) {
	if !fs.ValidPath(name) || (!strings.HasPrefix(name, "proc/") && !strings.HasPrefix(name, "sys/")) {
		return nil, errors.New("probe path is outside procfs/sysfs")
	}
	file, err := files.Open(name)
	if err != nil {
		return nil, err
	}
	defer file.Close()
	info, err := file.Stat()
	if err != nil {
		return nil, err
	}
	if !info.Mode().IsRegular() {
		return nil, errors.New("probe attribute is not a regular procfs/sysfs file")
	}
	data, err := io.ReadAll(io.LimitReader(file, maxAttributeBytes+1))
	if err != nil {
		return nil, err
	}
	if len(data) > maxAttributeBytes {
		return nil, fmt.Errorf("attribute exceeds %d bytes", maxAttributeBytes)
	}
	return data, nil
}

// identifyMSM8916 supports the stock 9006W kernel, which does not export its
// device tree. Related pinned socinfo code maps ID 206 to MSM8916 and supplies
// the exact Hardware name below. These are consistency checks, not hardware
// attestation. Never fall back past a readable conflicting identity.
func identifyMSM8916(files fs.FS) (string, error) {
	var details []string
	var deviceTree, socID string
	for _, name := range []string{"sys/firmware/devicetree/base/compatible", "proc/device-tree/compatible"} {
		data, err := readAttribute(files, name)
		if err != nil {
			details = append(details, fmt.Sprintf("/%s: %v", name, err))
			continue
		}
		matched := false
		for _, compatible := range bytes.Split(data, []byte{0}) {
			if string(compatible) == "qcom,msm8916" {
				matched = true
			}
		}
		if !matched {
			return "", fmt.Errorf("edl refused: conflicting device-tree identity at /%s: %s; expected exact token qcom,msm8916", name, quoted(data))
		}
		deviceTree = "/" + name
	}
	for _, name := range []string{"sys/devices/soc0/soc_id", "sys/bus/soc/devices/soc0/soc_id"} {
		data, err := readAttribute(files, name)
		if err != nil {
			details = append(details, fmt.Sprintf("/%s: %v", name, err))
			continue
		}
		if strings.TrimSpace(string(data)) != "206" {
			return "", fmt.Errorf("edl refused: conflicting SoC identity at /%s: %s; expected decimal 206 (MSM8916)", name, quoted(data))
		}
		socID = "/" + name
	}
	if deviceTree != "" {
		return deviceTree + " contains qcom,msm8916", nil
	}
	if socID != "" {
		data, err := readAttribute(files, "proc/cpuinfo")
		if err != nil {
			details = append(details, fmt.Sprintf("/proc/cpuinfo: %v", err))
		} else {
			found := false
			for _, line := range strings.Split(string(data), "\n") {
				key, value, ok := strings.Cut(line, ":")
				if !ok || strings.TrimSpace(key) != "Hardware" {
					continue
				}
				if strings.TrimSpace(value) != "Qualcomm Technologies, Inc MSM8916" {
					return "", fmt.Errorf("edl refused: conflicting CPU Hardware identity: %s; expected Qualcomm Technologies, Inc MSM8916", quoted([]byte(value)))
				}
				found = true
			}
			if found {
				return socID + "=206 and /proc/cpuinfo Hardware=Qualcomm Technologies, Inc MSM8916", nil
			}
			details = append(details, "/proc/cpuinfo has no Hardware field")
		}
	}
	return "", fmt.Errorf("edl refused: MSM8916 identity is not established; require device-tree token qcom,msm8916 or legacy SoC ID 206 plus exact CPU Hardware name; %s", strings.Join(details, "; "))
}

func quoted(data []byte) string {
	value := strings.TrimRight(string(data), "\x00\r\n")
	value = strings.ReplaceAll(value, "\x00", " | ")
	return strconv.QuoteToASCII(value)
}

type statusPrinter struct {
	out   io.Writer
	files fs.FS
	err   error
}

func (p *statusPrinter) printf(format string, args ...any) {
	if p.err == nil {
		_, p.err = fmt.Fprintf(p.out, format, args...)
	}
}

func (p *statusPrinter) attribute(name string) {
	if p.err != nil {
		return
	}
	data, err := readAttribute(p.files, name)
	if err != nil {
		p.printf("  /%s: unavailable (%s)\n", name, strconv.QuoteToASCII(err.Error()))
		return
	}
	p.printf("  /%s: %s\n", name, quoted(data))
}

func (p *statusPrinter) section(title string, names ...string) {
	p.printf("\n%s\n", title)
	for _, name := range names {
		p.attribute(name)
	}
}

// Read at most one small page of entries. This avoids unbounded discovery and
// deliberately does not traverse arbitrary hardware/driver directories.
func (p *statusPrinter) class(title, directory, prefix string, attributes ...string) {
	p.printf("\n%s\n", title)
	if p.err != nil {
		return
	}
	file, err := p.files.Open(directory)
	if err != nil {
		p.printf("  /%s: unavailable (%s)\n", directory, strconv.QuoteToASCII(err.Error()))
		return
	}
	defer file.Close()
	dir, ok := file.(fs.ReadDirFile)
	if !ok {
		p.printf("  /%s: directory listing unsupported\n", directory)
		return
	}
	entries, err := dir.ReadDir(maxClassEntries + 1)
	if err != nil && !errors.Is(err, io.EOF) {
		p.printf("  /%s: unavailable (%s)\n", directory, strconv.QuoteToASCII(err.Error()))
		return
	}
	truncated := len(entries) > maxClassEntries
	if truncated {
		entries = entries[:maxClassEntries]
	}
	sort.Slice(entries, func(i, j int) bool { return entries[i].Name() < entries[j].Name() })
	found := 0
	for _, entry := range entries {
		name := entry.Name()
		if !strings.HasPrefix(name, prefix) || name == "." || name == ".." || strings.ContainsAny(name, "/\\") {
			continue
		}
		found++
		for _, attribute := range attributes {
			p.attribute(path.Join(directory, name, attribute))
		}
	}
	if found == 0 {
		if truncated {
			p.printf("  No matches among the first %d entries in /%s; later entries were not inspected.\n", maxClassEntries, directory)
		} else {
			p.printf("  No matching entries in /%s.\n", directory)
		}
	}
	if truncated {
		p.printf("  Listing stopped at %d entries.\n", maxClassEntries)
	}
}

func printStatus(output io.Writer, files fs.FS) error {
	p := statusPrinter{out: output, files: files}
	p.printf("Diamond Alcatel 9006W target status v6 (r22.3.15; %s/%s)\n", runtime.GOOS, runtime.GOARCH)
	p.printf("Read-only procfs/sysfs snapshot; device nodes are not opened.\n")
	p.section("Kernel and device tree", "proc/version", kernelReleasePath, "proc/uptime", "proc/cmdline", "proc/meminfo",
		"sys/firmware/devicetree/base/model", "sys/firmware/devicetree/base/compatible",
		"proc/device-tree/model", "proc/device-tree/compatible")
	p.section("Legacy SoC identity", "sys/devices/soc0/soc_id", "sys/bus/soc/devices/soc0/soc_id", "proc/cpuinfo")
	if p.err == nil {
		evidence, err := identifyMSM8916(files)
		if err != nil {
			p.printf("  EDL identity check: %s\n", strconv.QuoteToASCII(err.Error()))
		} else {
			p.printf("  EDL identity check: %s\n", evidence)
		}
	}
	if p.err == nil {
		handler, err := identifyEDLHandler(files)
		if err != nil {
			p.printf("  EDL kernel handler: %s\n", strconv.QuoteToASCII(err.Error()))
		} else {
			p.printf("  EDL kernel handler: %s\n", handler)
		}
	}
	p.section("EDL recovery handler", edlReadyPath, "sys/kernel/diamond_edl/method")
	p.section("Legacy Android USB gadget", "sys/class/android_usb/android0/state",
		"sys/class/android_usb/android0/enable", "sys/class/android_usb/android0/functions",
		"sys/class/android_usb/android0/idVendor", "sys/class/android_usb/android0/idProduct")
	p.printf("  f_acm/acm_transports is write-only in the related legacy driver and is not read here.\n")
	p.class("USB device controllers", "sys/class/udc", "", "state", "current_speed", "maximum_speed")
	// ttyGS0 is the configured console. A generic scan of /sys/class/tty can
	// truncate before reaching it on the stock kernel's long tty list.
	p.section("USB diagnostic serial node", "sys/class/tty/ttyGS0/dev")
	p.section("Framebuffer registry", "proc/fb")
	p.class("Framebuffer sysfs", "sys/class/graphics", "fb", "name", "dev", "bits_per_pixel",
		"virtual_size", "stride", "mode", "blank", "pan", "rotate")
	p.printf("  Color bitfields and visible geometry require a separate explicit framebuffer probe.\n")
	p.section("Input registry", "proc/bus/input/devices")
	p.class("Input event interfaces", "sys/class/input", "event", "dev", "device/name", "device/phys",
		"device/id/bustype", "device/capabilities/ev", "device/capabilities/key", "device/capabilities/abs")
	p.printf("  Capability bitmaps do not establish touch axis ranges or the bound controller's calibration.\n")
	p.class("IIO orientation sensors", "sys/bus/iio/devices", "iio:device", "name",
		"in_accel_x_raw", "in_accel_y_raw", "in_accel_z_raw", "in_accel_scale",
		"in_accel_mount_matrix", "mount_matrix")
	p.printf("  Only one bound sensor with its captured mount matrix can drive landscape auto-rotation.\n")
	p.class("Backlight interfaces", "sys/class/backlight", "", "type", "brightness", "actual_brightness", "max_brightness", "bl_power")
	p.class("LCD LED backlight", "sys/class/leds", "lcd-backlight", "brightness", "max_brightness")
	p.class("Power supplies", "sys/class/power_supply", "", "type", "status", "health", "present", "online", "capacity", "voltage_now", "voltage_ocv", "current_now", "charge_now", "charge_full", "charge_full_design", "energy_now", "energy_full", "charge_type", "temp",
		"device/battery_id_microvolts", "device/battery_id_ohms", "device/battery_therm_millivolts",
		"device/charging_policy", "device/charger_registers", "device/boot_reasons", "device/ps_hold_control")
	p.section("Power-off preparation", poweroffReadyPath)
	p.class("Real-time clocks", "sys/class/rtc", "rtc", "name", "date", "time", "since_epoch", "hctosys", "dev")
	p.class("Network interfaces", "sys/class/net", "", "operstate", "carrier", "mtu")
	p.class("Remote processors", "sys/class/remoteproc", "remoteproc", "name", "firmware", "state")
	p.section("ALSA sound devices", "proc/asound/cards", "proc/asound/pcm")
	p.printf("\nMissing attributes are reported above; they do not imply a driver is absent.\n")
	return p.err
}
