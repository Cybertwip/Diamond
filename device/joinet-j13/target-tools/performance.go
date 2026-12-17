// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"encoding/json"
	"io"
	"io/fs"
	"os"
	"strconv"
	"strings"
)

// Collect on request, outside the frame loop. Counters are cumulative so
// a pair of samples can separate CPU pressure, paging and storage waits.
func performanceReport(root fs.FS) string {
	values := map[string]string{}
	for _, name := range []string{"online", "cpu0/cpufreq/scaling_cur_freq", "cpu0/cpufreq/scaling_governor",
		"cpu0/cpufreq/scaling_max_freq", "autoplug/lock"} {
		if v := attribute(root, "sys/devices/system/cpu/"+name); v != "" {
			values[name] = v
		}
	}
	for _, path := range []string{"proc/meminfo", "proc/vmstat", "proc/stat", "proc/uptime"} {
		for _, line := range strings.Split(attribute(root, path), "\n") {
			fields := strings.Fields(line)
			if len(fields) < 2 {
				continue
			}
			if path == "proc/uptime" {
				values["uptime_s"] = fields[0]
				break
			}
			switch fields[0] {
			case "MemTotal:", "MemFree:", "MemAvailable:", "Cached:", "Dirty:", "Writeback:", "Shmem:", "SwapTotal:", "SwapFree:":
				values[strings.TrimSuffix(fields[0], ":")+"_kB"] = fields[1]
			case "pgmajfault", "pswpin", "pswpout", "allocstall", "oom_kill", "procs_running", "procs_blocked":
				values[fields[0]] = fields[1]
			case "cpu":
				values["cpu_ticks"] = strings.Join(fields[1:], " ")
			}
		}
	}
	data, _ := json.Marshal(values)
	return string(data)
}

// The log also contains private guest output. Report only fixed status codes
// from this boot. Never forward paths, arguments, account names or log text.
func launcherEvents(tail string) string {
	var windows, aurora, warning, graphics, renderer string
	var startup string
	ended := false
	for _, line := range strings.Split(tail, "\n") {
		switch line {
		case "diamond-app: window-timeout 60", "diamond-app: window-timeout 180":
			startup = "Last app startup: first window timed out\n"
		}
		if times, ok := strings.CutPrefix(line, "diamond-app: startup-ms "); ok {
			setup, frame, split := strings.Cut(times, " ")
			a, errA := strconv.ParseUint(setup, 10, 32)
			b, errB := strconv.ParseUint(frame, 10, 32)
			if split && errA == nil && errB == nil {
				startup = "Last app startup (ms): setup=" + strconv.FormatUint(a, 10) + " window=" + strconv.FormatUint(b, 10) + "\n"
			}
		}
		if code, ok := strings.CutPrefix(line, "diamond-aurora: "); ok {
			switch code {
			case "ready", "installed", "repaired", "profile", "seed-missing", "seed-checksum", "signature",
				"signer", "manifest", "version", "storage-full", "storage-io", "install", "memory", "error":
				aurora = code
			}
		}
		if code, ok := strings.CutPrefix(line, "diamond-windows: "); ok {
			switch code {
			case "gpu-sgx", "gpu-egl", "gpu-probe-failed", "live-sgx-context", "live-gpu-unavailable":
				renderer = code
			case "preparing", "prepare-error", "prepare-full", "prepare-io", "prepare-pipe", "prepare-memory", "running":
				if code == "preparing" && strings.HasPrefix(renderer, "live-") {
					renderer = ""
				}
				windows, warning, graphics, ended = code, "", "", false
			case "live-video-memory", "live-gl-context", "live-gl-adapter", "live-shader",
				"live-swapchain", "live-d3d-unavailable", "live-d3d-invalid", "live-d3d-device":
				// The first 3D failure is often followed by a generic
				// device error. Preserve the cause through process exit.
				if !ended && graphics == "" {
					graphics = code
				}
			case "live-opengl", "live-graphics", "live-display-mode", "live-address-space", "live-memory", "live-x11", "live-media", "live-exception", "live-server", "live-library", "live-desktop", "live-display-driver":
				// A Wine helper may continue writing after the child exits.
				if !ended {
					windows, warning = code, code
				}
			default:
				reason, raw, ok := strings.Cut(code, " ")
				if !ok {
					continue
				}
				status, err := strconv.ParseInt(raw, 10, 16)
				if err != nil || status < -127 || status > 255 {
					continue
				}
				switch reason {
				case "closed", "storage-full", "server", "access", "memory", "address-space", "display",
					"desktop", "x11", "display-driver", "display-mode", "opengl", "graphics", "format", "library", "crash", "signal", "exit":
					windows = reason + " " + strconv.FormatInt(status, 10)
					ended = true
				}
			}
		}
	}
	if windows == "" {
		windows = "none"
	}
	if aurora == "" {
		aurora = "none"
	}
	report := "Last Windows event: " + windows + "\nLast Aurora event: " + aurora + "\n"
	if renderer != "" {
		report += "Windows graphics: " + renderer + "\n"
	}
	if graphics != "" && windows != "closed 0" {
		report += "Windows 3D diagnostic: " + graphics + "\n"
	}
	if ended && warning != "" && windows != "closed 0" {
		report += "Windows warning before exit: " + warning + "\n"
	}
	return report + startup
}

func recentLauncherEvents() string {
	f, err := os.Open("/run/diagnostics/apps-runtime.log")
	if err != nil {
		return launcherEvents("")
	}
	defer f.Close()
	st, err := f.Stat()
	if err != nil || !st.Mode().IsRegular() {
		return launcherEvents("")
	}
	const limit = 64 << 10
	start := max(int64(0), st.Size()-limit)
	body, err := io.ReadAll(io.NewSectionReader(f, start, limit))
	if err != nil {
		return launcherEvents("")
	}
	lines := string(body)
	if start > 0 {
		_, lines, _ = strings.Cut(lines, "\n")
	}
	return launcherEvents(lines)
}
