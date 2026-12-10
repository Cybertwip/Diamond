//go:build linux

package main

import (
	"bytes"
	"context"
	"errors"
	"strings"
	"testing"
	"time"
)

func TestWifiLinkFailurePreservesDriverReason(t *testing.T) {
	got := wifiLinkFailure(errors.New("exit 2"), []byte("RTNETLINK answers: Cannot assign requested address\n"))
	if !strings.Contains(got, "Cannot assign requested address") || strings.Contains(got, "\n") {
		t.Fatal(got)
	}
	if len(wifiLinkFailure(errors.New("exit 2"), []byte(strings.Repeat("x", 2000)))) > 600 {
		t.Fatal("unbounded error")
	}
	if !strings.Contains(wifiLinkFailure(errors.New("exit 2"), nil), "exit 2") {
		t.Fatal("missing fallback")
	}
}

func TestWifiLinkRequiresKernelUpFlagAndLongEnoughDeadline(t *testing.T) {
	for _, tc := range []struct {
		value string
		up    bool
	}{{"0x1003\n", true}, {"0x1002", false}, {"0x0", false}, {"", false}, {"invalid", false}, {"0x100000000", false}} {
		if wifiLinkIsUp([]byte(tc.value)) != tc.up {
			t.Fatalf("flags %q", tc.value)
		}
	}
	if wifiLinkDeadline <= 10*time.Second || wifiLinkDeadline > time.Minute {
		t.Fatal("invalid deadline")
	}
	if got := wifiLinkFailure(context.DeadlineExceeded, nil); !strings.Contains(got, "completion unknown") {
		t.Fatal(got)
	}
}

func TestRadioKernelTailIsBounded(t *testing.T) {
	input := append(bytes.Repeat([]byte{'a'}, 300*1024), 'z')
	output := radioKernelTail(input)
	if len(output) != 256*1024 || output[len(output)-1] != 'z' {
		t.Fatal("lost bounded tail")
	}
}
