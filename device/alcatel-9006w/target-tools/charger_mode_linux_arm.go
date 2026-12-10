// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//go:build linux && arm

package main

import (
	"errors"
	"fmt"
	"io"
	"os"
	"strconv"
	"strings"
	"syscall"
	"time"
)

func openChargePowerKey() (*physicalBootKey, error) {
	entries, err := os.ReadDir("/sys/class/input")
	if err != nil {
		return nil, err
	}
	var event, sysdev string
	for _, e := range entries {
		name := e.Name()
		if !strings.HasPrefix(name, "event") {
			continue
		}
		if _, err := strconv.ParseUint(strings.TrimPrefix(name, "event"), 10, 32); err != nil {
			continue
		}
		key, path, err := physicalInputRole(name, true)
		if err != nil || key != keyPower {
			continue
		}
		if event != "" {
			return nil, errors.New("ambiguous native charger power key")
		}
		event, sysdev = name, path
	}
	if event == "" {
		return nil, errors.New("native charger power key unavailable")
	}
	return openPhysicalBootKey(event, sysdev, keyPower)
}

func chargerWait(output io.Writer) error {
	if os.Getppid() != 1 {
		return errors.New("charger-wait is reserved for direct PID1 startup")
	}
	files := os.DirFS("/")
	if err := identifyBootKeyBoard(files); err != nil {
		return err
	}
	if _, err := identifyPoweroffHandler(files); err != nil {
		return err
	}
	// Explicit charger mode only. If the input device is not ready, allow a
	// short discovery window; never trap the user in a boot without input.
	var key *physicalBootKey
	var err error
	for i := 0; i < 30; i++ {
		key, err = openChargePowerKey()
		if err == nil {
			break
		}
		time.Sleep(100 * time.Millisecond)
	}
	if err != nil {
		return err
	}
	defer syscall.Close(key.fd)
	fmt.Fprintln(output, "Charger-only mode; hold Power briefly and release to start Diamond.")
	policy := chargeModePolicy{}
	started := time.Now()
	lastKnown := started
	for {
		pressed, interrupted, valid, err := key.sample()
		if err != nil {
			return err
		}
		now := time.Now()
		online := -1
		if data, err := readAttribute(files, "sys/class/power_supply/pm8916-usb/online"); err == nil {
			switch strings.TrimSpace(string(data)) {
			case "1":
				online = 1
			case "0":
				online = 0
			}
		}
		if online >= 0 {
			lastKnown = now
		}
		if now.Sub(lastKnown) > 5*time.Second {
			return errors.New("charger input telemetry unavailable")
		}
		switch policy.observe(now, pressed, valid, interrupted, online) {
		case chargeModeBoot:
			fmt.Fprintln(output, "Power key released; starting normal Diamond boot.")
			return nil
		case chargeModePoweroff:
			fmt.Fprintln(output, "Verified external power removed; requesting ordinary shutdown.")
			return shutdownTarget("poweroff")
		}
		if !policy.sawInput && online == 0 && now.Sub(started) >= 5*time.Second {
			return errors.New("charger mode requested without verified external power")
		}
		time.Sleep(100 * time.Millisecond)
	}
}
