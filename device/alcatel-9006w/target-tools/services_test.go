//go:build linux

// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"context"
	"errors"
	"os"
	"path/filepath"
	"testing"
	"time"
)

func TestNVCloneNeverReplacesExistingStateOrFollowsLinks(t *testing.T) {
	d := t.TempDir()
	source := filepath.Join(d, "source")
	target := filepath.Join(d, "private")
	if err := os.WriteFile(source, []byte("original"), 0600); err != nil {
		t.Fatal(err)
	}
	if _, err := copyNV(source, target, 8); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(target, []byte("modified"), 0600); err != nil {
		t.Fatal(err)
	}
	if _, err := copyNV(source, target, 8); err != nil {
		t.Fatal(err)
	}
	data, _ := os.ReadFile(target)
	if string(data) != "modified" {
		t.Fatal("private modem state was overwritten")
	}
	original, _ := os.ReadFile(source)
	if string(original) != "original" {
		t.Fatal("OEM source changed")
	}
	link := filepath.Join(d, "link")
	if err := os.Symlink(source, link); err != nil {
		t.Fatal(err)
	}
	if _, err := copyNV(source, link, 8); err == nil {
		t.Fatal("followed NV destination link")
	}
}

func TestRemoteprocMustConfirmStoppedBeforeRemovingStorage(t *testing.T) {
	for _, tc := range []struct {
		initial, final string
		commandError   bool
		wantSuccess    bool
		wantCommand    bool
	}{
		{"running", "offline", false, true, true},
		{"running", "running", false, false, true},
		{"running", "offline", true, false, true},
		{"crashed", "offline", false, true, true},
		{"offline", "offline", false, true, false},
		{"unknown", "offline", false, false, false},
	} {
		called := false
		read := func() ([]byte, error) {
			if called {
				return []byte(tc.final), nil
			}
			return []byte(tc.initial), nil
		}
		err := confirmRemoteprocStop(read, func() error {
			called = true
			if tc.commandError {
				return errors.New("stop rejected")
			}
			return nil
		})
		if (err == nil) != tc.wantSuccess || called != tc.wantCommand {
			t.Fatalf("%+v: err=%v, called=%v", tc, err, called)
		}
	}
}

func TestModemDiscoveryUsesTheActualMainlinePILCompatible(t *testing.T) {
	for _, data := range []string{"qcom,msm8916-mss-pil\x00", "board-specific-modem\x00qcom,msm8916-mss-pil\x00"} {
		if !isMsm8916ModemCompatible([]byte(data)) {
			t.Fatalf("actual MSM8916 PIL modem not identified: %q", data)
		}
	}
	for _, data := range []string{"", "qcom,msm8916-mss\x00", "qcom,pronto-v2-pil\x00qcom,pronto\x00",
		"qcom,msm8916-mss-pil-extra\x00", "other-qcom,msm8916-mss-pil\x00"} {
		if isMsm8916ModemCompatible([]byte(data)) {
			t.Fatalf("unrelated remote processor identified as MSM8916 modem: %q", data)
		}
	}
	if path := os.Getenv("ALCATEL_TEST_MODEM_COMPATIBLE"); path != "" {
		data, err := os.ReadFile(path)
		if err != nil {
			t.Fatal(err)
		}
		if !isMsm8916ModemCompatible(data) {
			t.Fatalf("actual compiled DT compatible not recognized: %q", data)
		}
	}
}

func TestServiceTerminationMustAwaitEveryOwnedChild(t *testing.T) {
	a, b := make(chan struct{}), make(chan struct{})
	close(a)
	children := []*serviceProcess{{done: a}, {done: b}}
	if waitServices(children, time.Millisecond) {
		t.Fatal("reported stopped while a child still owns its namespace")
	}
	close(b)
	if !waitServices(children, time.Second) {
		t.Fatal("did not recognize all children reaped")
	}
}

func TestWifiWaitHandlesLateRegistrationAndCancellation(t *testing.T) {
	calls := 0
	got := waitWifiInterface(context.Background(), func() string {
		calls++
		if calls == 2 {
			return "wlan0"
		}
		return ""
	}, time.Second)
	if got != "wlan0" {
		t.Fatal("lost delayed wireless registration")
	}
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	if got := waitWifiInterface(ctx, func() string { t.Fatal("inspected after cancellation"); return "wlan0" }, time.Hour); got != "" {
		t.Fatal("ignored startup cancellation")
	}
}

func TestNVCloneTruncatedInputDoesNotPublishPartial(t *testing.T) {
	d := t.TempDir()
	source := filepath.Join(d, "source")
	target := filepath.Join(d, "private")
	if err := os.WriteFile(source, []byte("short"), 0600); err != nil {
		t.Fatal(err)
	}
	if _, err := copyNV(source, target, 8); err == nil {
		t.Fatal("accepted incomplete clone")
	}
	if _, err := os.Stat(target); !os.IsNotExist(err) {
		t.Fatal("published partial NV state")
	}
	if _, err := copyNV(source, target, 17*1024*1024); err == nil {
		t.Fatal("accepted excessive NV size")
	}
}

func TestRemoteFilesystemReadinessRequiresActualRegistration(t *testing.T) {
	for _, input := range []string{"", "Service Version Instance Node Port\n", "14\n", "14 1 0 1 0\n", "not-a-number 14 1 1 7\n", "15 1 0 1 123\n"} {
		if qrtrServiceListed([]byte(input), 14) {
			t.Fatalf("accepted non-registration: %q", input)
		}
	}
	if !qrtrServiceListed([]byte("Service Version Instance Node Port\n14 1 0 1 16384 Remote file system service\n"), 14) {
		t.Fatal("valid actual service registration not detected")
	}
}
