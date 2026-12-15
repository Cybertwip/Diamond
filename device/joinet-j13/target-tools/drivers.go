// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"fmt"
	"io/fs"
	"strconv"
	"strings"
)

func attribute(root fs.FS, name string) string {
	data, err := fs.ReadFile(root, name)
	if err != nil {
		return ""
	}
	return strings.TrimSpace(string(data))
}

// A declared I2C client does not prove a driver actually attached to it.
type binding struct {
	Path   string
	Name   string
	Driver string
	Bound  bool
}

func deviceBinding(root fs.FS, path string) binding {
	b := binding{Path: "/" + path, Name: attribute(root, path+"/name")}
	for _, line := range strings.Split(attribute(root, path+"/uevent"), "\n") {
		if driver, ok := strings.CutPrefix(line, "DRIVER="); ok {
			b.Driver = driver
		}
	}
	if info, err := fs.Stat(root, path+"/driver"); err == nil && info.IsDir() {
		b.Bound = true
	}
	return b
}

func j13SDIO(root fs.FS, path string) bool {
	// Hardware ID recorded in device.json. Match the device, not a fixed mmc host.
	vendor, err1 := strconv.ParseUint(attribute(root, path+"/vendor"), 0, 16)
	device, err2 := strconv.ParseUint(attribute(root, path+"/device"), 0, 16)
	return err1 == nil && err2 == nil && vendor == 0x024c && device == 0xb703
}

func driverReport(root fs.FS) map[string]any {
	report := map[string]any{
		"battery":     batteryReport(root),
		"audio_cards": attribute(root, "proc/asound/cards"),
		"audio_pcm":   attribute(root, "proc/asound/pcm"),
		"actsnd":      attribute(root, "sys/class/actsnd/actsnd/dev"),
		"audio_route": audioReport(root),
		"usb":         deviceBinding(root, "sys/bus/platform/devices/aotg_udc.0"),
		"wifi":        wifiLink(root),
	}
	for role, addr := range map[string]string{
		"touch": "1-0040", "accelerometer": "2-004c", "camera": "2-0042", "pmic": "0-0065",
	} {
		report[role] = deviceBinding(root, "sys/bus/i2c/devices/"+addr)
	}
	const sdio = "sys/bus/sdio/devices"
	devices, _ := fs.ReadDir(root, sdio)
	var radios []binding
	for _, d := range devices {
		path := sdio + "/" + d.Name()
		if j13SDIO(root, path) {
			radios = append(radios, deviceBinding(root, path))
		}
	}
	report["wifi_sdio"] = radios
	for class, attrs := range map[string][]string{
		"graphics":    {"name", "bits_per_pixel", "stride", "virtual_size"},
		"switch":      {"name", "state"},
		"udc":         {"state"},
		"video4linux": {"name"},
		"backlight":   {"brightness", "max_brightness"},
	} {
		nodes := map[string]map[string]string{}
		dir := "sys/class/" + class
		entries, _ := fs.ReadDir(root, dir)
		for _, e := range entries {
			values := map[string]string{}
			for _, attr := range attrs {
				if v := attribute(root, fmt.Sprintf("%s/%s/%s", dir, e.Name(), attr)); v != "" {
					values[attr] = v
				}
			}
			if len(values) > 0 {
				nodes[e.Name()] = values
			}
		}
		report[class] = nodes
	}
	return report
}
