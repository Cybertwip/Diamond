//go:build linux

package main

import (
	"errors"
	"strings"
	"testing"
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
