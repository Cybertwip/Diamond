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

type observedFS struct {
	fs.FS
	opened []string
}

func (f *observedFS) Open(name string) (fs.File, error) {
	f.opened = append(f.opened, name)
	return f.FS.Open(name)
}

func TestHelpAndInvalidCommandsHaveNoActions(t *testing.T) {
	for _, tc := range []struct {
		args []string
		ok   bool
	}{
		{nil, true}, {[]string{"--help"}, true}, {[]string{"-h"}, true}, {[]string{"help"}, true},
		{[]string{"reboot"}, false}, {[]string{"reboot-edl", "--force"}, false}, {[]string{"edl", "--force"}, false},
		{[]string{"status", "reboot-edl"}, false}, {[]string{"--help", "reboot-edl"}, false},
	} {
		t.Run(strings.Join(tc.args, "/"), func(t *testing.T) {
			files := &observedFS{FS: fstest.MapFS{}}
			var output bytes.Buffer
			// Nil identity/reboot functions panic if command routing reaches
			// any privileged work. No test invokes the real restart function.
			err := run(tc.args, &output, dependencies{files: files, rebootSupported: true})
			if (err == nil) != tc.ok {
				t.Fatalf("unexpected command result: %v", err)
			}
			if tc.ok && !strings.Contains(output.String(), "Usage:") {
				t.Fatalf("help missing: %s", output.String())
			}
			if len(files.opened) != 0 {
				t.Fatalf("help/invalid command inspected the system: %v", files.opened)
			}
		})
	}
}

func TestStatusDoesNotUseIdentityOrReboot(t *testing.T) {
	files := &observedFS{FS: fstest.MapFS{
		"proc/version":                                {Data: []byte("Linux version 3.10.49-test\n")},
		"proc/bus/input/devices":                      {Data: []byte("N: Name=\"goodix-ts\"\nH: Handlers=event0\n")},
		"sys/class/android_usb/android0/state":        {Data: []byte("CONFIGURED\n")},
		"sys/class/graphics/fb0/bits_per_pixel":       {Data: []byte("32\n")},
		"sys/class/input/event0/device/name":          {Data: []byte("goodix-ts\n")},
		"sys/class/leds/lcd-backlight/max_brightness": {Data: []byte("255\n")},
		"sys/class/power_supply/battery/capacity":     {Data: []byte("67\n")},
		"sys/class/rtc/rtc0/name":                     {Data: []byte("qpnp_rtc\n")},
		"sys/firmware/devicetree/base/compatible":     {Data: []byte("qcom,msm8916-mtp\x00qcom,msm8916\x00")},
		"sys/firmware/devicetree/base/model":          {Data: []byte("Qualcomm Technologies, Inc. MSM 8916 MTP\x00")},
	}}
	var output bytes.Buffer
	err := run([]string{"status"}, &output, dependencies{files: files, rebootSupported: true})
	if err != nil {
		t.Fatal(err)
	}
	for _, expected := range []string{"3.10.49-test", "goodix-ts", "CONFIGURED", "bits_per_pixel: \"32\"",
		"max_brightness: \"255\"", "capacity: \"67\"", "qpnp_rtc", "qcom,msm8916", "unavailable"} {
		if !strings.Contains(output.String(), expected) {
			t.Fatalf("status missing %q:\n%s", expected, output.String())
		}
	}
	for _, name := range files.opened {
		if !strings.HasPrefix(name, "proc/") && !strings.HasPrefix(name, "sys/") {
			t.Errorf("status opened a path outside procfs/sysfs: %s", name)
		}
		if strings.Contains(name, "block") || strings.Contains(name, "firmware/edl") {
			t.Errorf("status touched an unintended path: %s", name)
		}
	}
}

