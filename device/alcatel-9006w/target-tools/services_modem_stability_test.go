//go:build linux

package main

import (
	"context"
	"testing"
	"time"
)

func TestModemWaitRejectsEarlyCrash(t *testing.T) {
	reads := 0
	err := waitStableModem(context.Background(), func() string {
		reads++
		if reads > 1 {
			return "crashed"
		}
		return "running"
	}, 200*time.Millisecond, time.Second)
	if err == nil {
		t.Fatal("accepted transient running state")
	}
}
func TestModemWaitRequiresStableState(t *testing.T) {
	if err := waitStableModem(context.Background(), func() string { return "running" }, 50*time.Millisecond, time.Second); err != nil {
		t.Fatal(err)
	}
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	if err := waitStableModem(ctx, func() string { return "running" }, time.Second, time.Second); err == nil {
		t.Fatal("ignored cancellation")
	}
}
