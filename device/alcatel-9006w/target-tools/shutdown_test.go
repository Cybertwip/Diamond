// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"bytes"
	"errors"
	"strings"
	"testing"
	"testing/fstest"
)

func TestPowerCommandsUseDistinctKernelActionWithoutEDL(t *testing.T) {
	for _, action := range []string{"poweroff", "reboot"} {
		t.Run(action, func(t *testing.T) {
			called := 0
			failure := errors.New("injected kernel failure")
			err := run([]string{action}, &bytes.Buffer{}, dependencies{
				files: fstest.MapFS{
					"proc/device-tree/compatible": {Data: []byte("alcatel,9006w\x00qcom,msm8916\x00")},
					poweroffReadyPath:             {Data: []byte(poweroffReadyABI + "\n")},
				},
				rebootSupported: true, identity: func() (int, int) { return 0, 0 },
				reboot: func() error { t.Fatal("ordinary power action requested EDL"); return nil },
				shutdown: func(got string) error {
					called++
					if got != action {
						t.Fatalf("got %s, wanted %s", got, action)
					}
					return failure
				},
			})
			if called != 1 || !errors.Is(err, failure) {
				t.Fatalf("calls=%d error=%v", called, err)
			}
		})
	}
}

func TestPowerCommandsRejectHostAndNonroot(t *testing.T) {
	for _, action := range []string{"poweroff", "reboot"} {
		for _, supported := range []bool{false, true} {
			err := run([]string{action}, &bytes.Buffer{}, dependencies{
				rebootSupported: supported, identity: func() (int, int) { return 1000, 1000 },
				shutdown: func(string) error { t.Fatal("unauthorized shutdown"); return nil },
			})
			if err == nil || !(strings.Contains(err.Error(), "requires root") || strings.Contains(err.Error(), "target build")) {
				t.Fatalf("unexpected result: %v", err)
			}
		}
	}
}

func TestPoweroffRequiresPMICHandlerButRestartDoesNot(t *testing.T) {
	files := fstest.MapFS{"proc/device-tree/compatible": {Data: []byte("alcatel,9006w\x00qcom,msm8916\x00")}}
	for _, action := range []string{"poweroff", "reboot"} {
		called := false
		err := run([]string{action}, &bytes.Buffer{}, dependencies{
			files: files, rebootSupported: true, identity: func() (int, int) { return 0, 0 },
			shutdown: func(string) error { called = true; return nil },
		})
		if action == "poweroff" && (called || err == nil) {
			t.Fatal("unprepared PMIC poweroff reached syscall")
		}
		if action == "reboot" && (!called || err != nil) {
			t.Fatalf("ordinary restart wrongly required EDL or poweroff: %v", err)
		}
	}
}
