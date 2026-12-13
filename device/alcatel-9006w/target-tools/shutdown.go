// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"context"
	"fmt"
	"os"
	"os/exec"
	"strings"
	"time"
)

// The outer helper must outlive the service socket's graceful-stop budget.
const shutdownRequestTimeout = 90 * time.Second

// This path is reached only after the target/root/SoC checks in run(). The
// marker prevents supervisors from respawning services during shutdown. Its
// exclusive creation also prevents two power-menu activations racing.
func shutdownTarget(action string) error {
	if action != "poweroff" && action != "reboot" {
		return fmt.Errorf("invalid shutdown action")
	}
	return quiescedTargetAction(action, func() error { return systemShutdown(action) })
}

func quiescedEDL() error {
	return quiescedTargetAction("edl", rebootEDL)
}

func powerTransitionStage(action, stage string) {
	line := fmt.Sprintf("diamond-power: %s: %s\n", action, stage)
	// The file is a fresh RAM-only snapshot, not a persistent archive.
	_ = os.WriteFile("/run/diagnostics/power-transition", []byte(line), 0600)
	// Keep a bounded RAM-only history so the last outer stage does not hide
	// the actual service or storage failure. The existing snapshot remains.
	if f, err := os.OpenFile("/run/diagnostics/power-transition.log", os.O_WRONLY|os.O_CREATE|os.O_APPEND, 0600); err == nil {
		if info, err := f.Stat(); err == nil && info.Size() < 64*1024 {
			up, _ := os.ReadFile("/proc/uptime")
			_, _ = fmt.Fprintf(f, "%s %s", strings.TrimSpace(string(up)), line)
		}
		_ = f.Close()
	}
	if f, err := os.OpenFile("/dev/kmsg", os.O_WRONLY, 0); err == nil {
		_, _ = f.WriteString("<5>" + line)
		_ = f.Close()
	}
}

func quiescedTargetAction(action string, request func() error) error {
	if !targetCanReboot {
		return fmt.Errorf("shutdown requires an ARM32 Linux target build")
	}
	f, err := os.OpenFile("/run/diamond-shutdown", os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0600)
	if err != nil {
		return fmt.Errorf("create shutdown marker (another shutdown may be in progress): %w", err)
	}
	defer os.Remove("/run/diamond-shutdown") // successful power-off never returns
	if _, err := f.WriteString(action + "\n"); err != nil {
		f.Close()
		return err
	}
	f.Close()
	powerTransitionStage(action, "stopping-services")
	if _, err := os.Stat("/sbin/diamond-services"); err == nil {
		ctx, cancel := context.WithTimeout(context.Background(), shutdownRequestTimeout)
		defer cancel()
		cmd := exec.CommandContext(ctx, "/bin/sh", "/sbin/diamond-services", "stop")
		cmd.Env = []string{"PATH=/bin:/sbin:/usr/bin:/usr/sbin"}
		cmd.WaitDelay = 2 * time.Second
		output, err := cmd.CombinedOutput()
		if err != nil {
			powerTransitionStage(action, "service-stop-failed; inspect service stage history")
			return fmt.Errorf("service shutdown did not complete; %s was not requested: %w: %s", action, err, strings.TrimSpace(string(output)))
		}
	}
	powerTransitionStage(action, "services-stopped-entering-kernel")
	err = request()
	powerTransitionStage(action, "kernel-request-returned")
	return err
}
