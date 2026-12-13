// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"fmt"
	"io"
	"io/fs"
	"strconv"
)

// Only public runtime summaries. Credentials, modem NV, SMS contents and
// service logs are deliberately outside this status report.
var runtimeStatusPaths = [...]string{
	"run/diagnostics/boot-phase",
	"run/diamond-ui-ready",
	"run/diamond-splash-release",
	"run/diamond-dashboard-handoff",
	"run/diagnostics/dashboard-startup",
	"run/diagnostics/dashboard-heartbeat",
	"run/diagnostics/dashboard-renderer-policy",
	"run/diagnostics/dashboard-last-exit",
	"run/diagnostics/renderer.json",
	"run/diagnostics/gpu-dashboard-startup.json",
	"run/diagnostics/gpu-dashboard-phase",
	"run/diagnostics/modem-health.json",
	"run/diagnostics/wifi-regdb.json",
	"run/diagnostics/services-state.json",
	"run/diamond-data/status.json",
	"run/diamond-audio/status.json",
	"run/diamond-call-active",
	"run/diamond-radio-status",
}

func printRuntimeStatus(output io.Writer, files fs.FS) error {
	if _, err := io.WriteString(output, "\nApplication, network and power service summaries\n"); err != nil {
		return err
	}
	for _, name := range runtimeStatusPaths {
		data, err := readRuntimeSummary(files, name)
		if err != nil {
			if _, e := fmt.Fprintf(output, "  /%s: unavailable (%s)\n", name, strconv.QuoteToASCII(err.Error())); e != nil {
				return e
			}
			continue
		}
		if _, err := fmt.Fprintf(output, "  /%s: %s\n", name, quoted(data)); err != nil {
			return err
		}
	}
	return nil
}

func readRuntimeSummary(files fs.FS, name string) ([]byte, error) {
	allowed := false
	for _, candidate := range runtimeStatusPaths {
		allowed = allowed || name == candidate
	}
	if !allowed {
		return nil, fmt.Errorf("not a public runtime summary")
	}
	f, err := files.Open(name)
	if err != nil {
		return nil, err
	}
	defer f.Close()
	i, err := f.Stat()
	if err != nil || !i.Mode().IsRegular() {
		return nil, fmt.Errorf("summary is not a regular file")
	}
	data, err := io.ReadAll(io.LimitReader(f, 32769))
	if err != nil {
		return nil, err
	}
	if len(data) > 32768 {
		return nil, fmt.Errorf("summary exceeds 32768 bytes")
	}
	return data, nil
}
