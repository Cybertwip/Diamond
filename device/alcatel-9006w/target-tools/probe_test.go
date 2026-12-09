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

func TestLegacyIdentityRequiresExactCorroboratingValues(t *testing.T) {
	const hardware = "Hardware\t: Qualcomm Technologies, Inc MSM8916\n"
	for _, tc := range []struct {
		name   string
		values map[string]string
		ok     bool
	}{
		{"native", map[string]string{"sys/devices/soc0/soc_id": "206\n", "proc/cpuinfo": hardware}, true},
		{"bus-alias", map[string]string{"sys/bus/soc/devices/soc0/soc_id": "206\n", "proc/cpuinfo": hardware}, true},
		{"both-agree", map[string]string{"sys/devices/soc0/soc_id": "206\n", "sys/bus/soc/devices/soc0/soc_id": "206\n", "proc/cpuinfo": hardware}, true},
		{"cpu-only", map[string]string{"proc/cpuinfo": hardware}, false},
		{"soc-only", map[string]string{"sys/devices/soc0/soc_id": "206\n"}, false},
		{"variant", map[string]string{"sys/devices/soc0/soc_id": "247\n", "proc/cpuinfo": hardware}, false},
		{"number-substring", map[string]string{"sys/devices/soc0/soc_id": "2060\n", "proc/cpuinfo": hardware}, false},
		{"signed-number", map[string]string{"sys/devices/soc0/soc_id": "+206\n", "proc/cpuinfo": hardware}, false},
		{"hex-number", map[string]string{"sys/devices/soc0/soc_id": "0xce\n", "proc/cpuinfo": hardware}, false},
		{"conflicting-soc-alias", map[string]string{"sys/devices/soc0/soc_id": "206\n", "sys/bus/soc/devices/soc0/soc_id": "247\n", "proc/cpuinfo": hardware}, false},
		{"generic-cpu", map[string]string{"sys/devices/soc0/soc_id": "206\n", "proc/cpuinfo": "Hardware: Qualcomm Snapdragon\n"}, false},
		{"cpu-substring", map[string]string{"sys/devices/soc0/soc_id": "206\n", "proc/cpuinfo": "Hardware: Qualcomm Technologies, Inc MSM8916-other\n"}, false},
		{"conflicting-cpu", map[string]string{"sys/devices/soc0/soc_id": "206\n", "proc/cpuinfo": hardware + "Hardware: Qualcomm Technologies, Inc MSM8996\n"}, false},
		{"no-hardware-field", map[string]string{"sys/devices/soc0/soc_id": "206\n", "proc/cpuinfo": "Processor: ARMv7\n"}, false},
		{"conflicting-dt", map[string]string{"sys/devices/soc0/soc_id": "206\n", "proc/cpuinfo": hardware, "proc/device-tree/compatible": "qcom,msm8996\x00"}, false},
		{"dt-and-soc-disagree", map[string]string{"sys/devices/soc0/soc_id": "247\n", "proc/device-tree/compatible": "qcom,msm8916\x00"}, false},
		{"dt-aliases-disagree", map[string]string{"sys/firmware/devicetree/base/compatible": "qcom,msm8916\x00", "proc/device-tree/compatible": "qcom,msm8996\x00"}, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			files := fstest.MapFS{}
			for name, value := range tc.values {
				files[name] = &fstest.MapFile{Data: []byte(value)}
			}
			evidence, err := identifyMSM8916(files)
			if (err == nil) != tc.ok || (evidence != "") != tc.ok {
				t.Fatalf("unexpected identity result: evidence=%q, error=%v", evidence, err)
			}
		})
	}
}

func TestStatusFindsLiveConsoleBeyondOldTTYScanLimit(t *testing.T) {
	files := fstest.MapFS{}
	for n := 0; n < maxClassEntries+5; n++ {
		files[fmt.Sprintf("sys/class/tty/tty%03d/dev", n)] = &fstest.MapFile{Data: []byte("4:0")}
	}
	files["sys/class/tty/ttyGS0/dev"] = &fstest.MapFile{Data: []byte("240:0\n")}
	var output bytes.Buffer
	if err := printStatus(&output, files); err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(output.String(), "/sys/class/tty/ttyGS0/dev: \"240:0\"") {
		t.Fatalf("live console lost to generic TTY scan: %s", output.String())
	}
}

func TestStatusReportsTheBoundAccelerometerAndCapturedAxisMatrix(t *testing.T) {
	files := fstest.MapFS{
		"sys/bus/iio/devices/iio:device1/name":                  {Data: []byte("kxtj9\n")},
		"sys/bus/iio/devices/iio:device1/in_accel_y_raw":        {Data: []byte("1024\n")},
		"sys/bus/iio/devices/iio:device1/in_accel_scale":        {Data: []byte("0.009582\n")},
		"sys/bus/iio/devices/iio:device1/in_accel_mount_matrix": {Data: []byte("0, 1, 0; 1, 0, 0; 0, 0, -1\n")},
	}
	var output bytes.Buffer
	if err := printStatus(&output, files); err != nil {
		t.Fatal(err)
	}
	for _, expected := range []string{"IIO orientation sensors", `name: "kxtj9"`, `in_accel_y_raw: "1024"`, "0, 1, 0; 1, 0, 0; 0, 0, -1"} {
		if !strings.Contains(output.String(), expected) {
			t.Errorf("missing bound sensor evidence: %s", expected)
		}
	}
}

func TestTruncatedClassDoesNotClaimDeviceAbsence(t *testing.T) {
	files := fstest.MapFS{}
	for n := 0; n < maxClassEntries+5; n++ {
		files[fmt.Sprintf("sys/class/tty/tty%03d/dev", n)] = &fstest.MapFile{Data: []byte("4:0")}
	}
	files["sys/class/tty/ttyGS0/dev"] = &fstest.MapFile{Data: []byte("240:0")}
	var output bytes.Buffer
	p := statusPrinter{out: &output, files: files}
	p.class("USB TTYs", "sys/class/tty", "ttyGS", "dev")
	if strings.Contains(output.String(), "No matching entries") || !strings.Contains(output.String(), "later entries were not inspected") {
		t.Fatalf("truncated scan overstates absence: %s", output.String())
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
	files.FS = fstest.MapFS{
		"proc/device-tree/compatible": {Data: []byte("qcom,msm8916\x00")},
		edlReadyPath:                  {Data: []byte(edlReadyABI + "\n")},
	}
	err := run([]string{"reboot-edl"}, failingWriter{failure}, dependencies{
		files: files, rebootSupported: true, identity: func() (int, int) { return 0, 0 },
		reboot: func() error { t.Fatal("reboot requested after output failure"); return nil },
	})
	if !errors.Is(err, failure) {
		t.Fatal(err)
	}
}
