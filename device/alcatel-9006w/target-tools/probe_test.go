// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later

package main

import (
	"bytes"
	"errors"
	"fmt"
	"io/fs"
	"strings"
	"testing"
	"testing/fstest"
)

func TestReadAttributeIsBoundedAndRejectsNonProbePaths(t *testing.T) {
	for _, name := range []string{"dev/mmcblk0", "dev/fb0", "proc/../dev/mem", "/proc/version", "sys"} {
		files := &observedFS{FS: fstest.MapFS{}}
		if _, err := readAttribute(files, name); err == nil || len(files.opened) != 0 {
			t.Errorf("invalid path was opened: %s (%v)", name, err)
		}
	}
	for _, size := range []int{maxAttributeBytes, maxAttributeBytes + 1} {
		files := fstest.MapFS{"proc/version": {Data: bytes.Repeat([]byte{'x'}, size)}}
		data, err := readAttribute(files, "proc/version")
		if size == maxAttributeBytes && (err != nil || len(data) != size) {
			t.Fatalf("valid boundary rejected: bytes=%d err=%v", len(data), err)
		}
		if size > maxAttributeBytes && (err == nil || !strings.Contains(err.Error(), "exceeds")) {
			t.Fatalf("oversized attribute accepted: %v", err)
		}
	}
	if _, err := readAttribute(fstest.MapFS{"sys/test": {Mode: fs.ModeDir | 0o755}}, "sys/test"); err == nil {
		t.Fatal("directory accepted as a status attribute")
	}
}

func TestReportQuotesControlSequencesAndSeparatesDeviceTreeStrings(t *testing.T) {
	got := quoted([]byte("qcom,msm8916\x00qcom,mtp\x00"))
	if got != `"qcom,msm8916 | qcom,mtp"` {
		t.Fatal(got)
	}
	got = quoted([]byte("name\x1b[2J\nsecond\r"))
	if strings.ContainsAny(got, "\x1b\r\n") || !strings.Contains(got, `\x1b`) || !strings.Contains(got, `\n`) {
		t.Fatalf("unsafe terminal text: %q", got)
	}
}

func TestClassDiscoveryStopsAtEntryLimit(t *testing.T) {
	files := fstest.MapFS{}
	for n := 0; n < maxClassEntries+5; n++ {
		files[fmt.Sprintf("sys/class/input/event%03d/dev", n)] = &fstest.MapFile{Data: []byte("13:64")}
	}
	observed := &observedFS{FS: files}
	var output bytes.Buffer
	p := statusPrinter{out: &output, files: observed}
	p.class("Input", "sys/class/input", "event", "dev")
	if p.err != nil || !strings.Contains(output.String(), "Listing stopped at 64 entries") {
		t.Fatalf("unbounded/misreported listing: %v %s", p.err, output.String())
	}
	if len(observed.opened) != maxClassEntries+1 {
		t.Fatalf("expected one directory and %d attributes, got %d opens", maxClassEntries, len(observed.opened))
	}
}

type failingWriter struct{ err error }

func (w failingWriter) Write([]byte) (int, error) { return 0, w.err }

func TestOutputFailureStopsStatusAndPreventsReboot(t *testing.T) {
	failure := errors.New("output disconnected")
	files := &observedFS{FS: fstest.MapFS{}}
	if err := run([]string{"status"}, failingWriter{failure}, dependencies{files: files}); !errors.Is(err, failure) || len(files.opened) != 0 {
		t.Fatalf("status continued after output failure: %v %v", err, files.opened)
	}
	files.FS = fstest.MapFS{"proc/device-tree/compatible": {Data: []byte("qcom,msm8916\x00")}}
	err := run([]string{"reboot-edl"}, failingWriter{failure}, dependencies{
		files: files, rebootSupported: true, identity: func() (int, int) { return 0, 0 },
		reboot: func() error { t.Fatal("reboot requested after output failure"); return nil },
	})
	if !errors.Is(err, failure) {
		t.Fatal(err)
	}
}
