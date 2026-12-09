// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"powerengine/deployment/internal/qdl"
)

type pixi7LogTestSession struct {
	run func(context.Context, func(string, []byte) error) error
}

func (s pixi7LogTestSession) ReadPixi7Printk(ctx context.Context, save func(string, []byte) error) error {
	return s.run(ctx, save)
}

type pixi7LogTestTransport struct{ closed int }

func (*pixi7LogTestTransport) Read(context.Context, []byte) (int, error) {
	panic("adapter fixture must not issue transport commands")
}
func (*pixi7LogTestTransport) Write(context.Context, []byte) (int, error) {
	panic("adapter fixture must not issue transport commands")
}
func (t *pixi7LogTestTransport) Close() error { t.closed++; return nil }

type pixi7CaptureFixture struct {
	options pixi7LogCaptureOptions
	device  qdl.DeviceInfo
	service pixi7LogServices
	wire    *pixi7LogTestTransport
	opens   int
}

func newPixi7CaptureFixture(t *testing.T, run func(context.Context, func(string, []byte) error) error) *pixi7CaptureFixture {
	t.Helper()
	f := &pixi7CaptureFixture{
		options: pixi7LogCaptureOptions{device: "usb:020:005:0", output: filepath.Join(t.TempDir(), "kernel-log")},
		device: qdl.DeviceInfo{ID: "usb:020:005:0", VendorID: 0x05c6, ProductID: 0x9008, Bus: 20, Address: 5,
			Interface: 0, InEndpoint: 0x81, OutEndpoint: 0x01},
		wire: &pixi7LogTestTransport{},
	}
	f.service = pixi7LogServices{
		programmer: func(string) (string, error) { return "fixed-oem-programmer", nil },
		list:       func(context.Context) ([]qdl.DeviceInfo, error) { return []qdl.DeviceInfo{f.device}, nil },
		open: func(ctx context.Context, device qdl.DeviceInfo) (qdl.Transport, error) {
			f.opens++
			if device != f.device {
				t.Fatal("adapter lost pinned device identity")
			}
			return f.wire, nil
		},
		initialize: func(ctx context.Context, transport qdl.Transport, programmer string, out io.Writer) (pixi7LogSession, error) {
			if transport != f.wire || programmer != "fixed-oem-programmer" {
				t.Fatal("adapter changed the selected transport or programmer")
			}
			return pixi7LogTestSession{run: run}, nil
		},
	}
	return f
}

func pixi7SnapshotFixture(t *testing.T) []struct {
	name string
	size int
} {
	t.Helper()
	// Use the same frozen profile as the reader and decoder, rather than a
	// second independently maintained size list in this adapter fixture.
	var profile struct {
		Fingerprint struct {
			Filename string `json:"filename"`
			Size     int    `json:"size_bytes"`
		} `json:"fingerprint"`
		Ranges []struct {
			Filename string `json:"filename"`
			Size     int    `json:"size_bytes"`
		} `json:"ranges"`
		Repeated []struct {
			Filename string `json:"filename"`
			RepeatOf string `json:"repeat_of"`
		} `json:"repeated_ranges"`
	}
	data, err := os.ReadFile("../../internal/qdl/pixi7_printk_profile.json")
	if err != nil {
		t.Fatal(err)
	}
	if err := json.Unmarshal(data, &profile); err != nil {
		t.Fatal(err)
	}
	files := []struct {
		name string
		size int
	}{{profile.Fingerprint.Filename, profile.Fingerprint.Size}}
	sizes := map[string]int{}
	for _, r := range profile.Ranges {
		files = append(files, struct {
			name string
			size int
		}{r.Filename, r.Size})
		sizes[r.Filename] = r.Size
	}
	for _, r := range profile.Repeated {
		files = append(files, struct {
			name string
			size int
		}{r.Filename, sizes[r.RepeatOf]})
	}
	return files
}

