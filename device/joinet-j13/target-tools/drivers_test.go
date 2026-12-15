// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"bytes"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"testing/fstest"
)

func TestDriverBindingAndNodes(t *testing.T) {
	root := fstest.MapFS{
		"sys/bus/i2c/devices/1-0040/name":          {Data: []byte("gslX680\n")},
		"sys/bus/i2c/devices/1-0040/driver/module": {},
		"sys/bus/i2c/devices/1-0040/uevent":        {Data: []byte("DRIVER=gslX680\n")},
		"sys/bus/i2c/devices/2-0042/name":          {Data: []byte("camera_gc0309\n")},
		"sys/class/graphics/fb0/virtual_size":      {Data: []byte("1024,1200")},
		"sys/class/video4linux/video1/name":        {Data: []byte("act_vout")},
		"proc/asound/cards":                        {Data: []byte("--- no soundcards ---\n")},
	}
	got := driverReport(root)
	if b := got["touch"].(binding); !b.Bound || b.Driver != "gslX680" {
		t.Fatal(b)
	}
	if b := got["camera"].(binding); b.Bound || b.Name != "camera_gc0309" {
		t.Fatal(b)
	}
	if got["audio_cards"] != "--- no soundcards ---" {
		t.Fatal(got)
	}
	if got["video4linux"].(map[string]map[string]string)["video1"]["name"] != "act_vout" {
		t.Fatal(got)
	}
}

func TestRadioDashboard(t *testing.T) {
	const base = "sys/class/net/wlan0/"
	root := fstest.MapFS{
		"proc/uptime":          {Data: []byte("129.28 310.22\n")},
		"proc/net/wireless":    {Data: []byte("wlan1: 0000 51. -40. -7\n wlan0: 0000 51. -69. -256\n")},
		base + "device/vendor": {Data: []byte("0x024c")},
		base + "device/device": {Data: []byte("0xb703")},
		base + "wireless/link": {},
		base + "carrier":       {Data: []byte("1")},
	}
	path := filepath.Join(t.TempDir(), "diamond-radio-status")
	check := func(expected string) {
		t.Helper()
		status, err := radioSnapshot(root)
		if err != nil || !strings.Contains(status, expected+"\nupdated_boottime_ms=129280\n") ||
			!strings.Contains(status, "available=0\nregistered=0\n") {
			t.Fatalf("%v %q", err, status)
		}
		if err := publishRadio(path, status); err != nil {
			t.Fatal(err)
		}
		if b, err := os.ReadFile(path); err != nil || string(b) != status {
			t.Fatal(err, string(b))
		}
	}
	check("wifi_connected=1\nwifi_dbm=-69")
	delete(root, base+"wireless/link")
	root["proc/net/wireless"].Data = []byte("wlan0: 0000 51. 187. -256\n")
	check("wifi_connected=1\nwifi_dbm=-69")
	root["proc/net/wireless"].Data = []byte("wlan0: 0000 50. 80. -100\n")
	check("wifi_connected=1\nwifi_dbm=unknown")
	root[base+"carrier"].Data = []byte("0")
	check("wifi_connected=0\nwifi_dbm=unknown")
	if wifiLink(root).Interface != "wlan0" {
		t.Fatal("WEXT station must be discoverable before association")
	}
	root[base+"carrier"].Data = []byte("1")
	root[base+"device/device"].Data = []byte("0x1234")
	check("wifi_connected=0\nwifi_dbm=unknown")
	if wifiLink(root).Interface != "" {
		t.Fatal("station name alone must not identify the J13 radio")
	}
	delete(root, "proc/uptime")
	if _, err := radioSnapshot(root); err == nil {
		t.Fatal("missing uptime")
	}
}

func TestInitramfsOnly(t *testing.T) {
	root := fstest.MapFS{"proc/1/cmdline": {Data: []byte("/init\x00")}}
	if inJ13Initramfs(root) {
		t.Fatal("Android also runs /init")
	}
	root["run/diamond-j13-initramfs"] = &fstest.MapFile{Data: []byte("joinet-j13\n")}
	for cmd, want := range map[string]bool{"/bin/sh\x00/init\x00": true, "/init\x00": true, "/sbin/init": false, "/bin/sh\x00/android/init": false} {
		root["proc/1/cmdline"].Data = []byte(cmd)
		if inJ13Initramfs(root) != want {
			t.Fatal(cmd)
		}
	}
	var buf bytes.Buffer
	if run([]string{"poweroff", "extra"}, &buf, &buf) != 2 || run([]string{"clock-set"}, &buf, &buf) != 2 {
		t.Fatal(buf.String())
	}
}

func TestClockInput(t *testing.T) {
	for _, value := range []string{"2019-12-31T23:59:59Z", "2026-02-29T00:00:00Z", "2096-01-01T00:00:00Z", "2026-06-16"} {
		if _, err := clockTime(value); err == nil {
			t.Fatal(value)
		}
	}
	if v, err := clockTime("2028-02-29T12:34:00-07:00"); err != nil || v.Hour() != 19 {
		t.Fatal(v, err)
	}
}
