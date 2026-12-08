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

func requireMSM8916(files fs.FS) error {
	var details []string
	for _, name := range []string{"sys/firmware/devicetree/base/compatible", "proc/device-tree/compatible"} {
		data, err := readAttribute(files, name)
		if err != nil {
			details = append(details, fmt.Sprintf("/%s: %v", name, err))
			continue
		}
		for _, compatible := range bytes.Split(data, []byte{0}) {
			if string(compatible) == "qcom,msm8916" {
				return nil
			}
		}
		details = append(details, fmt.Sprintf("/%s identifies %s", name, quoted(data)))
	}
	return fmt.Errorf("reboot-edl refused: no device-tree compatible token qcom,msm8916; %s", strings.Join(details, "; "))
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
		p.printf("  No matching entries in /%s.\n", directory)
	}
	if truncated {
		p.printf("  Listing stopped at %d entries.\n", maxClassEntries)
	}
}

func printStatus(output io.Writer, files fs.FS) error {
	p := statusPrinter{out: output, files: files}
	p.printf("Diamond Alcatel 9006W target status v1 (%s/%s)\n", runtime.GOOS, runtime.GOARCH)
	p.printf("Read-only procfs/sysfs snapshot; device nodes are not opened.\n")
	p.section("Kernel and device tree", "proc/version", "proc/uptime", "proc/cmdline", "proc/meminfo",
		"sys/firmware/devicetree/base/model", "sys/firmware/devicetree/base/compatible",
		"proc/device-tree/model", "proc/device-tree/compatible")
	p.section("Legacy Android USB gadget", "sys/class/android_usb/android0/state",
		"sys/class/android_usb/android0/enable", "sys/class/android_usb/android0/functions",
		"sys/class/android_usb/android0/idVendor", "sys/class/android_usb/android0/idProduct",
		"sys/class/android_usb/android0/f_acm/acm_transports")
	p.class("USB device controllers", "sys/class/udc", "", "state", "current_speed", "maximum_speed")
	p.class("USB serial nodes", "sys/class/tty", "ttyGS", "dev")
	p.section("Framebuffer registry", "proc/fb")
	p.class("Framebuffer sysfs", "sys/class/graphics", "fb", "name", "dev", "bits_per_pixel",
		"virtual_size", "stride", "mode", "blank", "pan", "rotate")
	p.printf("  Color bitfields and visible geometry require a separate explicit framebuffer probe.\n")
	p.section("Input registry", "proc/bus/input/devices")
	p.class("Input event interfaces", "sys/class/input", "event", "dev", "device/name", "device/phys",
		"device/id/bustype", "device/capabilities/ev", "device/capabilities/key", "device/capabilities/abs")
	p.printf("  Capability bitmaps do not establish touch axis ranges or the bound controller's calibration.\n")
	p.class("Backlight interfaces", "sys/class/backlight", "", "type", "brightness", "actual_brightness", "max_brightness", "bl_power")
	p.class("LCD LED backlight", "sys/class/leds", "lcd-backlight", "brightness", "max_brightness")
	p.class("Power supplies", "sys/class/power_supply", "", "type", "status", "present", "online", "capacity", "voltage_now", "temp")
	p.class("Real-time clocks", "sys/class/rtc", "rtc", "name", "date", "time", "since_epoch", "hctosys", "dev")
	p.printf("\nMissing attributes are reported above; they do not imply a driver is absent.\n")
	return p.err
}