func TestPixi7PrivateCaptureOptionsStayNarrow(t *testing.T) {
	valid := []string{"--device", "usb:020:005:0", "--output", "/new/output"}
	options, err := parsePixi7LogCaptureOptions(valid)
	if err != nil || options.device != valid[1] || options.output != valid[3] {
		t.Fatalf("options=%+v err=%v", options, err)
	}
	for _, args := range [][]string{
		nil, {"--device", "auto", "--output", "/new/output"},
		{"--device", "usb:020:005:1", "--output", "/new/output"},
		{"--device", "usb:999:005:0", "--output", "/new/output"},
		{"--device", "usb:020:000:0", "--output", "/new/output"},
		{"--device=usb:020:005:0", "--output", "/new/output"},
		{"--device", "usb:020:005:0", "--output"},
		append(append([]string(nil), valid...), "--address", "0x80000000"),
		append(append([]string(nil), valid...), "--size", "4"),
		append(append([]string(nil), valid...), "--programmer", "other.mbn"),
		append(append([]string(nil), valid...), "--reboot"),
		append(append([]string(nil), valid...), "--output", "/another"),
	} {
		if _, err := parsePixi7LogCaptureOptions(args); err == nil {
			t.Fatalf("accepted %v", args)
		}
	}
	var help bytes.Buffer
	printBoardHelp(&help)
	if strings.Contains(help.String(), "_capture-pixi7-log") || strings.Contains(help.String(), "address64") {
		t.Fatal("private memory diagnostics leaked into the public flash surface")
	}
}

func TestPixi7PrivateCaptureWritesOnlyFixedExclusiveFiles(t *testing.T) {
	files := pixi7SnapshotFixture(t)
	f := newPixi7CaptureFixture(t, func(ctx context.Context, save func(string, []byte) error) error {
		for _, file := range files {
			if err := save(file.name, bytes.Repeat([]byte{0x5a}, file.size)); err != nil {
				return err
			}
		}
		return nil
	})
	if err := capturePixi7Log(context.Background(), "root", f.options, io.Discard, f.service); err != nil {
		t.Fatal(err)
	}
	entries, err := os.ReadDir(f.options.output)
	if err != nil || len(entries) != len(files) || f.opens != 1 || f.wire.closed != 1 {
		t.Fatalf("entries=%d opens=%d closes=%d err=%v", len(entries), f.opens, f.wire.closed, err)
	}
	total := 0
	for _, file := range files {
		info, err := os.Lstat(filepath.Join(f.options.output, file.name))
		if err != nil || !info.Mode().IsRegular() || info.Size() != int64(file.size) || info.Mode().Perm()&0077 != 0 {
			t.Fatalf("unsafe or wrong output %s: %v %v", file.name, info, err)
		}
		total += int(info.Size())
	}
	if total != 541276 {
		t.Fatalf("wrong bounded total %d", total)
	}
	// A second attempt must not reopen USB or replace any previous byte.
	if err := capturePixi7Log(context.Background(), "root", f.options, io.Discard, f.service); err == nil || f.opens != 1 {
		t.Fatal("reused an existing output directory")
	}
}

func TestPixi7PrivateCaptureRetainsCompletedFilesOnFailure(t *testing.T) {
	failure := errors.New("control mismatch")
	f := newPixi7CaptureFixture(t, func(ctx context.Context, save func(string, []byte) error) error {
		if err := save("fingerprint.bin", make([]byte, 492)); err != nil {
			return err
		}
		return failure
	})
	err := capturePixi7Log(context.Background(), "root", f.options, io.Discard, f.service)
	if !errors.Is(err, failure) || f.wire.closed != 1 {
		t.Fatalf("err=%v closes=%d", err, f.wire.closed)
	}
	entries, err := os.ReadDir(f.options.output)
	if err != nil || len(entries) != 1 || entries[0].Name() != "fingerprint.bin" {
		t.Fatalf("partial evidence not preserved cleanly: %v %v", entries, err)
	}
}

