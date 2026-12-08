// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later

package main

import (
	"bytes"
	"errors"
	"io/fs"
	"strings"
	"testing"
	"testing/fstest"
)

func TestUnknownKernelWithoutReadyHandlerNeverReboots(t *testing.T) {
	for _, release := range []string{"6.12.121-diamond", "3.10.49", "3.10.49-gae251e7-modified", "", "3.18.140"} {
		for _, command := range []string{"edl", "reboot-edl"} {
			t.Run(command+"/"+release, func(t *testing.T) {
				files := fstest.MapFS{
					"proc/device-tree/compatible": {Data: []byte("alcatel,9006w\x00qcom,msm8916\x00")},
				}
				if release != "" {
					files[kernelReleasePath] = &fstest.MapFile{Data: []byte(release + "\n")}
				}
				var output bytes.Buffer
				err := run([]string{command}, &output, dependencies{
					files: files, rebootSupported: true, identity: func() (int, int) { return 0, 0 },
					reboot: func() error { t.Fatal("restart called without a verified handler"); return nil },
				})
				if err == nil || !strings.Contains(err.Error(), "edl refused:") || output.Len() != 0 {
					t.Fatalf("wrong handler refusal: %v output=%q", err, output.String())
				}
			})
		}
	}
}

func TestMainlineReadyHandlerPermitsOneExplicitRequest(t *testing.T) {
	for _, command := range []string{"edl", "reboot-edl"} {
		t.Run(command, func(t *testing.T) {
			files := fstest.MapFS{
				"proc/device-tree/compatible": {Data: []byte("alcatel,9006w\x00qcom,msm8916\x00")},
				kernelReleasePath:             {Data: []byte("6.12.121-diamond\n")},
				edlReadyPath:                  {Data: []byte(edlReadyABI + "\n")},
			}
			var output bytes.Buffer
			called := 0
			failure := errors.New("injected syscall error")
			err := run([]string{command}, &output, dependencies{
				files: files, rebootSupported: true, identity: func() (int, int) { return 0, 0 },
				reboot: func() error { called++; return failure },
			})
			if called != 1 || !errors.Is(err, failure) {
				t.Fatalf("calls=%d error=%v", called, err)
			}
			for _, text := range []string{edlReadyABI, "hardware roundtrip not established", "requesting"} {
				if !strings.Contains(output.String(), text) {
					t.Fatalf("missing %q in %s", text, output.String())
				}
			}
		})
	}
}

func TestConflictingOrMalformedReadyMarkerNeverFallsBackToStock(t *testing.T) {
	for _, marker := range []string{"", "0\n", "1\n", edlReadyABI + "-unregistered\n", edlReadyABI + "\x00", strings.Repeat("x", maxAttributeBytes+1)} {
		files := fstest.MapFS{
			edlReadyPath:      {Data: []byte(marker)},
			kernelReleasePath: {Data: []byte(stockEDLRelease + "\n")},
		}
		if evidence, err := identifyEDLHandler(files); err == nil || evidence != "" {
			t.Fatalf("unverified marker accepted: %q, %v", evidence, err)
		}
	}
}

type readyErrorFS struct {
	fs.FS
	err error
}

func (f readyErrorFS) Open(name string) (fs.File, error) {
	if name == edlReadyPath {
		return nil, &fs.PathError{Op: "open", Path: name, Err: f.err}
	}
	return f.FS.Open(name)
}

func TestUnreadableReadyMarkerDoesNotFallBackToStock(t *testing.T) {
	files := readyErrorFS{
		FS:  fstest.MapFS{kernelReleasePath: {Data: []byte(stockEDLRelease + "\n")}},
		err: fs.ErrPermission,
	}
	if _, err := identifyEDLHandler(files); err == nil || !errors.Is(err, fs.ErrPermission) {
		t.Fatalf("unexpected unreadable marker result: %v", err)
	}
}

func TestReadyHandlerDoesNotOverrideWrongLiveSoCIdentity(t *testing.T) {
	files := fstest.MapFS{
		"proc/device-tree/compatible": {Data: []byte("mediatek,mt6592\x00")},
		edlReadyPath:                  {Data: []byte(edlReadyABI + "\n")},
	}
	err := run([]string{"edl"}, &bytes.Buffer{}, dependencies{
		files: files, rebootSupported: true, identity: func() (int, int) { return 0, 0 },
		reboot: func() error { t.Fatal("readiness bypassed SoC identity"); return nil },
	})
	if err == nil || !strings.Contains(err.Error(), "conflicting device-tree identity") {
		t.Fatalf("unexpected result: %v", err)
	}
}

func TestStatusReportsHandlerAvailabilityWithoutCallingRestart(t *testing.T) {
	for _, ready := range []bool{false, true} {
		files := fstest.MapFS{kernelReleasePath: {Data: []byte("6.12.121-diamond\n")}}
		if ready {
			files[edlReadyPath] = &fstest.MapFile{Data: []byte(edlReadyABI + "\n")}
		}
		var output bytes.Buffer
		if err := run([]string{"status"}, &output, dependencies{files: files}); err != nil {
			t.Fatal(err)
		}
		expected := "has no registered Diamond EDL handler"
		if ready {
			expected = "registered kernel handler; hardware roundtrip not established"
		}
		if !strings.Contains(output.String(), expected) {
			t.Fatalf("status missing %q: %s", expected, output.String())
		}
	}
}
