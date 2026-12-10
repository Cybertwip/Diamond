// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//go:build linux

package main

import (
	"context"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"testing"
)

func TestWifiLinkRetryOnlyAfterConfirmedKernelTimeout(t *testing.T) {
	exit := exec.Command("sh", "-c", "exit 2").Run()
	rejected := []byte("RTNETLINK answers: Timer expired\n")
	for _, tc := range []struct {
		name                  string
		firstErr              error
		firstOutput           []byte
		safeFirst, safeSecond bool
		waitErr               error
		attempts              int
		succeeds              bool
	}{
		{"success", nil, nil, false, false, nil, 1, true},
		{"kernel-etime", exit, rejected, true, true, nil, 2, true},
		{"uncertain-timeout", fmt.Errorf("command: %w", context.DeadlineExceeded), rejected, true, true, nil, 1, false},
		{"cancelled", context.Canceled, rejected, true, true, nil, 1, false},
		{"different-error", exit, []byte("RTNETLINK answers: Operation not permitted"), true, true, nil, 1, false},
		{"unconfirmed-down", exit, rejected, false, true, nil, 1, false},
		{"state-changed", exit, rejected, true, false, nil, 1, false},
		{"wait-cancelled", exit, rejected, true, true, context.Canceled, 1, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			attempts, checks := 0, 0
			_, err := wifiLinkBringup(context.Background(), func() ([]byte, error) {
				attempts++
				if attempts == 1 {
					return tc.firstOutput, tc.firstErr
				}
				return nil, nil
			}, func() bool {
				checks++
				if checks == 1 {
					return tc.safeFirst
				}
				return tc.safeSecond
			}, func(context.Context) error { return tc.waitErr })
			if attempts != tc.attempts || (err == nil) != tc.succeeds {
				t.Fatalf("attempts=%d err=%v", attempts, err)
			}
		})
	}
	attempts := 0
	_, err := wifiLinkBringup(context.Background(), func() ([]byte, error) { attempts++; return rejected, exit }, func() bool { return true }, func(context.Context) error { return nil })
	if attempts != 2 || err == nil {
		t.Fatalf("retry was not bounded: %d %v", attempts, err)
	}
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	_, err = wifiLinkBringup(ctx, func() ([]byte, error) { t.Fatal("started after cancellation"); return nil, nil }, func() bool { return true }, func(context.Context) error { return nil })
	if !errors.Is(err, context.Canceled) {
		t.Fatal(err)
	}
}

func TestWifiRetryStateChecksIdentityAndProcessor(t *testing.T) {
	for _, tc := range []struct {
		name, index, flags, state string
		duplicate, expected       bool
	}{
		{"valid", "5", "0x1002", "running", false, true},
		{"replacement", "6", "0x1002", "running", false, false},
		{"up", "5", "0x1003", "running", false, false},
		{"bad-flags", "5", "unknown", "running", false, false},
		{"crashed", "5", "0x1002", "crashed", false, false},
		{"ambiguous", "5", "0x1002", "running", true, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			root := t.TempDir()
			netRoot := filepath.Join(root, "net")
			remoteRoot := filepath.Join(root, "remoteproc")
			write := func(p, value string) {
				if err := os.MkdirAll(filepath.Dir(p), 0700); err != nil {
					t.Fatal(err)
				}
				if err := os.WriteFile(p, []byte(value), 0600); err != nil {
					t.Fatal(err)
				}
			}
			write(filepath.Join(netRoot, "wlan0", "ifindex"), tc.index)
			write(filepath.Join(netRoot, "wlan0", "flags"), tc.flags)
			write(filepath.Join(remoteRoot, "remoteproc0", "device", "of_node", "compatible"), "qcom,msm8916-mss-pil\x00")
			write(filepath.Join(remoteRoot, "remoteproc1", "device", "of_node", "compatible"), "qcom,pronto-v2-pil\x00")
			write(filepath.Join(remoteRoot, "remoteproc1", "state"), tc.state)
			if tc.duplicate {
				write(filepath.Join(remoteRoot, "remoteproc2", "device", "of_node", "compatible"), "qcom,pronto-v2-pil\x00")
				write(filepath.Join(remoteRoot, "remoteproc2", "state"), "running")
			}
			if got := wifiRetryState(netRoot, remoteRoot, "wlan0", []byte("5\n")); got != tc.expected {
				t.Fatalf("got %v want %v", got, tc.expected)
			}
		})
	}
}