func TestPixi7PrivateCaptureRejectsUnexpectedOutputsAndIncompleteSuccess(t *testing.T) {
	for _, scenario := range []string{"traversal", "unknown", "wrong-size", "duplicate", "incomplete"} {
		t.Run(scenario, func(t *testing.T) {
			f := newPixi7CaptureFixture(t, func(ctx context.Context, save func(string, []byte) error) error {
				switch scenario {
				case "traversal":
					return save("../outside", make([]byte, 4))
				case "unknown":
					return save("profile.json", make([]byte, 4))
				case "wrong-size":
					return save("fingerprint.bin", make([]byte, 493))
				case "duplicate":
					if err := save("fingerprint.bin", make([]byte, 492)); err != nil {
						return err
					}
					return save("fingerprint.bin", make([]byte, 492))
				default:
					return nil
				}
			})
			if err := capturePixi7Log(context.Background(), "root", f.options, io.Discard, f.service); err == nil {
				t.Fatal("accepted unexpected output")
			}
			if f.wire.closed != 1 {
				t.Fatal("did not close diagnostic transport")
			}
		})
	}
}

func TestPixi7PrivateCaptureRejectsWrongAmbiguousOrChangedDevice(t *testing.T) {
	for _, scenario := range []string{"wrong-product", "wrong-vendor", "wrong-interface", "wrong-endpoint", "ambiguous", "missing", "access", "changed"} {
		t.Run(scenario, func(t *testing.T) {
			f := newPixi7CaptureFixture(t, func(context.Context, func(string, []byte) error) error {
				t.Fatal("bad identity reached diagnostic read")
				return nil
			})
			switch scenario {
			case "wrong-product":
				f.device.ProductID = 0x900e
			case "wrong-vendor":
				f.device.VendorID = 0x0e8d
			case "wrong-interface":
				f.device.Interface = 1
			case "wrong-endpoint":
				f.device.InEndpoint = 0x82
			case "ambiguous":
				f.service.list = func(context.Context) ([]qdl.DeviceInfo, error) { return []qdl.DeviceInfo{f.device, f.device}, nil }
			case "missing":
				f.service.list = func(context.Context) ([]qdl.DeviceInfo, error) { return nil, nil }
			case "access":
				f.device.AccessError = "denied"
			case "changed":
				f.service.open = func(context.Context, qdl.DeviceInfo) (qdl.Transport, error) { return nil, qdl.ErrDeviceChanged }
			}
			if err := capturePixi7Log(context.Background(), "root", f.options, io.Discard, f.service); err == nil {
				t.Fatal("accepted unpinned device")
			}
			if f.opens != 0 {
				t.Fatal("bad identity opened transport")
			}
		})
	}
}

func TestPixi7PrivateCaptureRejectsCanceledContextAndExistingSymlink(t *testing.T) {
	f := newPixi7CaptureFixture(t, func(context.Context, func(string, []byte) error) error {
		t.Fatal("invalid output reached diagnostic read")
		return nil
	})
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	if err := capturePixi7Log(ctx, "root", f.options, io.Discard, f.service); !errors.Is(err, context.Canceled) {
		t.Fatalf("cancellation lost: %v", err)
	}
	if _, err := os.Lstat(f.options.output); !errors.Is(err, os.ErrNotExist) {
		t.Fatal("canceled capture created output")
	}
	target := t.TempDir()
	if err := os.Symlink(target, f.options.output); err != nil {
		t.Fatal(err)
	}
	if err := capturePixi7Log(context.Background(), "root", f.options, io.Discard, f.service); err == nil || f.opens != 0 {
		t.Fatal("accepted existing output symlink")
	}
	if entries, err := os.ReadDir(target); err != nil || len(entries) != 0 {
		t.Fatal("changed symlink target")
	}
}
