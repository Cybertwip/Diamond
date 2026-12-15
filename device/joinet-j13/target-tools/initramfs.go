// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"errors"
	"fmt"
	"io"
	"io/fs"
	"os"
	"strings"
	"time"
)

func inJ13Initramfs(root fs.FS) bool {
	if attribute(root, "run/diamond-j13-initramfs") != "joinet-j13" {
		return false
	}
	cmd := strings.Split(attribute(root, "proc/1/cmdline"), "\x00")
	return cmd[0] == "/init" || (len(cmd) > 1 && (cmd[0] == "/bin/sh" || cmd[0] == "/bin/ash") && cmd[1] == "/init")
}

func isGS702C(root fs.FS) bool {
	for _, line := range strings.Split(attribute(root, "proc/cpuinfo"), "\n") {
		key, value, ok := strings.Cut(line, ":")
		if ok && strings.TrimSpace(key) == "Hardware" && strings.TrimSpace(value) == "gs702c" {
			return true
		}
	}
	return false
}

func clockTime(value string) (time.Time, error) {
	t, err := time.Parse(time.RFC3339, value)
	if err != nil || t.UTC().Year() < 2020 || t.UTC().Year() > 2095 {
		return time.Time{}, errors.New("expected RFC3339 date in 2020–2095")
	}
	return t.UTC(), nil
}

func initramfsCommand(args []string, out io.Writer) error {
	root := os.DirFS("/")
	if !inJ13Initramfs(root) {
		return errors.New("this operation requires the J13 Diamond initramfs")
	}
	switch args[0] {
	case "watch-audio":
		return watchAudio(root)
	case "volume-set", "audio-test":
		return audioRequest(args, out)
	case "mount-vault":
		return mountVault(root)
	case "watch-usb":
		return watchUSB()
	case "watch-wifi":
		return watchWiFi(root)
	case "mount-apps":
		return mountApps(root, out)
	case "watch-radio":
		return watchRadio(root)
	case "watch-touch":
		axes, err := touchAxes(attribute(root, "etc/j13-touch.axes"))
		if err != nil {
			return err
		}
		return watchTouch(root, axes)
	case "clock-set":
		t, err := clockTime(args[1])
		if err != nil {
			return err
		}
		if err = setClock(t.Unix()); err != nil {
			return err
		}
		fmt.Fprintln(out, "System clock set to", t.Format(time.RFC3339))
		return nil
	case "poweroff", "reboot":
		return powerAction(args[0])
	}
	return errors.New("unsupported J13 operation")
}