func TestRebootUnsupportedOrUnprivilegedFailsBeforeProbe(t *testing.T) {
	for _, tc := range []struct {
		name      string
		supported bool
		uid, euid int
		want      string
	}{
		{"unsupported", false, 0, 0, "ARM32 Linux target build"},
		{"nonroot", true, 2000, 2000, "requires root"},
		{"setuid", true, 2000, 0, "requires root"},
		{"dropped-euid", true, 0, 2000, "requires root"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			files := &observedFS{FS: fstest.MapFS{}}
			err := run([]string{"edl"}, &bytes.Buffer{}, dependencies{
				files: files, rebootSupported: tc.supported,
				identity: func() (int, int) {
					if !tc.supported {
						t.Fatal("unsupported build queried user identity")
					}
					return tc.uid, tc.euid
				},
				reboot: func() error { t.Fatal("reboot reached without target/root checks"); return nil },
			})
			if err == nil || !strings.Contains(err.Error(), tc.want) || len(files.opened) != 0 {
				t.Fatalf("wrong preflight result: %v, paths=%v", err, files.opened)
			}
		})
	}
}

func TestRebootRejectsMissingOrInexactIdentity(t *testing.T) {
	for _, tc := range []struct {
		name string
		data []byte
	}{
		{"missing", nil},
		{"different-soc", []byte("qcom,msm8996\x00")},
		{"substring", []byte("qcom,msm8916-not-an-exact-token\x00")},
		{"printed-list", []byte("qcom,msm8916-mtp | qcom,msm8916")},
	} {
		t.Run(tc.name, func(t *testing.T) {
			files := fstest.MapFS{}
			if tc.data != nil {
				files["proc/device-tree/compatible"] = &fstest.MapFile{Data: tc.data}
			}
			var output bytes.Buffer
			err := run([]string{"reboot-edl"}, &output, dependencies{
				files: files, rebootSupported: true, identity: func() (int, int) { return 0, 0 },
				reboot: func() error { t.Fatal("reboot reached without a matching device tree"); return nil },
			})
			if err == nil || !strings.Contains(err.Error(), "edl refused:") || output.Len() != 0 {
				t.Fatalf("wrong identity result: %v; output=%q", err, output.String())
			}
		})
	}
}

func TestExplicitRebootCallsInjectedFunctionOnceAndPreservesError(t *testing.T) {
	for _, source := range []string{"sys/firmware/devicetree/base/compatible", "proc/device-tree/compatible"} {
		for _, command := range []string{"edl", "reboot-edl"} {
			t.Run(command+"/"+source, func(t *testing.T) {
				files := fstest.MapFS{
					source:            {Data: []byte("qcom,msm8916-mtp\x00qcom,msm8916\x00qcom,mtp\x00")},
					kernelReleasePath: {Data: []byte(stockEDLRelease + "\n")},
				}
				failure := errors.New("kernel denied restart")
				called := 0
				var output bytes.Buffer
				err := run([]string{command}, &output, dependencies{
					files: files, rebootSupported: true, identity: func() (int, int) { return 0, 0 },
					reboot: func() error { called++; return failure },
				})
				if called != 1 || !errors.Is(err, failure) || !strings.Contains(err.Error(), "EDL restart request failed") {
					t.Fatalf("calls=%d err=%v", called, err)
				}
				if !strings.Contains(output.String(), "requesting") || strings.Contains(output.String(), "entered EDL") {
					t.Fatalf("misleading restart result: %s", output.String())
				}
			})
		}
	}
}

func TestBothEDLCommandsUseLegacyKernelIdentity(t *testing.T) {
	for _, command := range []string{"edl", "reboot-edl"} {
		t.Run(command, func(t *testing.T) {
			files := fstest.MapFS{
				"sys/devices/soc0/soc_id": {Data: []byte("206\n")},
				"proc/cpuinfo":            {Data: []byte("Processor\t: ARMv7 Processor rev 0 (v7l)\nHardware\t: Qualcomm Technologies, Inc MSM8916\nRevision\t: 0000\n")},
				kernelReleasePath:         {Data: []byte(stockEDLRelease + "\n")},
			}
			failure := errors.New("injected restart failure")
			called := 0
			var output bytes.Buffer
			err := run([]string{command}, &output, dependencies{
				files: files, rebootSupported: true, identity: func() (int, int) { return 0, 0 },
				reboot: func() error { called++; return failure },
			})
			if called != 1 || !errors.Is(err, failure) || !strings.Contains(output.String(), "soc_id=206") {
				t.Fatalf("legacy command failed: calls=%d, error=%v, output=%s", called, err, output.String())
			}
		})
	}
}
