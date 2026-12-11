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
	"time"
)

func TestWifiLinkSingleAttempt(t *testing.T) {
	exit := exec.Command("sh", "-c", "exit 2").Run()
	for _, tc := range []struct {
		name   string
		err    error
		output []byte
	}{
		{"success", nil, nil},
		{"kernel-etime", exit, []byte("RTNETLINK answers: Timer expired\n")},
		{"uncertain-timeout", fmt.Errorf("command: %w", context.DeadlineExceeded), nil},
		{"cancelled", context.Canceled, nil},
	} {
		t.Run(tc.name, func(t *testing.T) {
			attempts := 0
			out, err := wifiLinkBringup(context.Background(), func() ([]byte, error) { attempts++; return tc.output, tc.err })
			if attempts != 1 || err != tc.err || string(out) != string(tc.output) {
				t.Fatalf("attempts=%d err=%v", attempts, err)
			}
		})
	}
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	_, err := wifiLinkBringup(ctx, func() ([]byte, error) { t.Fatal("started after cancellation"); return nil, nil })
	if !errors.Is(err, context.Canceled) {
		t.Fatal(err)
	}
}

func TestWifiHandshakeClassification(t *testing.T) {
	for _, tc := range []struct{ log, want string }{
		{"wcn36xx: ERROR Timeout! No SMD response to req 55 in 10000ms\nwcn36xx: ERROR Failed to push NV to chip", "WLAN HAL NV transfer timed out (request 55); firmware acknowledgement absent"},
		{"qcom_wcnss_ctrl: timeout waiting for nv upload ack", "WCNSS control NV acknowledgement timed out"},
		{"qcom_wcnss_ctrl: expected cold boot completion", "WCNSS control cold-boot completion not received"},
		{"wcn36xx: ERROR Timeout! No SMD response to req 55", ""},
		{"arbitrary kernel message including identifiers", ""},
	} {
		if got := wifiLinkKernelDiagnosis([]byte(tc.log)); got != tc.want {
			t.Errorf("got %q want %q", got, tc.want)
		}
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

func TestWifiStartupSettle(t *testing.T) {
	if wifiStartupSettle != 8*time.Second {
		t.Fatal("unexpected production settling interval")
	}
	t.Run("stable", func(t *testing.T) {
		start := time.Now()
		calls := 0
		err := waitWifiStartupSettle(context.Background(), 15*time.Millisecond, 2*time.Millisecond, func() bool {
			calls++
			return true
		})
		if err != nil || time.Since(start) < 15*time.Millisecond || calls < 2 {
			t.Fatalf("err=%v calls=%d elapsed=%v", err, calls, time.Since(start))
		}
	})
	t.Run("invalid initially", func(t *testing.T) {
		if err := waitWifiStartupSettle(context.Background(), time.Second, time.Millisecond, func() bool { return false }); err == nil {
			t.Fatal("unstable device accepted")
		}
	})
	t.Run("identity changes", func(t *testing.T) {
		calls := 0
		if err := waitWifiStartupSettle(context.Background(), 15*time.Millisecond, time.Millisecond, func() bool { calls++; return calls == 1 }); err == nil {
			t.Fatal("changed device accepted")
		}
	})
	t.Run("cancelled", func(t *testing.T) {
		ctx, cancel := context.WithCancel(context.Background())
		cancel()
		if err := waitWifiStartupSettle(ctx, time.Second, time.Millisecond, func() bool { t.Fatal("checked after cancellation"); return true }); !errors.Is(err, context.Canceled) {
			t.Fatal(err)
		}
	})
	t.Run("cancel during settling", func(t *testing.T) {
		ctx, cancel := context.WithCancel(context.Background())
		defer cancel()
		if err := waitWifiStartupSettle(ctx, time.Second, time.Millisecond, func() bool { cancel(); return true }); !errors.Is(err, context.Canceled) {
			t.Fatal(err)
		}
	})
}
