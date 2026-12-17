// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"encoding/json"
	"strings"
	"testing"
	"testing/fstest"
)

func TestPerformanceCounters(t *testing.T) {
	root := fstest.MapFS{
		"proc/meminfo":                  {Data: []byte("MemTotal: 409600 kB\nCached:  512 kB\nDirty: 3 kB\nSwapTotal: 204796 kB\nSwapFree: 0 kB\nOther: 0\n")},
		"proc/stat":                     {Data: []byte("cpu  108 50 14 389 67 14 3 0 0\ncpu0 10 13\nprocs_blocked 2\n")},
		"proc/vmstat":                   {Data: []byte("pgmajfault 300\npswpout 84\noom_kill 1\n")},
		"proc/uptime":                   {Data: []byte("41.30 3.2\n")},
		"sys/devices/system/cpu/online": {Data: []byte("0-1\n")},
	}
	var values map[string]string
	if err := json.Unmarshal([]byte(performanceReport(root)), &values); err != nil {
		t.Fatal(err)
	}
	if values["cpu_ticks"] != "108 50 14 389 67 14 3 0 0" || values["Cached_kB"] != "512" || values["uptime_s"] != "41.30" ||
		values["procs_blocked"] != "2" || values["online"] != "0-1" || values["pgmajfault"] != "300" ||
		values["MemTotal_kB"] != "409600" || values["SwapTotal_kB"] != "204796" || values["SwapFree_kB"] != "0" ||
		values["oom_kill"] != "1" || len(values) != 12 {
		t.Fatal(values)
	}
}

func TestGraphicsCausePersistsOnlyForFailedLaunch(t *testing.T) {
	log := "diamond-windows: running\ndiamond-windows: live-gl-adapter /private/file\n" +
		"diamond-windows: live-video-memory\ndiamond-windows: live-d3d-device\ndiamond-windows: live-graphics\n"
	if got := launcherEvents(log + "diamond-windows: graphics -9\n"); got !=
		"Last Windows event: graphics -9\nLast Aurora event: none\nWindows 3D diagnostic: live-video-memory\nWindows warning before exit: live-graphics\n" {
		t.Fatal(got)
	}
	for _, event := range []string{"closed 0", "running"} {
		if got := launcherEvents(log + "diamond-windows: " + event + "\n"); got != "Last Windows event: "+event+"\nLast Aurora event: none\n" {
			t.Fatal(got)
		}
	}
}

func TestLauncherEventsNeverShowAppOutput(t *testing.T) {
	for _, event := range []string{"prepare-full", "prepare-io", "prepare-pipe", "prepare-memory",
		"running", "live-opengl", "live-graphics", "live-display-mode", "live-address-space", "live-memory", "live-x11",
		"address-space 1", "display 1", "display-mode 1", "desktop 1", "display-driver 1", "x11 1", "opengl 1"} {
		text := "diamond-windows: " + event + "\ndiamond-windows: prepare-io /private/file\ndiamond-windows: live-graphics /private/file\n"
		if got := launcherEvents(text); got != "Last Windows event: "+event+"\nLast Aurora event: none\n" {
			t.Fatal(got)
		}
	}
	text := "a user path\ndiamond-aurora: ready\ndiamond-windows: preparing\n" +
		"diamond-aurora: signature\ndiamond-windows: graphics 1\ndiamond-aurora: signature my account\n" +
		"diamond-windows: private 2\ndiamond-windows: closed 0 /private/example\ndiamond-windows: library 889\n"
	if got := launcherEvents(text); got != "Last Windows event: graphics 1\nLast Aurora event: signature\n" {
		t.Fatal(got)
	}
	if got := launcherEvents("no diagnostic"); got != "Last Windows event: none\nLast Aurora event: none\n" {
		t.Fatal(got)
	}
}

func TestStartupTelemetryOmitsGuestOutput(t *testing.T) {
	log := "diamond-app: startup-ms 8 422\ndiamond-app: startup-ms 50 private\ndiamond-windows: live-exception\n"
	if got := launcherEvents(log); strings.Contains(got, "private") || !strings.Contains(got, "setup=8 window=422\n") || !strings.Contains(got, "live-exception") {
		t.Fatal(got)
	}
}

func TestWindowsGraphicsContextIsSeparateFromTheProbe(t *testing.T) {
	log := "diamond-windows: gpu-sgx\ndiamond-windows: preparing\ndiamond-windows: running\n"
	if !strings.Contains(launcherEvents(log), "Windows graphics: gpu-sgx\n") {
		t.Fatal(launcherEvents(log))
	}
	log += "diamond-windows: live-sgx-context\ndiamond-windows: private/path\n"
	if got := launcherEvents(log); !strings.Contains(got, "Windows graphics: live-sgx-context\n") || strings.Contains(got, "private") {
		t.Fatal(got)
	}
	if strings.Contains(launcherEvents(log+"diamond-windows: preparing\n"), "live-sgx-context") {
		t.Fatal("carried a previous program's renderer into the next launch")
	}
}

func TestLauncherWarningBelongsToOneRun(t *testing.T) {
	log := "diamond-windows: running\ndiamond-windows: live-media\ndiamond-windows: live-graphics /private/file\n" +
		"diamond-windows: crash -11\ndiamond-windows: live-x11\n"
	if got := launcherEvents(log); got != "Last Windows event: crash -11\nLast Aurora event: none\nWindows warning before exit: live-media\n" {
		t.Fatal(got)
	}
	if got := launcherEvents(log + "diamond-windows: preparing\ndiamond-windows: running\ndiamond-windows: crash -11\n"); got != "Last Windows event: crash -11\nLast Aurora event: none\n" {
		t.Fatal(got)
	}
}

func TestPowerReportsCableAndChargeIndependently(t *testing.T) {
	root := fstest.MapFS{
		batteryPath + "status":                           {Data: []byte("Charging\n")},
		batteryPath + "voltage_now":                      {Data: []byte("3267000\n")},
		batteryPath + "capacity":                         {Data: []byte("0\n")},
		batteryPath + "current_now":                      {Data: []byte("7000\n")},
		"sys/class/power_supply/atc260x-usb/online":      {Data: []byte("1\n")},
		"sys/class/power_supply/atc260x-usb/voltage_now": {Data: []byte("4783\n")},
		"sys/class/power_supply/atc260x-wall/online":     {Data: []byte("0\n")},
		"sys/module/atc260x_cap_gauge/initstate":         {Data: []byte("live\n")},
		"sys/class/backlight/act_pwm_backlight/bl_power": {Data: []byte("0\n")},
	}
	r := batteryReport(root)
	if r["usb_online"] != int64(1) || r["bl_power"] != int64(0) || r["current_now"] != int64(7000) || r["capacity_percent"] != int64(0) ||
		r["wall_online"] != int64(0) || r["usb_voltage_now"] != int64(4783) || r["gauge_loaded"] != true {
		t.Fatal(r)
	}
	delete(root, "sys/module/atc260x_cap_gauge/initstate")
	delete(root, "sys/class/power_supply/atc260x-wall/online")
	if r = batteryReport(root); r["gauge_loaded"] != false || r["wall_online"] != nil {
		t.Fatal(r)
	}
}
