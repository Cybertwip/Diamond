// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"bytes"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"testing/fstest"
	"time"
)

func TestClockRestoresMeasuredRtcElapsedTime(t *testing.T) {
	epoch := time.Date(2026, 12, 10, 21, 0, 0, 0, time.UTC).Unix()
	// Construct the record exactly as the production writer does, not a time format.
	path := filepath.Join(t.TempDir(), "clock-anchor")
	if err := saveClockAnchor(path, clockAnchor{1937392, epoch}); err != nil {
		t.Fatal(err)
	}
	a, err := readClockAnchor(path)
	if err != nil {
		t.Fatal(err)
	}
	for _, elapsed := range []int64{0, 1, 3600, 86400, 86400 * 365} {
		got, err := a.restore(1937392 + elapsed)
		if err != nil || got != epoch+elapsed {
			t.Fatalf("elapsed %d: %d %v", elapsed, got, err)
		}
	}
	if _, err := a.restore(1937391); err == nil {
		t.Fatal("reset RTC restored")
	}
	if _, err := a.restore(clockRawMax + 1); err == nil {
		t.Fatal("out of range counter restored")
	}
}

func TestClockRejectsInvalidDatesAndAnchor(t *testing.T) {
	for _, input := range []string{"1970-01-23T10:09:52Z", "2026-02-30T10:00:00Z", "2026-12-10T10:00:00", "2096-01-01T00:00:00Z", "2026-12-10T25:00:00Z", "x"} {
		t.Run(input, func(t *testing.T) {
			if _, err := parseClockInput(input); err == nil {
				t.Fatal("invalid accepted")
			}
		})
	}
	a, err := parseClockInput("2026-12-10T21:00:00-07:00")
	b, err2 := parseClockInput("2026-12-11T04:00:00Z")
	if err != nil || err2 != nil || a != b {
		t.Fatal("UTC conversion failed", a, b, err, err2)
	}
	for _, input := range []string{"v2 1937392 1800000000", "v1 -1 1800000000", "v1 1937392 1", "v1 4294967296 1800000000", "v1 1 1800000000 extra"} {
		if _, err := parseClockAnchor([]byte(input)); err == nil {
			t.Fatal("invalid anchor accepted", input)
		}
	}
}

func TestClockAnchorPrivateAndNoSymlinkReplacement(t *testing.T) {
	dir := t.TempDir()
	path := filepath.Join(dir, "clock-anchor")
	outside := filepath.Join(dir, "untouched")
	if err := os.WriteFile(outside, []byte("preserved"), 0600); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink(outside, path); err != nil {
		t.Fatal(err)
	}
	if _, err := readClockAnchor(path); err == nil {
		t.Fatal("read through symlink")
	}
	if err := saveClockAnchor(path, clockAnchor{10, 1800000000}); err == nil {
		t.Fatal("replaced symlink")
	}
	data, _ := os.ReadFile(outside)
	if string(data) != "preserved" {
		t.Fatal("modified other file")
	}
	if err := os.Remove(path); err != nil {
		t.Fatal(err)
	}
	if err := saveClockAnchor(path, clockAnchor{10, 1800000000}); err != nil {
		t.Fatal(err)
	}
	info, err := os.Stat(path)
	if err != nil || info.Mode().Perm() != 0600 {
		t.Fatal("unsafe permissions", err)
	}
}

func TestClockCommandRejectsUnsupportedUnprivilegedAndOtherBoard(t *testing.T) {
	for _, tc := range []struct {
		supported        bool
		uid              int
		compatible, want string
	}{
		{false, 0, "alcatel,9006w\x00qcom,msm8916\x00", "ARM32"},
		{true, 1, "alcatel,9006w\x00qcom,msm8916\x00", "root"},
		{true, 0, "qcom,msm8916\x00", "9006W"},
	} {
		err := run([]string{"clock-set", "2026-12-10T21:00:00Z"}, &bytes.Buffer{}, dependencies{files: fstest.MapFS{"sys/firmware/devicetree/base/compatible": {Data: []byte(tc.compatible)}}, identity: func() (int, int) { return tc.uid, tc.uid }, rebootSupported: tc.supported})
		if err == nil || !strings.Contains(err.Error(), tc.want) {
			t.Fatal("unexpected result", err)
		}
	}
}

func TestClockLiveStatus(t *testing.T) {
	a := clockAnchor{1939722, 1796965789}
	if got := clockLiveStatus(a.UTC+4, a.Raw+4, &a); !strings.Contains(got, "anchor agrees") {
		t.Fatal(got)
	}
	for _, raw := range []int64{-1, a.Raw - 1, a.Raw + 100} {
		if got := clockLiveStatus(a.UTC+4, raw, &a); !strings.Contains(got, "not confirmed") {
			t.Fatal(got)
		}
	}
	if got := clockLiveStatus(1939722, a.Raw, &a); !strings.Contains(got, "not established") {
		t.Fatal(got)
	}
	if got := clockLiveStatus(a.UTC, -1, nil); !strings.Contains(got, "not confirmed") {
		t.Fatal(got)
	}
}
