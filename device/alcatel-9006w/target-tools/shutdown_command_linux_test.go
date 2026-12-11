// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//go:build linux

package main

import (
	"context"
	"errors"
	"strings"
	"testing"
	"time"
)

func TestShutdownCommandTerminatesDescendantPipeHolders(t *testing.T) {
	start := time.Now()
	_, err := runShutdownCommand(100*time.Millisecond, "/bin/sh", "-c", "sleep 30 & wait")
	if !errors.Is(err, context.DeadlineExceeded) {
		t.Fatalf("expected deadline, got %v", err)
	}
	if time.Since(start) > 4*time.Second {
		t.Fatal("shutdown subprocess group remained alive")
	}
}

func TestShutdownCommandKeepsFailureOutput(t *testing.T) {
	out, err := runShutdownCommand(time.Second, "/bin/sh", "-c", "printf 'busy mount'; exit 1")
	if err == nil || !strings.Contains(string(out), "busy mount") {
		t.Fatalf("lost real failure: %q %v", out, err)
	}
}
